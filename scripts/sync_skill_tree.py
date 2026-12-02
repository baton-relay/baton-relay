#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Synchronize and verify plaintext skills/baton-relay/scripts/baton_core/ from src/baton_core/."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_CORE = REPO_ROOT / "src" / "baton_core"
DST_CORE = REPO_ROOT / "skills" / "baton-relay" / "scripts" / "baton_core"
SKILL_DIR = REPO_ROOT / "skills" / "baton-relay"
LICENSE_FILES = ("LICENSE", "NOTICE")


def _collect_python_sources(base: Path) -> dict[str, bytes]:
    if not base.is_dir():
        raise FileNotFoundError(f"Source directory missing: {base}")
    entries: dict[str, bytes] = {}
    lower_seen: dict[str, str] = {}
    for root, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        root_path = Path(root)
        for d in dirs:
            p = root_path / d
            if p.is_symlink():
                raise ValueError(f"Symlink prohibited in source tree: {p}")
        for fname in sorted(files):
            p = root_path / fname
            if p.is_symlink():
                raise ValueError(f"Symlink prohibited in source tree: {p}")
            if not fname.endswith(".py"):
                continue
            rel = p.relative_to(base).as_posix()
            low = rel.lower()
            if low in lower_seen:
                raise ValueError(f"Case collision detected: {lower_seen[low]!r} vs {rel!r}")
            lower_seen[low] = rel
            raw = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            entries[rel] = raw
    return entries


def _collect_existing_tree(base: Path) -> dict[str, bytes]:
    if not base.exists():
        return {}
    entries: dict[str, bytes] = {}
    lower_seen: dict[str, str] = {}
    for root, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        root_path = Path(root)
        for d in dirs:
            p = root_path / d
            if p.is_symlink():
                raise ValueError(f"Symlink prohibited in synced skill tree: {p}")
        for fname in sorted(files):
            p = root_path / fname
            if p.is_symlink():
                raise ValueError(f"Symlink prohibited in synced skill tree: {p}")
            rel = p.relative_to(base).as_posix()
            low = rel.lower()
            if low in lower_seen:
                raise ValueError(f"Case collision in synced tree: {lower_seen[low]!r} vs {rel!r}")
            lower_seen[low] = rel
            entries[rel] = p.read_bytes()
    return entries


def sync_tree() -> int:
    src_map = _collect_python_sources(SRC_CORE)
    DST_CORE.mkdir(parents=True, exist_ok=True)

    # Remove stale files inside DST_CORE that are not in src_map
    for root, dirs, files in os.walk(DST_CORE, topdown=False, followlinks=False):
        root_path = Path(root)
        for fname in files:
            p = root_path / fname
            rel = p.relative_to(DST_CORE).as_posix()
            if rel not in src_map:
                p.unlink()
        for d in dirs:
            dp = root_path / d
            if dp.name == "__pycache__":
                continue
            if dp.is_dir() and not any(dp.iterdir()):
                dp.rmdir()

    for rel, content in sorted(src_map.items()):
        target = DST_CORE / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    # Sync LICENSE and NOTICE into skills/baton-relay/
    SKILL_DIR.mkdir(parents=True, exist_ok=True)
    for lf in LICENSE_FILES:
        src_lf = REPO_ROOT / lf
        if src_lf.is_file():
            raw = src_lf.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            (SKILL_DIR / lf).write_bytes(raw)

    print(f"[OK] Synced {len(src_map)} source files to {DST_CORE.relative_to(REPO_ROOT).as_posix()}")
    return 0


def check_tree() -> int:
    src_map = _collect_python_sources(SRC_CORE)
    dst_map = _collect_existing_tree(DST_CORE)

    errors: list[str] = []
    if set(src_map.keys()) != set(dst_map.keys()):
        missing = sorted(set(src_map.keys()) - set(dst_map.keys()))
        extra = sorted(set(dst_map.keys()) - set(src_map.keys()))
        if missing:
            errors.append(f"Missing in skill tree: {missing}")
        if extra:
            errors.append(f"Unexpected extra files in skill tree: {extra}")

    for rel in sorted(set(src_map.keys()) & set(dst_map.keys())):
        if src_map[rel] != dst_map[rel]:
            errors.append(f"Byte mismatch in {rel}")

    for lf in LICENSE_FILES:
        src_lf = REPO_ROOT / lf
        dst_lf = SKILL_DIR / lf
        if src_lf.is_file():
            expected = src_lf.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            if not dst_lf.is_file() or dst_lf.read_bytes() != expected:
                errors.append(f"Skill {lf} is missing or out of sync with root {lf}")

    # Enforce zero .pyz binaries under skills/ or src/ in Git source tree
    for area in (REPO_ROOT / "src", REPO_ROOT / "skills"):
        if area.exists():
            for pyz in area.rglob("*.pyz"):
                errors.append(f"Prohibited binary archive in source tree: {pyz.relative_to(REPO_ROOT).as_posix()}")

    if errors:
        for err in errors:
            sys.stderr.write(f"[FAIL] {err}\n")
        return 1

    print(f"[OK] Verified exact path and byte parity for {len(src_map)} files.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync or verify plaintext baton_core skill subtree")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sync", action="store_true", help="Copy src/baton_core into skills/baton-relay/scripts/baton_core")
    mode.add_argument("--check", action="store_true", help="Verify exact path set and byte-for-byte parity")
    args = parser.parse_args()
    return sync_tree() if args.sync else check_tree()


if __name__ == "__main__":
    raise SystemExit(main())
