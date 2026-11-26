#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic zero-dependency zipapp builder and verifier for baton.pyz."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_CORE = REPO_ROOT / "src" / "baton_core"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
SHEBANG = b"#!/usr/bin/env python3\n"

ZIPAPP_MAIN = (
    "# Copyright 2026 Baton Relay Contributors\n"
    "# SPDX-License-Identifier: Apache-2.0\n"
    "from baton_core.cli import main\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    raise SystemExit(main())\n"
).encode("utf-8")


def _collect_members(repo_root: Path) -> list[tuple[str, bytes]]:
    src_core = repo_root / "src" / "baton_core"
    if not src_core.is_dir():
        raise FileNotFoundError(f"Missing source package: {src_core}")

    members: dict[str, bytes] = {"__main__.py": ZIPAPP_MAIN}

    for root, dirs, files in os.walk(src_core, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        root_path = Path(root)
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            p = root_path / fname
            if p.is_symlink():
                raise ValueError(f"Symlink prohibited during zipapp build: {p}")
            rel = p.relative_to(src_core).as_posix()
            arcname = f"baton_core/{rel}"
            raw = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            members[arcname] = raw

    for meta_file in ("LICENSE", "NOTICE"):
        p = repo_root / meta_file
        if not p.is_file():
            raise FileNotFoundError(f"Required license file missing: {p}")
        members[meta_file] = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")

    return sorted(members.items(), key=lambda kv: kv[0])


def build_pyz_bytes(repo_root: Path = REPO_ROOT) -> bytes:
    """Build deterministic baton.pyz bytes in memory (LF, sorted, fixed mtime, ZIP_STORED)."""
    buf = io.BytesIO()
    buf.write(SHEBANG)
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for arcname, data in _collect_members(repo_root):
            info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3  # Unix
            info.external_attr = 0o100644 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or deterministically verify baton.pyz")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist" / "baton.pyz", help="Output .pyz path")
    parser.add_argument("--verify", type=Path, default=None, help="Verify an existing baton.pyz byte-for-byte")
    args = parser.parse_args()

    expected_bytes = build_pyz_bytes(REPO_ROOT)
    expected_sha = hashlib.sha256(expected_bytes).hexdigest()

    if args.verify is not None:
        if not args.verify.is_file():
            sys.stderr.write(f"[FAIL] Target file not found: {args.verify}\n")
            return 1
        actual_bytes = args.verify.read_bytes()
        actual_sha = hashlib.sha256(actual_bytes).hexdigest()
        if actual_bytes != expected_bytes:
            sys.stderr.write(
                f"[FAIL] Byte mismatch for {args.verify}\n"
                f"  expected sha256: {expected_sha} ({len(expected_bytes)} B)\n"
                f"  actual   sha256: {actual_sha} ({len(actual_bytes)} B)\n"
            )
            return 1
        print(f"[OK] Deterministic rebuild matches byte-for-byte: sha256:{expected_sha} ({len(expected_bytes)} B)")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(expected_bytes)
    try:
        os.chmod(args.out, 0o755)
    except OSError:
        pass
    print(f"[OK] Built {args.out} ({len(expected_bytes)} B) sha256:{expected_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
