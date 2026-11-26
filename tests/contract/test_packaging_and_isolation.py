# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for plaintext sync, out-of-tree skill execution, deterministic pyz, and zero repo pollution."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_EXE = sys.executable


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True, check=False)


def _snapshot_tree_state(repo_dir: Path) -> dict[str, str]:
    state: dict[str, str] = {}
    for p in sorted(repo_dir.rglob("*")):
        if ".git" in p.parts:
            continue
        rel = p.relative_to(repo_dir).as_posix()
        if p.is_file():
            state[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        elif p.is_dir():
            state[rel + "/"] = "DIR"
    index_file = repo_dir / ".git" / "index"
    if index_file.exists():
        state[".git/index"] = hashlib.sha256(index_file.read_bytes()).hexdigest()
    return state


class PackagingAndIsolationTests(unittest.TestCase):
    def test_plaintext_sync_and_zero_tracked_pyz(self) -> None:
        sync = _run([PY_EXE, "-B", str(REPO_ROOT / "scripts" / "sync_skill_tree.py"), "--check"], cwd=REPO_ROOT)
        self.assertEqual(sync.returncode, 0, sync.stderr or sync.stdout)

        ls = _run(["git", "-C", str(REPO_ROOT), "ls-files"])
        self.assertEqual(ls.returncode, 0, ls.stderr)
        tracked_pyz = [line for line in ls.stdout.splitlines() if line.strip().lower().endswith(".pyz")]
        self.assertEqual(tracked_pyz, [], f"Git must never track .pyz binaries: {tracked_pyz}")

    def test_isolated_out_of_tree_skill_execution_without_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            isolated_skill = Path(tmp) / "standalone_skill"
            shutil.copytree(REPO_ROOT / "skills" / "baton-relay", isolated_skill)
            clean_env = dict(os.environ)
            clean_env.pop("PYTHONPATH", None)
            clean_env["PYTHONDONTWRITEBYTECODE"] = "1"

            entry = isolated_skill / "scripts" / "baton.py"
            ver = _run([PY_EXE, "-B", str(entry), "--json", "version"], cwd=Path(tmp), env=clean_env)
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertTrue(json.loads(ver.stdout)["ok"])

            demo = _run([PY_EXE, "-B", str(entry), "--json", "demo"], cwd=Path(tmp), env=clean_env)
            self.assertEqual(demo.returncode, 0, demo.stderr)
            payload = json.loads(demo.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["tamper_check"]["detected_code"], "ARTIFACT_DRIFT")

            # Confirm zero __pycache__ written inside isolated skill tree
            caches = list(isolated_skill.rglob("__pycache__"))
            self.assertEqual(caches, [])

    def test_deterministic_pyz_across_two_independent_checkouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hashes: list[str] = []
            outputs: list[Path] = []
            for idx in (1, 2):
                checkout = root / f"clean_{idx}"
                (checkout / "src").mkdir(parents=True)
                (checkout / "scripts").mkdir(parents=True)
                shutil.copytree(REPO_ROOT / "src" / "baton_core", checkout / "src" / "baton_core")
                shutil.copy2(REPO_ROOT / "scripts" / "build_pyz.py", checkout / "scripts" / "build_pyz.py")
                shutil.copy2(REPO_ROOT / "LICENSE", checkout / "LICENSE")
                shutil.copy2(REPO_ROOT / "NOTICE", checkout / "NOTICE")
                out_pyz = checkout / "dist" / "baton.pyz"
                res = _run([PY_EXE, "-B", str(checkout / "scripts" / "build_pyz.py"), "--out", str(out_pyz)], cwd=checkout)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                hashes.append(hashlib.sha256(out_pyz.read_bytes()).hexdigest())
                outputs.append(out_pyz)

            self.assertEqual(hashes[0], hashes[1], "Two independent clean builds produced different baton.pyz bytes")

            # Verify --verify flag confirms byte identity
            ver = _run([PY_EXE, "-B", str(REPO_ROOT / "scripts" / "build_pyz.py"), "--verify", str(outputs[0])], cwd=REPO_ROOT)
            self.assertEqual(ver.returncode, 0, ver.stderr or ver.stdout)

    def test_zero_target_repository_pollution(self) -> None:
        pyz_path = REPO_ROOT / "dist" / "baton.pyz"
        if not pyz_path.exists():
            res = _run([PY_EXE, "-B", str(REPO_ROOT / "scripts" / "build_pyz.py"), "--out", str(pyz_path)], cwd=REPO_ROOT)
            self.assertEqual(res.returncode, 0, res.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_repo = root / "target_repo"
            state_dir = root / "external_state"
            target_repo.mkdir()
            state_dir.mkdir()

            git_env = dict(os.environ)
            git_env.update(
                {
                    "GIT_AUTHOR_NAME": "Zero Pollute",
                    "GIT_AUTHOR_EMAIL": "zp@baton-relay.local",
                    "GIT_COMMITTER_NAME": "Zero Pollute",
                    "GIT_COMMITTER_EMAIL": "zp@baton-relay.local",
                    "GIT_TERMINAL_PROMPT": "0",
                }
            )
            self.assertEqual(_run(["git", "-C", str(target_repo), "init", "-b", "main"], env=git_env).returncode, 0)
            (target_repo / "module.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
            self.assertEqual(_run(["git", "-C", str(target_repo), "add", "module.py"], env=git_env).returncode, 0)
            self.assertEqual(_run(["git", "-C", str(target_repo), "commit", "-m", "init"], env=git_env).returncode, 0)

            before_tree = _snapshot_tree_state(target_repo)
            before_status = _run(["git", "-C", str(target_repo), "status", "--porcelain", "--ignored"]).stdout

            pack_in = json.dumps(
                {
                    "goal": "Validate zero pollution contract on target repo",
                    "checkpoint": "Target repo initialized cleanly",
                    "artifacts": ["module.py"],
                    "next_actions": ["Inspect and claim snapshot without touching target repo"],
                    "focus": "module.py#L1-L2",
                }
            )
            p = _run(
                [PY_EXE, "-B", str(pyz_path), "--state-dir", str(state_dir), "--worktree", str(target_repo), "--json", "pack", "--input-json", pack_in]
            )
            self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
            hid = json.loads(p.stdout)["handoff_id"]

            r1 = _run(
                [PY_EXE, "-B", str(pyz_path), "--state-dir", str(state_dir), "--worktree", str(target_repo), "--json", "resume", "--inspect", "--id", hid]
            )
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)

            r2 = _run(
                [PY_EXE, "-B", str(pyz_path), "--state-dir", str(state_dir), "--worktree", str(target_repo), "--json", "resume", "--id", hid]
            )
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)

            d = _run([PY_EXE, "-B", str(pyz_path), "--json", "demo"], cwd=target_repo)
            self.assertEqual(d.returncode, 0, d.stderr or d.stdout)

            after_tree = _snapshot_tree_state(target_repo)
            after_status = _run(["git", "-C", str(target_repo), "status", "--porcelain", "--ignored"]).stdout
            self.assertEqual(before_tree, after_tree, "Target repository tree or .git/index was mutated")
            self.assertEqual(before_status, after_status, "Target repository git status changed")


if __name__ == "__main__":
    unittest.main()
