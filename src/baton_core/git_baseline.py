# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Read-only, side-effect-free Git baseline capture and drift classification."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

_GIT_SAFE_ARGS = (
    "--no-optional-locks",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.untrackedCache=false",
    "-c",
    "gc.auto=0",
    "-c",
    "protocol.ext.allow=never",
    "-c",
    "fetch.recurseSubmodules=false",
)


from .errors import ValidationError


@dataclass(frozen=True)
class GitBaseline:
    """Immutable snapshot of repository HEAD and working tree state."""

    is_git_repo: bool
    head_oid: str
    branch: str
    dirty: bool
    staged_count: int
    unstaged_count: int
    untracked_count: int
    status_digest: str
    dirty_file_digests: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["dirty_file_digests"] = dict(sorted(self.dirty_file_digests.items()))
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GitBaseline":
        raw_digests = data.get("dirty_file_digests")
        digests: dict[str, str] = {}
        if isinstance(raw_digests, dict):
            digests = {str(k): str(v) for k, v in sorted(raw_digests.items())}
        return cls(
            is_git_repo=bool(data.get("is_git_repo", False)),
            head_oid=str(data.get("head_oid", "")),
            branch=str(data.get("branch", "")),
            dirty=bool(data.get("dirty", False)),
            staged_count=int(data.get("staged_count", 0)),
            unstaged_count=int(data.get("unstaged_count", 0)),
            untracked_count=int(data.get("untracked_count", 0)),
            status_digest=str(data.get("status_digest", "")),
            dirty_file_digests=digests,
        )


def _safe_git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_ASKPASS"] = ""
    env["LC_ALL"] = "C"
    return env


def _run_git(worktree: Path, args: list[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[bytes]:
    cmd = ["git", *_GIT_SAFE_ARGS, "-C", str(worktree), *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        check=False,
        timeout=timeout,
        env=_safe_git_env(),
    )


def resolve_worktree_root(path: Path) -> Path:
    """Resolve the canonical real path of a worktree root."""
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError(f"Worktree root is not a directory: {path}")
    return Path(os.path.realpath(resolved))


def _sha256_regular_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _is_within_root(root: Path, candidate: Path) -> bool:
    try:
        resolved = Path(os.path.realpath(candidate))
    except OSError:
        return False
    return resolved == root or resolved.is_relative_to(root)


def _collect_dirty_file_digests(root: Path, dirty_paths: list[str]) -> dict[str, str]:
    """Hash all dirty/untracked regular files inside root; skip .git and escaping symlinks."""
    digests: dict[str, str] = {}
    for raw_rel in dirty_paths:
        norm_rel = raw_rel.replace("\\", "/").rstrip("/")
        if not norm_rel:
            continue
        posix = PurePosixPath(norm_rel)
        if posix.is_absolute() or ".." in posix.parts or ".git" in posix.parts:
            continue
        candidate = root.joinpath(*posix.parts)
        if candidate.is_symlink():
            if not _is_within_root(root, candidate):
                continue
            if candidate.is_file():
                digests[norm_rel] = _sha256_regular_file(candidate)
            elif not candidate.exists():
                digests[norm_rel] = "<deleted>"
            else:
                digests[norm_rel] = "<dir>"
            continue
        if not candidate.exists():
            digests[norm_rel] = "<deleted>"
            continue
        if candidate.is_dir():
            digests[norm_rel] = "<dir>"
            for dirpath, dirnames, filenames in os.walk(candidate, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    if fpath.is_symlink() and not _is_within_root(root, fpath):
                        continue
                    if not fpath.is_file() or not _is_within_root(root, fpath):
                        continue
                    rel_child = os.path.relpath(fpath, root).replace("\\", "/")
                    digests[rel_child] = _sha256_regular_file(fpath)
            continue
        if candidate.is_file() and _is_within_root(root, candidate):
            digests[norm_rel] = _sha256_regular_file(candidate)
    return dict(sorted(digests.items()))


def capture_git_baseline(worktree_root: Path) -> GitBaseline:
    """Capture complete Git HEAD OID, status digest, and dirty file SHA-256 digests."""
    root = resolve_worktree_root(worktree_root)
    probe = _run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if probe.returncode != 0 or probe.stdout.strip() != b"true":
        return GitBaseline(
            is_git_repo=False,
            head_oid="NOT_A_GIT_REPO",
            branch="",
            dirty=False,
            staged_count=0,
            unstaged_count=0,
            untracked_count=0,
            status_digest="",
            dirty_file_digests={},
        )

    head_proc = _run_git(root, ["rev-parse", "--verify", "HEAD"])
    if head_proc.returncode == 0:
        head_oid = head_proc.stdout.decode("ascii", errors="replace").strip()
    else:
        head_oid = "UNBORN"

    branch_proc = _run_git(root, ["symbolic-ref", "--short", "-q", "HEAD"])
    if branch_proc.returncode == 0:
        branch = branch_proc.stdout.decode("utf-8", errors="replace").strip()
    elif head_oid == "UNBORN":
        branch = "UNBORN"
    else:
        branch = "DETACHED"

    status_proc = _run_git(
        root,
        ["-c", "core.quotePath=false", "status", "--porcelain=v1", "-z", "--untracked-files=normal"],
    )
    if status_proc.returncode != 0:
        err_msg = status_proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValidationError("GIT_STATUS_FAILED", f"git status failed: {err_msg or status_proc.returncode}")
    raw_status = status_proc.stdout
    status_digest = hashlib.sha256(raw_status).hexdigest()

    staged = 0
    unstaged = 0
    untracked = 0
    dirty_paths: list[str] = []

    if raw_status:
        entries = raw_status.split(b"\x00")
        idx = 0
        while idx < len(entries):
            entry = entries[idx]
            idx += 1
            if len(entry) < 3:
                continue
            xy = entry[:2].decode("ascii", errors="replace")
            rel_path = entry[3:].decode("utf-8", errors="replace")
            if rel_path:
                dirty_paths.append(rel_path)
            if xy == "??":
                untracked += 1
            else:
                if xy[0] not in (" ", "?"):
                    staged += 1
                if xy[1] not in (" ", "?"):
                    unstaged += 1
                # Renamed or copied entries consume an extra NUL-terminated path
                if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
                    idx += 1

    dirty = (staged + unstaged + untracked) > 0
    dirty_file_digests = _collect_dirty_file_digests(root, dirty_paths)
    return GitBaseline(
        is_git_repo=True,
        head_oid=head_oid,
        branch=branch,
        dirty=dirty,
        staged_count=staged,
        unstaged_count=unstaged,
        untracked_count=untracked,
        status_digest=status_digest,
        dirty_file_digests=dirty_file_digests,
    )


def compare_git_baselines(
    expected: GitBaseline,
    current: GitBaseline,
) -> tuple[str | None, dict[str, Any]]:
    """Compare pack-time and resume-time Git baselines.

    Distinguishes HEAD movement (GIT_HEAD_DRIFT) from same-HEAD working tree
    modifications (GIT_WORKTREE_DRIFT), including content mutations in files
    that were already dirty at pack time.
    """
    if expected.is_git_repo != current.is_git_repo:
        return (
            "GIT_HEAD_DRIFT",
            {
                "expected_is_git_repo": expected.is_git_repo,
                "current_is_git_repo": current.is_git_repo,
            },
        )
    if not expected.is_git_repo:
        return None, {}

    if expected.head_oid != current.head_oid:
        return (
            "GIT_HEAD_DRIFT",
            {
                "expected_head_oid": expected.head_oid,
                "current_head_oid": current.head_oid,
                "expected_branch": expected.branch,
                "current_branch": current.branch,
            },
        )

    if expected.status_digest != current.status_digest:
        return (
            "GIT_WORKTREE_DRIFT",
            {
                "head_oid": current.head_oid,
                "reason": "Working tree git status porcelain digest changed since pack.",
                "expected_status_digest": expected.status_digest,
                "current_status_digest": current.status_digest,
                "expected_counts": {
                    "staged": expected.staged_count,
                    "unstaged": expected.unstaged_count,
                    "untracked": expected.untracked_count,
                },
                "current_counts": {
                    "staged": current.staged_count,
                    "unstaged": current.unstaged_count,
                    "untracked": current.untracked_count,
                },
            },
        )

    if expected.dirty_file_digests != current.dirty_file_digests:
        all_paths = sorted(set(expected.dirty_file_digests) | set(current.dirty_file_digests))
        changed_files = [
            p
            for p in all_paths
            if expected.dirty_file_digests.get(p) != current.dirty_file_digests.get(p)
        ]
        return (
            "GIT_WORKTREE_DRIFT",
            {
                "head_oid": current.head_oid,
                "reason": f"Dirty working tree file contents changed since pack: {', '.join(changed_files)}",
                "changed_files": changed_files,
                "expected_dirty_file_digests": expected.dirty_file_digests,
                "current_dirty_file_digests": current.dirty_file_digests,
            },
        )

    return None, {}
