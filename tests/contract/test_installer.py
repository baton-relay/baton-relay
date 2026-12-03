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
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import install as install_mod  # noqa: E402
from scripts import validate_plugin  # noqa: E402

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

    def test_validate_plugin_filter_and_strict_blocking_matrix(self) -> None:
        root_warn = {
            "severity": "warning",
            "file": "AGENTS.md",
            "message": "never loaded: plugins load rules only from rules/. Move it to rules/AGENTS.md",
        }
        other_warn = {"severity": "warning", "file": "plugin.json", "message": "logo file missing"}
        root_err = {"severity": "error", "file": "AGENTS.md", "message": "malformed file"}
        rules_warn = {"severity": "warning", "file": "rules/AGENTS.md", "message": "rule warning"}

        def _report(findings: list[dict[str, str]]) -> str:
            return json.dumps({
                "dir": str(REPO_ROOT),
                "manifest": "plugin.json",
                "name": "baton-relay",
                "agentPluginsSpec": False,
                "components": {"hooks": 1, "rules": 1, "skills": 1},
                "findings": findings,
            })

        ok_res = validate_plugin.filter_source_root_validation(_report([root_warn]), returncode=0)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["findings"], [root_warn])
        self.assertEqual(ok_res["filtered_findings"], [root_warn])
        self.assertEqual(ok_res["blocking_findings"], [])

        blocking_cases = [
            ("extra_warning", _report([root_warn, other_warn]), 0, [root_warn, other_warn]),
            ("root_agents_error", _report([root_err]), 1, [root_err]),
            ("rules_agents_warning", _report([rules_warn]), 0, [rules_warn]),
            ("nonzero_exit_only_warn", _report([root_warn]), 1, [root_warn]),
            ("invalid_json", "{corrupt-json", 0, []),
            ("missing_findings_key", json.dumps({"name": "baton-relay"}), 0, []),
        ]
        for label, stdout_txt, rc, expected_raw in blocking_cases:
            with self.subTest(case=label):
                res = validate_plugin.filter_source_root_validation(stdout_txt, returncode=rc)
                self.assertFalse(res["ok"], f"Expected block for {label}: {res}")
                self.assertEqual(res["findings"], expected_raw)

        strict_warn = validate_plugin.evaluate_strict_validation(_report([root_warn]), returncode=1)
        self.assertFalse(strict_warn["ok"])
        self.assertEqual(strict_warn["filtered_findings"], [])
        self.assertEqual(strict_warn["blocking_findings"], [root_warn])

        strict_clean = validate_plugin.evaluate_strict_validation(_report([]), returncode=0)
        self.assertTrue(strict_clean["ok"])
        self.assertEqual(validate_plugin.detect_validate_mode(REPO_ROOT), "source")

    def test_antigravity_dry_run_and_shared_validator_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()

            rc, dry_src = _run_install(
                "--host", "antigravity", "--dry-run", "--home-dir", str(home),
                "--source-dir", str(REPO_ROOT), "--json",
            )
            self.assertEqual(rc, 0, dry_src)
            self.assertTrue(dry_src["ok"])
            self.assertEqual(dry_src["results"][0]["validate_mode"], "source")
            self.assertTrue(any("validate_plugin.py" in s and "--mode source" in s for s in dry_src["next_steps"]))
            self.assertFalse(any("--strict" in s for s in dry_src["next_steps"]))

            ag_dist_like = root / "antigravity-plugin"
            (ag_dist_like / "skills" / "baton-relay" / "scripts").mkdir(parents=True)
            (ag_dist_like / "plugin.json").write_text('{"name":"baton-relay"}', encoding="utf-8")
            (ag_dist_like / "hooks.json").write_text('{"baton-relay":{}}', encoding="utf-8")
            (ag_dist_like / "skills" / "baton-relay" / "scripts" / "baton.pyz").write_bytes(b"PK")

            rc_d, dry_dist = _run_install(
                "--host", "antigravity", "--dry-run", "--home-dir", str(home),
                "--source-dir", str(ag_dist_like), "--json",
            )
            self.assertEqual(rc_d, 0, dry_dist)
            self.assertEqual(dry_dist["results"][0]["validate_mode"], "dist")
            self.assertTrue(any("--strict" in s for s in dry_dist["next_steps"]))

            # Live _handle_antigravity wiring with mocked agy CLI
            seen_cmds: list[list[str]] = []

            def _fake_sub(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
                seen_cmds.append(list(cmd))
                if cmd[1:3] == ["plugin", "validate"]:
                    if "--strict" in cmd:
                        return subprocess.CompletedProcess(cmd, 1, json.dumps({"findings": [{"severity": "warning", "file": "AGENTS.md", "message": "ignored"}]}), "strict failed")
                    return subprocess.CompletedProcess(cmd, 0, json.dumps({"findings": [{"severity": "warning", "file": "AGENTS.md", "message": "never loaded"}]}), "")
                return subprocess.CompletedProcess(cmd, 0, "installed", "")

            with mock.patch.object(install_mod.shutil, "which", return_value="agy"), \
                 mock.patch.object(validate_plugin.subprocess, "run", side_effect=_fake_sub), \
                 mock.patch.object(install_mod.subprocess, "run", side_effect=_fake_sub):
                ok_inst = install_mod._handle_antigravity(
                    "install", REPO_ROOT, home, has_plugin_manifest=True, dry_run=False, isolated_home=False,
                )
                self.assertTrue(ok_inst["ok"])
                self.assertEqual(ok_inst["validate_mode"], "source")
                self.assertEqual(len(ok_inst["validation"]["filtered_findings"]), 1)
                self.assertEqual(seen_cmds[0][:4], ["agy", "plugin", "validate", "--json"])
                self.assertEqual(seen_cmds[1][:3], ["agy", "plugin", "install"])

                with self.assertRaises(install_mod.InstallError) as ctx:
                    install_mod._handle_antigravity(
                        "install", ag_dist_like, home, has_plugin_manifest=True, dry_run=False, isolated_home=False,
                    )
                self.assertEqual(ctx.exception.code, "PLUGIN_VALIDATE_FAILED")


if __name__ == "__main__":
    unittest.main()
