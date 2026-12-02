#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Public release hygiene and leak sentinel for source tree, Git history, tags, and dist archives."""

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
_PRIVATE_PROD_HANDOFF_RE = re.compile(r"\bho_202[0-9]{5}_[0-9]{6}_[0-9a-f]{6}\b")
_SKIP_DIRS = {".git", "__pycache__", "dist", ".venv", "venv"}
_CJK_ALLOWED_FILES = frozenset({
    "README.zh-CN.md",
    "scripts/_fig_i18n_zh.py",
    "docs/assets/banner-zh-light.svg",
    "docs/assets/banner-zh-dark.svg",
    "docs/assets/fig-clean-window-zh-light.svg",
    "docs/assets/fig-clean-window-zh-dark.svg",
    "docs/assets/fig-three-pillars-zh-light.svg",
    "docs/assets/fig-three-pillars-zh-dark.svg",
    "docs/assets/fig-vs-comparison-zh-light.svg",
    "docs/assets/fig-vs-comparison-zh-dark.svg",
    "docs/assets/fig-token-savings-zh-light.svg",
    "docs/assets/fig-token-savings-zh-dark.svg",
    "docs/assets/fig-mechanism-flow-zh-light.svg",
    "docs/assets/fig-mechanism-flow-zh-dark.svg",
    "docs/assets/fig-four-ai-robustness-zh-light.svg",
    "docs/assets/fig-four-ai-robustness-zh-dark.svg",
    "docs/assets/fig-benchmark-highlights-zh-light.svg",
    "docs/assets/fig-benchmark-highlights-zh-dark.svg",
    "docs/assets/fig-optimization-bounds-zh-light.svg",
    "docs/assets/fig-optimization-bounds-zh-dark.svg",
})
_CJK_ALLOWED_BASENAMES = frozenset(Path(p).name for p in _CJK_ALLOWED_FILES)
_README_LANG_SWITCH_MAX_LINE = 10
_README_LANG_SWITCH_LINE_RE = re.compile(
    r"^\s*(?:<p[^>]*>\s*)?(?:\*\*English\*\*|<strong>English</strong>)\s*\|\s*"
    r"(?:\[\u7b80\u4f53\u4e2d\u6587\]\(README\.zh-CN\.md\)|"
    r"<a\s+href=\"README\.zh-CN\.md\">\u7b80\u4f53\u4e2d\u6587</a>)"
    r"(?:\s*</p>)?\s*$"
)


def _strip_allowed_readme_switch_lines(text: str) -> str:
    kept: list[str] = []
    matched = 0
    for idx, line in enumerate(text.splitlines()):
        if idx < _README_LANG_SWITCH_MAX_LINE and matched == 0 and _README_LANG_SWITCH_LINE_RE.match(line):
            matched += 1
            continue
        kept.append(line)
    return "\n".join(kept)


def _load_extra_terms(path: Path | None) -> list[str]:
    if not path or not path.exists():
        return []
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def _scan_text(
    label: str,
    text: str,
    extra_terms: list[str],
    findings: list[dict[str, Any]],
    *,
    allow_sentinel_self: bool = False,
    allow_cjk: bool = False,
    cjk_text: str | None = None,
) -> None:
    if not allow_cjk and _CJK_RE.search(text if cjk_text is None else cjk_text):
        findings.append({"target": label, "rule": "CJK_OR_FULLWIDTH_CHAR"})
    if not allow_sentinel_self:
        if _WIN_ABS_PATH_RE.search(text):
            findings.append({"target": label, "rule": "WINDOWS_ABS_PATH"})
        if _PRIVATE_HOME_RE.search(text):
            findings.append({"target": label, "rule": "LOCAL_HOME_PATH"})
        if _PRIVATE_PROD_HANDOFF_RE.search(text):
            findings.append({"target": label, "rule": "PRIVATE_PROD_HANDOFF_ID"})
    if _SECRET_TOKEN_RE.search(text):
        findings.append({"target": label, "rule": "SECRET_TOKEN_PATTERN"})
    low = text.lower()
    for term in extra_terms:
        t_low = term.lower()
        if t_low.isdigit():
            if re.search(rf"(?<![0-9]){re.escape(t_low)}(?![0-9])", low):
                findings.append({"target": label, "rule": "EXTRA_BLOCKLIST_MATCH"})
        elif t_low in low:
            findings.append({"target": label, "rule": "EXTRA_BLOCKLIST_MATCH"})


def _scan_zip_archive(
    zip_path: Path,
    prefix: str,
    extra_terms: list[str],
    findings: list[dict[str, Any]],
) -> int:
    members = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            members += 1
            if Path(info.filename).name in _CJK_ALLOWED_BASENAMES:
                findings.append({"target": f"{prefix}:{info.filename}", "rule": "LOCALIZED_DOC_IN_ARCHIVE"})
            if info.filename.endswith(".pyc") or "__pycache__" in info.filename:
                findings.append({"target": f"{prefix}:{info.filename}", "rule": "BYTECODE_IN_ARCHIVE"})
            if info.date_time != (1980, 1, 1, 0, 0, 0):
                findings.append(
                    {"target": f"{prefix}:{info.filename}", "rule": "NON_DETERMINISTIC_ZIP_TIMESTAMP"}
                )
            raw = zf.read(info.filename)
            if info.filename.endswith(".pyz"):
                # Inspect embedded zipapp deterministically as well
                import io

                with zipfile.ZipFile(io.BytesIO(raw), "r") as inner:
                    for iinfo in inner.infolist():
                        members += 1
                        if Path(iinfo.filename).name in _CJK_ALLOWED_BASENAMES:
                            findings.append(
                                {
                                    "target": f"{prefix}:{info.filename}!{iinfo.filename}",
                                    "rule": "LOCALIZED_DOC_IN_ARCHIVE",
                                }
                            )
                        if iinfo.filename.endswith(".pyc") or "__pycache__" in iinfo.filename:
                            findings.append(
                                {"target": f"{prefix}:{info.filename}!{iinfo.filename}", "rule": "BYTECODE_IN_PYZ"}
                            )
                        if iinfo.date_time != (1980, 1, 1, 0, 0, 0):
                            findings.append(
                                {
                                    "target": f"{prefix}:{info.filename}!{iinfo.filename}",
                                    "rule": "NON_DETERMINISTIC_ZIP_TIMESTAMP",
                                }
                            )
                        data = inner.read(iinfo.filename).decode("utf-8", errors="replace")
                        _scan_text(f"{prefix}:{info.filename}!{iinfo.filename}", data, extra_terms, findings)
            else:
                data = raw.decode("utf-8", errors="replace")
                _scan_text(f"{prefix}:{info.filename}", data, extra_terms, findings)
    return members


def run_sentinel(
    repo_root: Path,
    *,
    pyz_path: Path | None,
    dist_dir: Path | None,
    extra_blocklist: Path | None,
) -> dict[str, Any]:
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
        allow_cjk = rel in _CJK_ALLOWED_FILES
        cjk_text = _strip_allowed_readme_switch_lines(text) if rel == "README.md" else None
        _scan_text(
            rel,
            text,
            extra_terms,
            findings,
            allow_sentinel_self=(rel == "scripts/leak_sentinel.py"),
            allow_cjk=allow_cjk,
            cjk_text=cjk_text,
        )

    # Verify zero tracked .pyz files in Git
    tracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "*.pyz"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    tracked_pyz = [ln.strip() for ln in tracked.stdout.splitlines() if ln.strip()]
    for item in tracked_pyz:
        findings.append({"target": f"git:{item}", "rule": "TRACKED_PYZ_IN_GIT"})

    # Scan full Git history, authors, emails, commit messages, and tags
    git_log = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "-c",
            "i18n.logOutputEncoding=utf-8",
            "log",
            "--all",
            "--format=%H %an <%ae> %cn <%ce> %s %b",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if git_log.returncode == 0:
        _scan_text("git:log", git_log.stdout, extra_terms, findings)
    git_tags = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "-c",
            "i18n.logOutputEncoding=utf-8",
            "tag",
            "-l",
            "-n9",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if git_tags.returncode == 0 and git_tags.stdout:
        _scan_text("git:tags", git_tags.stdout, extra_terms, findings)

    archive_members = 0
    if pyz_path and pyz_path.exists():
        archive_members += _scan_zip_archive(pyz_path, "pyz", extra_terms, findings)
    if dist_dir and dist_dir.exists():
        for rel_zip in ("antigravity-plugin.zip", "universal-skill/baton-relay.zip"):
            zp = dist_dir / rel_zip
            if zp.exists():
                archive_members += _scan_zip_archive(zp, f"dist/{rel_zip}", extra_terms, findings)

    return {
        "ok": len(findings) == 0,
        "files_scanned": files_scanned,
        "tracked_pyz_count": len(tracked_pyz),
        "archive_members_scanned": archive_members,
        "finding_count": len(findings),
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run public release leak and hygiene sentinel")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    parser.add_argument("--pyz", type=Path, default=REPO_ROOT / "dist" / "baton.pyz")
    parser.add_argument("--dist-dir", type=Path, default=REPO_ROOT / "dist")
    parser.add_argument("--extra-blocklist", type=Path, default=None)
    args = parser.parse_args()

    result = run_sentinel(
        args.repo.resolve(),
        pyz_path=args.pyz,
        dist_dir=args.dist_dir,
        extra_blocklist=args.extra_blocklist,
    )
    sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
