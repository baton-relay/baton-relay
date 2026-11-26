# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Public release hygiene and leak sentinel for source tree, Git history, tags, and archives."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_WIN_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s\"'`]+")
_PRIVATE_HOME_RE = re.compile(r"(?i)(/Users/|/home/|C:\\Users\\|D:\\)")
_SECRET_TOKEN_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{35})"
)
_SKIP_DIRS = {".git", "__pycache__", "dist", ".venv", "venv"}


def _load_extra_terms(path: Path | None) -> list[str]:
    if not path or not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]


def _scan_text(label: str, text: str, extra_terms: list[str], findings: list[dict[str, Any]], *, allow_sentinel_self: bool = False) -> None:
    if _CJK_RE.search(text):
        findings.append({"target": label, "rule": "CJK_OR_FULLWIDTH_CHAR"})
    if not allow_sentinel_self:
        if _WIN_ABS_PATH_RE.search(text):
            findings.append({"target": label, "rule": "WINDOWS_ABS_PATH"})
        if _PRIVATE_HOME_RE.search(text):
            findings.append({"target": label, "rule": "LOCAL_HOME_PATH"})
    if _SECRET_TOKEN_RE.search(text):
        findings.append({"target": label, "rule": "SECRET_TOKEN_PATTERN"})
    low = text.lower()
    for term in extra_terms:
        if term.lower() in low:
            findings.append({"target": label, "rule": "EXTRA_BLOCKLIST_MATCH"})


def run_sentinel(repo_root: Path, *, pyz_path: Path | None, extra_blocklist: Path | None) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    extra_terms = _load_extra_terms(extra_blocklist)
    files_scanned = 0

    for path in sorted(repo_root.rglob("*")):
        if any(part in _SKIP_DIRS for part in path.parts) or not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()
        files_scanned += 1
        _scan_text(f"path:{rel}", rel, extra_terms, findings)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append({"target": rel, "rule": "NON_UTF8_FILE_IN_SOURCE_TREE"})
            continue
        _scan_text(rel, text, extra_terms, findings, allow_sentinel_self=(rel == "scripts/leak_sentinel.py"))

    # Scan full Git history, authors, emails, commit messages, and tags
    git_log = subprocess.run(
        ["git", "-C", str(repo_root), "log", "--all", "--format=%H %an <%ae> %cn <%ce> %s %b"],
        capture_output=True,
        text=True,
        check=False,
    )
    if git_log.returncode == 0:
        _scan_text("git:log", git_log.stdout, extra_terms, findings)
    git_tags = subprocess.run(["git", "-C", str(repo_root), "tag", "-l", "-n9"], capture_output=True, text=True, check=False)
    if git_tags.returncode == 0 and git_tags.stdout:
        _scan_text("git:tags", git_tags.stdout, extra_terms, findings)

    # Scan built zipapp members for leaks, bytecode, and deterministic timestamps
    pyz_members = 0
    if pyz_path and pyz_path.exists():
        with zipfile.ZipFile(pyz_path, "r") as zf:
            for info in zf.infolist():
                pyz_members += 1
                if info.filename.endswith(".pyc") or "__pycache__" in info.filename:
                    findings.append({"target": f"pyz:{info.filename}", "rule": "BYTECODE_IN_PYZ"})
                if info.date_time != (2026, 1, 1, 0, 0, 0):
                    findings.append({"target": f"pyz:{info.filename}", "rule": "NON_DETERMINISTIC_ZIP_TIMESTAMP"})
                data = zf.read(info.filename).decode("utf-8", errors="replace")
                _scan_text(f"pyz:{info.filename}", data, extra_terms, findings)

    return {
        "ok": len(findings) == 0,
        "files_scanned": files_scanned,
        "pyz_members_scanned": pyz_members,
        "finding_count": len(findings),
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run public release leak and hygiene sentinel")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    parser.add_argument("--pyz", type=Path, default=REPO_ROOT / "dist" / "baton.pyz")
    parser.add_argument("--extra-blocklist", type=Path, default=None)
    args = parser.parse_args()

    result = run_sentinel(args.repo.resolve(), pyz_path=args.pyz, extra_blocklist=args.extra_blocklist)
    sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
