# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for scripts/leak_sentinel.py CJK whitelist and strict hygiene guards."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_dist  # noqa: E402
import leak_sentinel  # noqa: E402

ZH_LABEL = "\u7b80\u4f53\u4e2d\u6587"
ZH_SAMPLE = "\u9884\u7784\u63a5\u529b\u7cfb\u7edf\u4e2d\u6587\u8bf4\u660e\u9875\u3002"
SWITCHER_MD = f"**English** | [{ZH_LABEL}](README.zh-CN.md)"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Sentinel Tester",
            "GIT_AUTHOR_EMAIL": "tester@baton-relay.local",
            "GIT_COMMITTER_NAME": "Sentinel Tester",
            "GIT_COMMITTER_EMAIL": "tester@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return env


def _init_repo(repo_dir: Path, files: dict[str, str], commit_msg: str = "init clean repo") -> None:
    env = _git_env()
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    for rel, content in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], env=env, check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "i18n.commitEncoding=utf-8", "commit", "-F", "-"],
        input=commit_msg.encode("utf-8"),
        env=env,
        check=True,
        capture_output=True,
    )


def _make_zip(zip_path: Path, members: dict[str, bytes]) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(members.items()):
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)


class LeakSentinelWhitelistTests(unittest.TestCase):
    def test_allows_readme_zh_cn_and_top_switcher_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _init_repo(
                repo,
                {
                    "README.md": f"{SWITCHER_MD}\n\n# Baton Relay\n\nPure English body.\n",
                    "README.zh-CN.md": f"[English](README.md) | **{ZH_LABEL}**\n\n# Baton Relay\n\n{ZH_SAMPLE}\n",
                    "scripts/_fig_i18n_zh.py": f'LABEL = "{ZH_SAMPLE}"\n',
                    "docs/assets/fig-mechanism-flow-zh-light.svg": f"<svg><text>{ZH_SAMPLE}</text></svg>\n",
                    "docs/assets/fig-benchmark-highlights-zh-light.svg": f"<svg><text>{ZH_SAMPLE}</text></svg>\n",
                    "docs/assets/fig-optimization-bounds-zh-light.svg": f"<svg><text>{ZH_SAMPLE}</text></svg>\n",
                    "docs/guide.md": "# Guide\n\nPure English documentation.\n",
                },
            )
            res = leak_sentinel.run_sentinel(repo, pyz_path=None, dist_dir=None, extra_blocklist=None)
            self.assertTrue(res["ok"], res["findings"])
            self.assertEqual(res["finding_count"], 0)

    def test_readme_zh_cn_still_blocks_paths_secrets_ids_and_blocklist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            win_path = "C" + ":" + "\\" + "Users" + "\\" + "alice" + "\\" + "file.txt"
            secret = "ghp" + "_" + "A" * 24
            prod_id = "ho_202" + "61130_" + "123456_" + "abcdef"
            blocklist = Path(tmp) / "blocklist.txt"
            blocklist.write_text("ForbiddenInternalProject\n", encoding="utf-8")
            _init_repo(
                repo,
                {
                    "README.md": f"{SWITCHER_MD}\n\nPure English.\n",
                    "README.zh-CN.md": (
                        f"{ZH_SAMPLE}\n"
                        f"path={win_path}\n"
                        f"token={secret}\n"
                        f"handoff={prod_id}\n"
                        "term=ForbiddenInternalProject\n"
                    ),
                },
            )
            res = leak_sentinel.run_sentinel(repo, pyz_path=None, dist_dir=None, extra_blocklist=blocklist)
            self.assertFalse(res["ok"])
            rules = {f["rule"] for f in res["findings"] if f["target"] == "README.zh-CN.md"}
            self.assertNotIn("CJK_OR_FULLWIDTH_CHAR", rules)
            self.assertIn("WINDOWS_ABS_PATH", rules)
            self.assertIn("LOCAL_HOME_PATH", rules)
            self.assertIn("PRIVATE_PROD_HANDOFF_ID", rules)
            self.assertIn("SECRET_TOKEN_PATTERN", rules)
            self.assertIn("EXTRA_BLOCKLIST_MATCH", rules)

    def test_blocks_out_of_bounds_cjk_in_readme_other_files_and_git_log(self) -> None:
        cases = [
            ("readme_body", {"README.md": f"{SWITCHER_MD}\n\nBody {ZH_SAMPLE}\n"}, "README.md", "clean commit"),
            ("readme_trailing_cjk", {"README.md": f"{SWITCHER_MD} {ZH_SAMPLE}\n"}, "README.md", "clean commit"),
            ("readme_below_top", {"README.md": "\n" * 12 + f"{SWITCHER_MD}\n"}, "README.md", "clean commit"),
            ("readme_dup_switcher", {"README.md": f"{SWITCHER_MD}\n{SWITCHER_MD}\n"}, "README.md", "clean commit"),
            ("other_doc", {"docs/other.md": f"{ZH_SAMPLE}\n"}, "docs/other.md", "clean commit"),
            ("git_commit", {"README.md": "Pure English.\n"}, "git:log", f"add {ZH_LABEL}"),
        ]
        for name, files, expected_target, commit_msg in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                repo.mkdir()
                _init_repo(repo, files, commit_msg=commit_msg)
                res = leak_sentinel.run_sentinel(repo, pyz_path=None, dist_dir=None, extra_blocklist=None)
                self.assertFalse(res["ok"], f"Expected failure for case={name}")
                hits = {(f["target"], f["rule"]) for f in res["findings"]}
                self.assertIn((expected_target, "CJK_OR_FULLWIDTH_CHAR"), hits)

    def test_blocks_cjk_and_localized_doc_in_pyz_and_dist_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _init_repo(repo, {"README.md": f"{SWITCHER_MD}\n\nPure English.\n"})

            pyz_path = root / "dist" / "baton.pyz"
            _make_zip(pyz_path, {"__main__.py": b"print('ok')\n", "README.zh-CN.md": ZH_SAMPLE.encode("utf-8")})

            dist_zip = root / "dist" / "antigravity-plugin.zip"
            _make_zip(dist_zip, {"README.zh-CN.md": ZH_SAMPLE.encode("utf-8")})

            res = leak_sentinel.run_sentinel(repo, pyz_path=pyz_path, dist_dir=root / "dist", extra_blocklist=None)
            self.assertFalse(res["ok"])
            hits = {(f["target"], f["rule"]) for f in res["findings"]}
            self.assertIn(("pyz:README.zh-CN.md", "LOCALIZED_DOC_IN_ARCHIVE"), hits)
            self.assertIn(("pyz:README.zh-CN.md", "CJK_OR_FULLWIDTH_CHAR"), hits)
            self.assertIn(("dist/antigravity-plugin.zip:README.zh-CN.md", "LOCALIZED_DOC_IN_ARCHIVE"), hits)
            self.assertIn(("dist/antigravity-plugin.zip:README.zh-CN.md", "CJK_OR_FULLWIDTH_CHAR"), hits)

    def test_root_agents_and_plugin_readme_are_pure_english_and_bundle_scoped(self) -> None:
        root_agents = REPO_ROOT / "AGENTS.md"
        plugin_readme = REPO_ROOT / "adapters" / "antigravity" / "PLUGIN_README.md"
        self.assertTrue(root_agents.is_file())
        self.assertTrue(plugin_readme.is_file())

        for rel_label, fp in (("AGENTS.md", root_agents), ("adapters/antigravity/PLUGIN_README.md", plugin_readme)):
            text = fp.read_text(encoding="utf-8")
            local_findings: list[dict[str, str]] = []
            leak_sentinel._scan_text(rel_label, text, [], local_findings)
            self.assertEqual(local_findings, [], f"Sentinel findings in {rel_label}: {local_findings}")

        readme_txt = plugin_readme.read_text(encoding="utf-8")
        self.assertNotIn("README.zh-CN.md", readme_txt)
        self.assertNotIn("docs/", readme_txt)
        self.assertNotIn("docs/assets", readme_txt)

        packaged_members = set(build_dist.ANTIGRAVITY_WHITELIST) | set(build_dist.ANTIGRAVITY_REMAPPED.keys()) | {build_dist.ANTIGRAVITY_PYZ_REL}
        for match in re.finditer(r'(?:src|href)="([^"]+)"|\[[^\]]*\]\(([^)]+)\)', readme_txt):
            target = (match.group(1) or match.group(2) or "").strip()
            if not target or target.startswith(("http://", "https://", "#")):
                continue
            self.assertIn(target, packaged_members, f"PLUGIN_README.md references unbundled path: {target}")

    def test_blocks_cjk_or_lang_switcher_in_plugin_readme(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _init_repo(
                repo,
                {
                    "README.md": f"{SWITCHER_MD}\n\n# Baton Relay\n",
                    "adapters/antigravity/PLUGIN_README.md": f"{SWITCHER_MD}\n\n# Baton Relay\n",
                },
            )
            res = leak_sentinel.run_sentinel(repo, pyz_path=None, dist_dir=None, extra_blocklist=None)
            self.assertFalse(res["ok"])
            hits = {(f["target"], f["rule"]) for f in res["findings"]}
            self.assertIn(("adapters/antigravity/PLUGIN_README.md", "CJK_OR_FULLWIDTH_CHAR"), hits)


if __name__ == "__main__":
    unittest.main()
