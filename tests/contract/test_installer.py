# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for scripts/install.py cross-platform install, hooks, verify, and uninstall."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.py"
BUILD_DIST_SCRIPT = REPO_ROOT / "scripts" / "build_dist.py"
PY_EXE = sys.executable


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_install(*args: str) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [PY_EXE, "-B", "-X", "utf8", "-u", str(INSTALL_SCRIPT), *args],
        cwd=str(REPO_ROOT),
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(proc.stdout)
    return proc.returncode, payload


def _parse_cmd_tokens(cmd: str) -> list[str]:
    tokens = shlex.split(cmd, posix=(os.name != "nt"))
    return [t[1:-1] if len(t) >= 2 and t[0] == '"' and t[-1] == '"' else t for t in tokens]


class InstallerContractTests(unittest.TestCase):
    def test_auto_dry_run_detects_hosts_without_mutating_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            (home / ".claude").mkdir(parents=True)
            (home / ".gemini").mkdir(parents=True)

            rc, data = _run_install(
                "--host", "auto", "--dry-run", "--with-hooks", "--json",
                "--home-dir", str(home), "--source-dir", str(REPO_ROOT),
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["action"], "dry_run")
            self.assertEqual(sorted(data["detected_hosts"]), ["claude", "gemini"])
            self.assertFalse((home / ".claude" / "skills" / "baton-relay").exists())
            self.assertFalse((home / ".claude" / "settings.json").exists())
            self.assertFalse((home / ".gemini" / "skills" / "baton-relay").exists())

    def test_claude_with_hooks_idempotent_backup_and_preserves_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            claude_dir = home / ".claude"
            claude_dir.mkdir(parents=True)
            settings_path = claude_dir / "settings.json"
            initial_cfg = {
                "model": "custom-model",
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user-guard"}]}
                    ]
                },
            }
            settings_path.write_text(json.dumps(initial_cfg, indent=2), encoding="utf-8")

            rc1, d1 = _run_install("--host", "claude", "--with-hooks", "--home-dir", str(home), "--json")
            self.assertEqual(rc1, 0, d1)
            self.assertTrue(d1["ok"])
            self.assertTrue(d1["adapters_synced"])
            self.assertTrue(d1["hooks_updated"])
            self.assertIsNotNone(d1["backup_path"])
            self.assertTrue(Path(d1["backup_path"]).is_file())

            merged1 = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(merged1["model"], "custom-model")
            pre_groups = merged1["hooks"]["PreToolUse"]
            self.assertEqual(len(pre_groups), 2)
            self.assertEqual(pre_groups[0]["hooks"][0]["command"], "echo user-guard")
            baton_cmd = pre_groups[1]["hooks"][0]["command"]
            toks = _parse_cmd_tokens(baton_cmd)
            self.assertEqual(Path(toks[0]).resolve(), Path(PY_EXE).resolve())
            expected_t1 = (home / ".claude" / "skills" / "baton-relay" / "adapters" / "universal" / "t1_hooks.py").resolve()
            self.assertIn(str(expected_t1), [str(Path(t).resolve()) for t in toks if t.endswith("t1_hooks.py")])

            rc2, d2 = _run_install("--host", "claude", "--with-hooks", "--home-dir", str(home), "--json")
            self.assertEqual(rc2, 0, d2)
            merged2 = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(len(merged2["hooks"]["PreToolUse"]), 2)
            self.assertEqual(len(merged2["hooks"]["Stop"]), 1)
            backups = list(claude_dir.glob("settings.json.bak.*"))
            self.assertEqual(len(backups), 2)

            v_rc, v_data = _run_install("--host", "claude", "--verify", "--home-dir", str(home), "--json")
            self.assertEqual(v_rc, 0, v_data)
            self.assertTrue(v_data["ok"])
            self.assertTrue(v_data["verification"]["hosts"]["claude"]["version_ok"])
            self.assertTrue(v_data["verification"]["hosts"]["claude"]["t1_import_ok"])

    def test_gemini_hooks_with_spaces_and_standalone_adapters_no_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            target_dir = root / "path with spaces" / "baton-relay"

            rc, data = _run_install(
                "--host", "gemini", "--with-hooks", "--target-dir", str(target_dir),
                "--home-dir", str(home), "--json",
            )
            self.assertEqual(rc, 0, data)
            self.assertTrue(data["ok"])
            settings_path = home / ".gemini" / "settings.json"
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(set(cfg["hooks"].keys()), {"BeforeTool", "AfterModel", "AfterTool", "BeforeAgent", "AfterAgent"})

            cmd = cfg["hooks"]["BeforeTool"][0]["hooks"][0]["command"]
            argv = _parse_cmd_tokens(cmd)
            hook_proc = subprocess.run(
                argv, cwd=str(root), env=_clean_env(),
                input=json.dumps({"tool_name": "read_file", "tool_input": {"limit": 10}}),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(hook_proc.returncode, 0, hook_proc.stderr)
            self.assertEqual(json.loads(hook_proc.stdout)["decision"], "allow")

            wt = root / "wt"
            wt.mkdir()
            t2_script = target_dir / "adapters" / "universal" / "t2_loop.py"
            t2_proc = subprocess.run(
                [PY_EXE, "-B", str(t2_script), "--worktree", str(wt), "--state-dir", str(root / "st"),
                 "--runner", "gemini", "--prompt", "hi", "--allow-headless-exec", "--dry-run", "--json"],
                cwd=str(root), env=_clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(t2_proc.returncode, 0, t2_proc.stderr)
            self.assertTrue(json.loads(t2_proc.stdout)["dry_run"])

            v_rc, v_data = _run_install(
                "--host", "gemini", "--verify", "--target-dir", str(target_dir),
                "--home-dir", str(home), "--json",
            )
            self.assertEqual(v_rc, 0, v_data)
            self.assertTrue(v_data["ok"])

            # Broken hook path must fail --verify
            cfg["hooks"]["BeforeTool"][0]["hooks"][0]["command"] = f"{PY_EXE} -B {root / 'missing' / 't1_hooks.py'}"
            settings_path.write_text(json.dumps(cfg), encoding="utf-8")
            bad_rc, bad_data = _run_install(
                "--host", "gemini", "--verify", "--target-dir", str(target_dir),
                "--home-dir", str(home), "--json",
            )
            self.assertNotEqual(bad_rc, 0)
            self.assertFalse(bad_data["ok"])

    def test_duplicate_detection_uninstall_and_corrupt_json_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            (home / ".claude" / "plugins" / "baton-relay").mkdir(parents=True)
            (home / ".claude" / "plugins" / "baton-relay" / "plugin.json").write_text("{}", encoding="utf-8")
            settings_path = home / ".claude" / "settings.json"
            settings_path.write_text(
                json.dumps({"theme": "dark", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}),
                encoding="utf-8",
            )

            rc, _ = _run_install("--host", "claude", "--with-hooks", "--home-dir", str(home), "--json")
            self.assertEqual(rc, 0)
            v_rc, v_data = _run_install("--host", "claude", "--verify", "--home-dir", str(home), "--json")
            self.assertEqual(v_rc, 0, v_data)
            self.assertTrue(v_data["verification"]["duplicates_found"])
            self.assertEqual(v_data["duplicates"][0]["host"], "claude")

            u_rc, u_data = _run_install("--host", "claude", "--uninstall", "--home-dir", str(home), "--json")
            self.assertEqual(u_rc, 0, u_data)
            self.assertTrue(u_data["ok"])
            self.assertTrue(u_data["hooks_updated"])
            self.assertFalse((home / ".claude" / "skills" / "baton-relay").exists())
            restored = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(restored["theme"], "dark")
            self.assertEqual(len(restored["hooks"]["PreToolUse"]), 1)
            self.assertEqual(restored["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "true")

            # Corrupted settings.json fails closed without overwriting
            settings_path.write_text("{corrupt-json", encoding="utf-8")
            c_rc, c_data = _run_install("--host", "claude", "--with-hooks", "--home-dir", str(home), "--json")
            self.assertNotEqual(c_rc, 0)
            self.assertFalse(c_data["ok"])
            self.assertEqual(c_data["error"]["code"], "INVALID_SETTINGS_JSON")
            self.assertEqual(settings_path.read_text(encoding="utf-8"), "{corrupt-json")

    def test_install_from_universal_dist_bundle_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dist = root / "dist"
            home = root / "home"
            home.mkdir()
            b = subprocess.run(
                [PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out_dist)],
                cwd=str(REPO_ROOT), env=_clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(b.returncode, 0, b.stderr)
            uni_src = out_dist / "universal-skill" / "baton-relay"
            rc, data = _run_install("--host", "codex", "--source-dir", str(uni_src), "--home-dir", str(home), "--json")
            self.assertEqual(rc, 0, data)
            self.assertTrue((home / ".codex" / "skills" / "baton-relay" / "scripts" / "baton.pyz").is_file())
            v_rc, v_data = _run_install("--host", "codex", "--verify", "--home-dir", str(home), "--json")
            self.assertEqual(v_rc, 0, v_data)
            self.assertTrue(v_data["ok"])


if __name__ == "__main__":
    unittest.main()
