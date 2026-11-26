# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Read-only, side-effect-free Git baseline capture and drift classification."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GitBaseline":
        return cls(
            is_git_repo=bool(data.get("is_git_repo", False)),
            head_oid=str(data.get("head_oid", "")),
            branch=str(data.get("branch", "")),
            dirty=bool(data.get("dirty", False)),
            staged_count=int(data.get("staged_count", 0)),
            unstaged_count=int(data.get("unstaged_count", 0)),
            untracked_count=int(data.get("untracked_count", 0)),
            status_digest=str(data.get("status_digest", "")),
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


def capture_git_baseline(worktree_root: Path) -> GitBaseline:
    """Capture complete Git HEAD OID and worktree status without writing locks."""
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
        ["status", "--porcelain=v1", "-z", "--untracked-files=normal"],
    )
    raw_status = status_proc.stdout if status_proc.returncode == 0 else b""
    status_digest = hashlib.sha256(raw_status).hexdigest()

    staged = 0
    unstaged = 0
    untracked = 0

    if raw_status:
        entries = raw_status.split(b"\x00")
        idx = 0
        while idx < len(entries):
            entry = entries[idx]
            idx += 1
            if len(entry) < 3:
                continue
            xy = entry[:2].decode("ascii", errors="replace")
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
    return GitBaseline(
        is_git_repo=True,
        head_oid=head_oid,
        branch=branch,
        dirty=dirty,
        staged_count=staged,
        unstaged_count=unstaged,
        untracked_count=untracked,
        status_digest=status_digest,
    )


def compare_git_baselines(
    expected: GitBaseline,
    current: GitBaseline,
) -> tuple[str | None, dict[str, Any]]:
    """Compare pack-time and resume-time Git baselines.

    Distinguishes HEAD movement (GIT_HEAD_DRIFT) from same-HEAD working tree
    modifications (GIT_WORKTREE_DRIFT). Returns (drift_code, details).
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

    return None, {}
