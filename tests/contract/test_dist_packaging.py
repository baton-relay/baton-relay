# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for deterministic distribution bundles, zero dual-tree leaks, and unpacked execution."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import build_dist as build_dist_mod  # noqa: E402
from scripts.build_pyz import FIXED_ZIP_TIME, build_pyz_bytes  # noqa: E402

PY_EXE = sys.executable
BUILD_DIST_SCRIPT = REPO_ROOT / "scripts" / "build_dist.py"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


class DistPackagingContractTests(unittest.TestCase):
    def test_deterministic_dist_build_and_three_way_pyz_equality(self) -> None:
        expected_pyz = build_pyz_bytes(REPO_ROOT)

        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            out1 = Path(tmp1) / "dist"
            out2 = Path(tmp2) / "dist"

            r1 = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out1)], cwd=REPO_ROOT)
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)
            r2 = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out2)], cwd=REPO_ROOT)
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)

            # Verify mode passes on clean build
            v1 = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--verify", "--out-dir", str(out1)], cwd=REPO_ROOT)
            self.assertEqual(v1.returncode, 0, v1.stderr or v1.stdout)

            # Byte-identical archives, pyz, and SHA256SUMS across independent builds
            for rel in ("baton.pyz", "antigravity-plugin.zip", "universal-skill/baton-relay.zip", "SHA256SUMS"):
                b1 = (out1 / rel).read_bytes()
                b2 = (out2 / rel).read_bytes()
                self.assertEqual(b1, b2, f"Non-deterministic output bytes for {rel}")

            # 3-way baton.pyz byte equality across unpacked targets
            ag_pyz = out1 / "antigravity-plugin" / "skills" / "baton-relay" / "scripts" / "baton.pyz"
            uni_pyz = out1 / "universal-skill" / "baton-relay" / "scripts" / "baton.pyz"
            for copy_path in (out1 / "baton.pyz", ag_pyz, uni_pyz):
                self.assertTrue(copy_path.is_file(), f"Missing {copy_path}")
                self.assertEqual(copy_path.read_bytes(), expected_pyz)

            # Validate SHA256SUMS lines and digests
            sums_lines = (out1 / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(sums_lines), 3)
            for line in sums_lines:
                digest, rel = line.split("  ", 1)
                self.assertEqual(hashlib.sha256((out1 / rel).read_bytes()).hexdigest(), digest)

    def test_zero_second_source_tree_and_zip_hygiene(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist"
            res = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out)], cwd=REPO_ROOT)
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

            ag_dir = out / "antigravity-plugin"
            uni_dir = out / "universal-skill" / "baton-relay"

            # Unpacked trees: single SKILL.md and zero second source tree
            self.assertEqual(
                [p.relative_to(ag_dir).as_posix() for p in ag_dir.rglob("SKILL.md")],
                ["skills/baton-relay/SKILL.md"],
            )
            self.assertEqual(
                [p.relative_to(uni_dir).as_posix() for p in uni_dir.rglob("SKILL.md")],
                ["SKILL.md"],
            )
            for bundle_dir in (ag_dir, uni_dir):
                for p in bundle_dir.rglob("*"):
                    parts = set(p.relative_to(bundle_dir).parts)
                    self.assertFalse(parts & {"src", "baton_core", "baton.py", "__pycache__"}, f"Prohibited entry: {p}")
                    self.assertFalse(p.name.endswith(".pyc"), f"Bytecode leaked: {p}")

            # Zip archives: deterministic timestamps, sorted members, zero second source tree
            for zip_path, expected_prefix in (
                (out / "antigravity-plugin.zip", ""),
                (out / "universal-skill" / "baton-relay.zip", "baton-relay/"),
            ):
                with zipfile.ZipFile(zip_path, "r") as zf:
                    names = zf.namelist()
                    self.assertEqual(names, sorted(names))
                    for info in zf.infolist():
                        self.assertEqual(info.date_time, FIXED_ZIP_TIME)
                        self.assertTrue(info.filename.startswith(expected_prefix))
                        parts = set(info.filename.split("/"))
                        self.assertFalse(
                            parts & {"src", "baton_core", "baton.py", "__pycache__"},
                            f"Prohibited zip member: {info.filename}",
                        )
                        self.assertFalse(info.filename.endswith(".pyc"))

            # Verify catches injected second source tree
            rogue = uni_dir / "scripts" / "baton_core"
            rogue.mkdir(parents=True)
            (rogue / "__init__.py").write_text("", encoding="utf-8")
            bad = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--verify", "--out-dir", str(out)], cwd=REPO_ROOT)
            self.assertNotEqual(bad.returncode, 0)

    def test_unpacked_bundles_execute_without_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "dist"
            runner_cwd = root / "isolated_cwd"
            state_dir = root / "state"
            runner_cwd.mkdir()
            state_dir.mkdir()

            res = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out)], cwd=REPO_ROOT)
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

            env = _clean_env()
            ag_pyz = out / "antigravity-plugin" / "skills" / "baton-relay" / "scripts" / "baton.pyz"
            uni_root = out / "universal-skill" / "baton-relay"
            uni_pyz = uni_root / "scripts" / "baton.pyz"

            for pyz in (ag_pyz, uni_pyz):
                demo = _run([PY_EXE, "-B", str(pyz), "--json", "demo"], cwd=runner_cwd, env=env)
                self.assertEqual(demo.returncode, 0, demo.stderr or demo.stdout)
                payload = json.loads(demo.stdout)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["tamper_check"]["detected_code"], "ARTIFACT_DRIFT")

            # Unpacked universal t1_hooks.py must import baton_core from scripts/baton.pyz
            t1_unpacked = uni_root / "adapters" / "universal" / "t1_hooks.py"
            t1_res = _run(
                [PY_EXE, "-B", str(t1_unpacked), "--host", "claude", "--event", "PreToolUse"],
                cwd=runner_cwd,
                env=env,
                stdin_text=json.dumps({"tool_name": "Read", "tool_input": {"limit": 650}}),
            )
            self.assertEqual(t1_res.returncode, 0, t1_res.stderr or t1_res.stdout)
            t1_out = json.loads(t1_res.stdout)
            self.assertTrue(t1_out["continue"])
            self.assertNotIn("permissionDecision", t1_out["hookSpecificOutput"])
            self.assertIn("Large read advisory", t1_out["hookSpecificOutput"]["additionalContext"])

            # Unpacked universal t2_loop.py --dry-run must also resolve baton_core from scripts/baton.pyz
            t2_unpacked = uni_root / "adapters" / "universal" / "t2_loop.py"
            t2_res = _run(
                [
                    PY_EXE,
                    "-B",
                    str(t2_unpacked),
                    "--worktree",
                    str(runner_cwd),
                    "--state-dir",
                    str(state_dir),
                    "--runner",
                    "claude",
                    "--prompt",
                    "Bundle check",
                    "--allow-headless-exec",
                    "--dry-run",
                    "--json",
                ],
                cwd=runner_cwd,
                env=env,
            )
            self.assertEqual(t2_res.returncode, 0, t2_res.stderr or t2_res.stdout)
            self.assertTrue(json.loads(t2_res.stdout)["dry_run"])

            self.assertEqual(list(out.rglob("__pycache__")), [])

    def test_svg_figures_deterministic_and_excluded_from_dist_zips(self) -> None:
        render_script = REPO_ROOT / "scripts" / "render_figures.py"
        chk = _run([PY_EXE, "-B", str(render_script), "--check"], cwd=REPO_ROOT)
        self.assertEqual(chk.returncode, 0, chk.stderr or chk.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist"
            res = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out)], cwd=REPO_ROOT)
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

            for zip_path in (
                out / "antigravity-plugin.zip",
                out / "universal-skill" / "baton-relay.zip",
            ):
                with zipfile.ZipFile(zip_path, "r") as zf:
                    for name in zf.namelist():
                        self.assertFalse(
                            name.startswith("docs/") or "/docs/" in name or "docs/assets" in name,
                            f"Documentation assets leaked into release archive {zip_path}: {name}",
                        )

    def test_antigravity_bundle_readme_launcher_mode_and_root_agents_absence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist"
            res = _run([PY_EXE, "-B", str(BUILD_DIST_SCRIPT), "--out-dir", str(out)], cwd=REPO_ROOT)
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

            ag_dir = out / "antigravity-plugin"
            ag_zip = out / "antigravity-plugin.zip"
            expected_readme = (REPO_ROOT / "adapters" / "antigravity" / "PLUGIN_README.md").read_bytes().replace(b"\r\n", b"\n")

            self.assertTrue((ag_dir / "README.md").is_file())
            self.assertEqual((ag_dir / "README.md").read_bytes(), expected_readme)
            self.assertTrue((ag_dir / "assets" / "logo.svg").is_file())
            self.assertTrue((ag_dir / "rules" / "AGENTS.md").is_file())
            self.assertFalse((ag_dir / "AGENTS.md").exists())

            launcher = ag_dir / "adapters" / "antigravity" / "launch_hook.cmd"
            self.assertTrue(launcher.is_file())
            self.assertNotIn(b"\r", launcher.read_bytes())
            if os.name != "nt":
                self.assertEqual(stat.S_IFMT(launcher.stat().st_mode) | stat.S_IMODE(launcher.stat().st_mode), 0o100755)

            with zipfile.ZipFile(ag_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("README.md", names)
                self.assertIn("assets/logo.svg", names)
                self.assertIn("rules/AGENTS.md", names)
                self.assertNotIn("AGENTS.md", names)
                self.assertEqual(zf.read("README.md"), expected_readme)
                linfo = zf.getinfo("adapters/antigravity/launch_hook.cmd")
                self.assertEqual(linfo.external_attr >> 16, 0o100755)
                self.assertNotIn(b"\r", zf.read("adapters/antigravity/launch_hook.cmd"))

            # verify_dist rejects injected root AGENTS.md and wrong launcher permissions
            (ag_dir / "AGENTS.md").write_text("# Leaked root AGENTS\n", encoding="utf-8")
            bad_errors = build_dist_mod.verify_dist(REPO_ROOT, out)
            self.assertTrue(any("root AGENTS.md" in err for err in bad_errors), bad_errors)
            (ag_dir / "AGENTS.md").unlink()
            (ag_dir / "README.md").unlink()
            missing_errors = build_dist_mod.verify_dist(REPO_ROOT, out)
            self.assertTrue(any("README.md" in err for err in missing_errors), missing_errors)


if __name__ == "__main__":
    unittest.main()
