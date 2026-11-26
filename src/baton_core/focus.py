# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Bounded streaming --focus reader with strict worktree confinement and digest verification."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .constants import MAX_FOCUS_LINE_BYTES, MAX_FOCUS_LINES, MAX_FOCUS_SCAN_BYTES
from .errors import DriftError, ValidationError
from .fence import FencedPayload, fence_untrusted_data

_FOCUS_SPEC_RE = re.compile(r"^(?P<path>.+?)(?:#L(?P<start>\d+)(?:-L?(?P<end>\d+))?)?$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class FocusSlice:
    """Verified bounded slice of a worktree-relative text file."""

    rel_path: str
    start_line: int
    end_line: int
    actual_end_line: int
    scope: str
    slice_sha256: str
    bytes_scanned: int
    line_count: int
    truncated_lines: int
    content: str

    def metadata_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "actual_end_line": self.actual_end_line,
            "scope": self.scope,
            "slice_sha256": self.slice_sha256,
            "bytes_scanned": self.bytes_scanned,
            "line_count": self.line_count,
            "truncated_lines": self.truncated_lines,
        }

    def render_fenced(self, *, ref_id: str, max_total_bytes: int | None = None) -> FencedPayload:
        """Render slice with path inside passive data body and random nonce fence."""
        header = f"path: {self.rel_path}\nscope: {self.scope}\nsha256: {self.slice_sha256}\n---\n"
        return fence_untrusted_data(
            header + self.content,
            source="focus_slice",
            ref_id=ref_id,
            max_total_bytes=max_total_bytes,
        )


def parse_focus_spec(spec: str) -> tuple[str, int, int]:
    """Parse '<rel_path>#L<start>-L<end>' strictly enforcing relative POSIX paths."""
    raw = spec.strip()
    if not raw:
        raise ValidationError("INVALID_FOCUS_SPEC", "Focus specification cannot be empty.")
    match = _FOCUS_SPEC_RE.match(raw)
    if not match:
        raise ValidationError("INVALID_FOCUS_SPEC", f"Malformed focus spec: {spec!r}")

    rel_raw = match.group("path").strip().replace("\\", "/")
    if not rel_raw or rel_raw.startswith("/") or _DRIVE_PREFIX_RE.match(rel_raw):
        raise ValidationError(
            "FOCUS_OUT_OF_BOUNDS",
            "Focus path must be relative to the authorized worktree root.",
            {"path": rel_raw},
        )

    parts = PurePosixPath(rel_raw).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise ValidationError(
            "FOCUS_OUT_OF_BOUNDS",
            "Focus path cannot contain parent traversal or empty segments.",
            {"path": rel_raw},
        )
    norm_rel = "/".join(parts)

    start = int(match.group("start")) if match.group("start") else 1
    end_str = match.group("end")
    end = int(end_str) if end_str else (start + MAX_FOCUS_LINES - 1)
    if start < 1 or end < start:
        raise ValidationError(
            "INVALID_FOCUS_RANGE",
            f"Invalid focus line range: L{start}-L{end}.",
        )
    if (end - start + 1) > MAX_FOCUS_LINES:
        end = start + MAX_FOCUS_LINES - 1
    return norm_rel, start, end


def _is_within_root(root_real: str, candidate_real: str) -> bool:
    try:
        common = os.path.commonpath([root_real, candidate_real])
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(root_real)


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(file_attrs & reparse_flag)


def resolve_confined_file(worktree_root: Path, rel_path: str) -> tuple[Path, str]:
    """Resolve rel_path strictly inside worktree_root, blocking escaping symlinks/junctions."""
    root_real = os.path.realpath(worktree_root.resolve(strict=True))
    norm_rel = rel_path.replace("\\", "/").strip("/")
    parts = PurePosixPath(norm_rel).parts
    if not parts or norm_rel.startswith("/") or _DRIVE_PREFIX_RE.match(norm_rel):
        raise ValidationError(
            "FOCUS_OUT_OF_BOUNDS",
            "Path must be relative to the authorized worktree root.",
            {"path": rel_path},
        )
    if any(p in ("", ".", "..") for p in parts):
        raise ValidationError(
            "FOCUS_OUT_OF_BOUNDS",
            "Path traversal segments are prohibited.",
            {"path": rel_path},
        )

    current = Path(root_real)
    for part in parts:
        current = current / part
        if _is_reparse_or_symlink(current):
            target_real = os.path.realpath(current)
            if not _is_within_root(root_real, target_real):
                raise ValidationError(
                    "FOCUS_OUT_OF_BOUNDS",
                    "Symlink or reparse point escapes authorized worktree root.",
                    {"rel_path": norm_rel},
                )

    final_real = os.path.realpath(current)
    if not _is_within_root(root_real, final_real):
        raise ValidationError(
            "FOCUS_OUT_OF_BOUNDS",
            "Resolved file path escapes authorized worktree root.",
            {"rel_path": norm_rel},
        )
    if not os.path.exists(final_real):
        raise ValidationError(
            "FOCUS_NOT_FOUND",
            f"Target file does not exist inside worktree: {norm_rel}",
            {"rel_path": norm_rel},
        )
    return Path(final_real), "/".join(parts)


def read_focus_slice(
    worktree_root: Path,
    spec: str,
    *,
    max_scan_bytes: int = MAX_FOCUS_SCAN_BYTES,
    max_line_bytes: int = MAX_FOCUS_LINE_BYTES,
) -> FocusSlice:
    """Stream-read a bounded line window from a single open file descriptor."""
    rel_path, start_line, end_line = parse_focus_spec(spec)
    target, canonical_rel = resolve_confined_file(worktree_root, rel_path)

    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW") and not _is_reparse_or_symlink(target):
        open_flags |= os.O_NOFOLLOW

    fd = os.open(str(target), open_flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValidationError(
                "FOCUS_NOT_REGULAR_FILE",
                f"Focus target is not a regular file: {canonical_rel}",
            )

        lines_out: list[str] = []
        bytes_scanned = 0
        line_no = 0
        actual_end = start_line - 1
        truncated_lines = 0

        with os.fdopen(fd, "rb", closefd=False) as fh:
            while line_no < end_line:
                remaining_scan = max_scan_bytes - bytes_scanned
                if remaining_scan <= 0:
                    raise ValidationError(
                        "FOCUS_SCAN_EXCEEDED",
                        f"Streaming focus scan budget ({max_scan_bytes} B) exceeded before line {end_line}.",
                        {"rel_path": canonical_rel, "bytes_scanned": bytes_scanned},
                    )

                # Read at most max_line_bytes + 1 to detect overlong lines without full-file buffering
                read_limit = min(max_line_bytes + 1, remaining_scan)
                chunk = fh.readline(read_limit)
                if not chunk:
                    break
                bytes_scanned += len(chunk)

                # If line did not end with newline and hit max_line_bytes + 1, drain rest of line boundedly
                line_truncated = False
                if not chunk.endswith(b"\n") and len(chunk) > max_line_bytes:
                    chunk = chunk[:max_line_bytes]
                    line_truncated = True
                    while True:
                        rem = max_scan_bytes - bytes_scanned
                        if rem <= 0:
                            raise ValidationError(
                                "FOCUS_SCAN_EXCEEDED",
                                f"Streaming focus scan budget ({max_scan_bytes} B) exceeded on overlong line.",
                                {"rel_path": canonical_rel, "bytes_scanned": bytes_scanned},
                            )
                        skip = fh.readline(min(8192, rem))
                        if not skip:
                            break
                        bytes_scanned += len(skip)
                        if skip.endswith(b"\n"):
                            break

                line_no += 1
                if line_no < start_line:
                    continue

                if line_truncated:
                    truncated_lines += 1
                text_line = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
                if line_truncated:
                    text_line += " ...[line truncated]"
                lines_out.append(f"{line_no}: {text_line}")
                actual_end = line_no
    finally:
        os.close(fd)

    content = "\n".join(lines_out)
    slice_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
    scope = f"lines:{start_line}-{max(actual_end, start_line)}"
    return FocusSlice(
        rel_path=canonical_rel,
        start_line=start_line,
        end_line=end_line,
        actual_end_line=actual_end,
        scope=scope,
        slice_sha256=slice_sha256,
        bytes_scanned=bytes_scanned,
        line_count=len(lines_out),
        truncated_lines=truncated_lines,
        content=content,
    )


def verify_focus_slice(
    worktree_root: Path,
    expected_meta: dict[str, Any],
) -> FocusSlice:
    """Re-read a recorded focus window and verify its SHA-256 digest before returning."""
    rel_path = str(expected_meta["rel_path"])
    start_line = int(expected_meta["start_line"])
    end_line = int(expected_meta["end_line"])
    expected_sha = str(expected_meta["slice_sha256"])

    spec = f"{rel_path}#L{start_line}-L{end_line}"
    current = read_focus_slice(worktree_root, spec)
    if current.slice_sha256 != expected_sha:
        raise DriftError(
            "FOCUS_DRIFT",
            f"Focus slice digest mismatch for {spec}.",
            {
                "rel_path": rel_path,
                "scope": current.scope,
                "expected_sha256": expected_sha,
                "current_sha256": current.slice_sha256,
            },
        )
    return current


def hash_worktree_file(worktree_root: Path, rel_path: str) -> tuple[str, str, int]:
    """Stream-hash a confined worktree file and return (canonical_rel, full_sha256, byte_size)."""
    target, canonical_rel = resolve_confined_file(worktree_root, rel_path)
    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW") and not _is_reparse_or_symlink(target):
        open_flags |= os.O_NOFOLLOW

    fd = os.open(str(target), open_flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValidationError(
                "ARTIFACT_NOT_REGULAR_FILE",
                f"Artifact is not a regular file: {canonical_rel}",
            )
        hasher = hashlib.sha256()
        total_bytes = 0
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while True:
                block = fh.read(65536)
                if not block:
                    break
                hasher.update(block)
                total_bytes += len(block)
    finally:
        os.close(fd)

    return canonical_rel, hasher.hexdigest(), total_bytes
