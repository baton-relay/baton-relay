# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for zero-dependency guarantee and core snapshot/drift defects (#2-#4)."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from baton_core.cli import main as cli_main
from baton_core.constants import (
    EXIT_ALREADY_CLAIMED,
    EXIT_AMBIGUOUS,
    EXIT_DRIFT,
    EXIT_OK,
    EXIT_VALIDATION,
    MAX_SNAPSHOT_BYTES,
)
from baton_core.errors import AlreadyClaimedError, AmbiguousHandoffError, DriftError, ValidationError
from baton_core.plan import init_plan, load_plan
from baton_core.snapshot import build_canonical_snapshot, pack_handoff, resume_handoff
from baton_core.storage import BatonStore


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Contract Test",
            "GIT_AUTHOR_EMAIL": "test@baton-relay.local",
            "GIT_COMMITTER_NAME": "Contract Test",
            "GIT_COMMITTER_EMAIL": "test@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )

    def _run(*args: str) -> None:
        res = subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, text=True, env=env, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr}")

    _run("init", "-b", "main")
    _run("config", "user.name", "Contract Test")
    _run("config", "user.email", "test@baton-relay.local")
    _run("config", "core.autocrlf", "input")
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _run("add", "app.py")
    _run("commit", "-m", "chore: seed repo")


def _sample_payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "goal": "Refactor cache key prefix safely across worktrees",
        "checkpoint": "Seeded app.py baseline and verified initial commit",
        "decisions": ["Preserve full SHA-256 digests in all snapshots"],
        "artifacts": ["app.py"],
        "open_issues": ["Add fallback decoder coverage"],
        "next_actions": ["Implement versioned key encoder and run contract tests"],
    }
    base.update(overrides)
    return base


class CoreContractTests(unittest.TestCase):
    def test_zero_third_party_dependencies(self) -> None:
        stdlib = set(sys.stdlib_module_names) | {"baton_core"}
        for py_file in sorted((SRC_DIR / "baton_core").glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib, f"Non-stdlib import {top!r} in {py_file.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module:
                        top = node.module.split(".")[0]
                        self.assertIn(top, stdlib, f"Non-stdlib import {top!r} in {py_file.name}")

    def test_defect_2_same_second_packs_unique_and_ambiguous_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt1 = root / "wt1"
            wt2 = root / "wt2"
            wt1.mkdir()
            wt2.mkdir()
            _init_git_repo(wt1)
            _init_git_repo(wt2)
            store = BatonStore(state_dir=root / "state")

            ids = []
            for idx in range(5):
                res = pack_handoff(store, wt1, _sample_payload(checkpoint=f"Checkpoint iteration {idx} verified"))
                ids.append(res["handoff_id"])
            self.assertEqual(len(set(ids)), 5, "Same-second packs collided")
            for hid in ids:
                rec = store.resolve_handoff_record(workspace_key=store.ensure_worktree(wt1), handoff_id=hid)
                snap_md, _ = store.load_verified_payload(rec)
                self.assertIn(hid, snap_md)

            # Ambiguous resume without explicit --id must raise exit code 3
            with self.assertRaises(AmbiguousHandoffError) as ctx:
                resume_handoff(store, wt1)
            self.assertEqual(ctx.exception.exit_code, EXIT_AMBIGUOUS)

            # Cross-worktree isolation: wt2 cannot resolve wt1's handoff ID
            with self.assertRaises(ValidationError) as ctx2:
                resume_handoff(store, wt2, handoff_id=ids[0])
            self.assertEqual(ctx2.exception.code, "HANDOFF_NOT_FOUND")

            # Explicit ID succeeds and claims atomically once
            claimed = resume_handoff(store, wt1, handoff_id=ids[2], claimer_id="sess_a")
            self.assertEqual(claimed["handoff_id"], ids[2])
            self.assertEqual(claimed["status"], "in_progress")
            with self.assertRaises(AlreadyClaimedError) as dup:
                resume_handoff(store, wt1, handoff_id=ids[2], claimer_id="sess_b")
            self.assertEqual(dup.exception.exit_code, EXIT_ALREADY_CLAIMED)

    def test_defect_3_anti_empty_shell_and_terminal_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            # Empty JSON object must fail with validation error
            rc = cli_main(["--state-dir", str(root / "state"), "--worktree", str(wt), "--json", "pack", "--input-json", "{}"])
            self.assertEqual(rc, EXIT_VALIDATION)

            # Placeholder next_actions must fail
            with self.assertRaises(ValidationError) as ctx:
                pack_handoff(store, wt, _sample_payload(next_actions=["todo", "continue"]))
            self.assertEqual(ctx.exception.code, "EMPTY_HANDOFF")

            # Plan lifecycle: pack marks next baton 'ready', NEVER 'in_progress' before claim
            ws_key = store.ensure_worktree(wt)
            init_plan(
                store,
                ws_key,
                goal="Two-stage migration",
                batons=[
                    {"id": "B1", "title": "Stage 1", "exit_gate": "Tests green"},
                    {"id": "B2", "title": "Stage 2", "exit_gate": "Release green"},
                ],
            )
            p1 = pack_handoff(store, wt, _sample_payload(), auto_relay=True, baton_done="B1")
            self.assertTrue(p1["auto_relay_allowed"])
            plan_after_pack = load_plan(store, ws_key)
            self.assertEqual(plan_after_pack["batons"][0]["status"], "done")
            self.assertEqual(plan_after_pack["batons"][1]["status"], "ready")

            # Claiming transitions next baton to 'in_progress'
            resume_handoff(store, wt, handoff_id=p1["handoff_id"], claimer_id="sess_b2")
            plan_after_claim = load_plan(store, ws_key)
            self.assertEqual(plan_after_claim["batons"][1]["status"], "in_progress")

            # Final baton done MUST override explicit --auto-relay
            p2 = pack_handoff(store, wt, _sample_payload(), auto_relay=True, baton_done="B2")
            self.assertFalse(p2["auto_relay_allowed"])
            self.assertIn("terminal_override", p2["auto_relay_reason"])

            # Explicit awaiting_review / cancelled MUST override --auto-relay
            for state in ("complete", "awaiting_review", "cancelled"):
                p3 = pack_handoff(store, wt, _sample_payload(), auto_relay=True, terminal_state=state)
                self.assertFalse(p3["auto_relay_allowed"])

    def test_defect_4_full_sha256_under_trimming_and_git_drift_classification(self) -> None:
        # Under severe budget pressure, full 64-hex SHA-256 and next_actions[0] must survive intact
        full_sha = "a" * 64
        rendered, stats = build_canonical_snapshot(
            handoff_id="ho_20261126_000000_0123456789abcdef",
            chain_id="chain_trim",
            relay_seq=2,
            goal="Goal " + ("g" * 400),
            checkpoint="Checkpoint " + ("c" * 400),
            decisions=[f"Decision {i}: " + ("d" * 240) for i in range(10)],
            artifacts=[{"rel_path": f"src/file_{i}.py", "bytes": 128, "sha256": full_sha} for i in range(4)],
            open_issues=[f"Issue {i}: " + ("x" * 240) for i in range(10)],
            next_actions=["Run contract test suite first and verify exit code 0", "Secondary action"],
            provenance_lines=["git_head: " + ("b" * 40)],
        )
        self.assertLessEqual(stats["snapshot_bytes"], MAX_SNAPSHOT_BYTES)
        self.assertIn(f"sha256:{full_sha}", rendered)
        self.assertIn("1. Run contract test suite first and verify exit code 0", rendered)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            packed = pack_handoff(store, wt, _sample_payload())
            hid = packed["handoff_id"]

            # Inspect mode verifies without claiming
            insp = resume_handoff(store, wt, handoff_id=hid, inspect_only=True)
            self.assertEqual(insp["mode"], "inspect")
            self.assertEqual(insp["status"], "ready")

            # 1) Fixed-HEAD tracked artifact tamper -> ARTIFACT_DRIFT (exit 4, unclaimed)
            orig = (wt / "app.py").read_bytes()
            (wt / "app.py").write_bytes(b"VALUE = 999\n")
            with self.assertRaises(DriftError) as d1:
                resume_handoff(store, wt, handoff_id=hid)
            self.assertEqual(d1.exception.code, "ARTIFACT_DRIFT")
            self.assertEqual(d1.exception.exit_code, EXIT_DRIFT)
            (wt / "app.py").write_bytes(orig)

            # 2) Same-HEAD untracked file change -> GIT_WORKTREE_DRIFT (blocked by default)
            (wt / "extra.tmp").write_text("noise\n", encoding="utf-8")
            with self.assertRaises(DriftError) as d2:
                resume_handoff(store, wt, handoff_id=hid)
            self.assertEqual(d2.exception.code, "GIT_WORKTREE_DRIFT")
            (wt / "extra.tmp").unlink()

            # 3) HEAD movement -> GIT_HEAD_DRIFT (blocked even if allow_git_worktree_drift=True)
            (wt / "other.py").write_text("X = 2\n", encoding="utf-8")
            env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@t")
            subprocess.run(["git", "-C", str(wt), "add", "other.py"], check=True, env=env, capture_output=True)
            subprocess.run(["git", "-C", str(wt), "commit", "-m", "feat: move head"], check=True, env=env, capture_output=True)
            with self.assertRaises(DriftError) as d3:
                resume_handoff(store, wt, handoff_id=hid, allow_git_worktree_drift=True)
            self.assertEqual(d3.exception.code, "GIT_HEAD_DRIFT")

            # Verify handoff remained unclaimed throughout all drift rejections
            rec = store.resolve_handoff_record(workspace_key=store.ensure_worktree(wt), handoff_id=hid)
            self.assertEqual(rec["status"], "ready")


if __name__ == "__main__":
    unittest.main()
