# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for Phase 3e real-machine smoke defects A, B, and C."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.universal.t2_loop import RunnerOutcome, run_t2_loop, signal_file_path  # noqa: E402
from baton_core.context_gate import (  # noqa: E402
    evaluate_context_gate,
    extract_codex_rollout_observations,
)
from baton_core.snapshot import pack_handoff, resume_handoff  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402


def _init_git_repo(repo_dir: Path) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Smoke Test",
        "GIT_AUTHOR_EMAIL": "smoke@baton-relay.local",
        "GIT_COMMITTER_NAME": "Smoke Test",
        "GIT_COMMITTER_EMAIL": "smoke@baton-relay.local",
        "GIT_TERMINAL_PROMPT": "0",
    }
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "work.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "work.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "seed"], env=env, check=True, capture_output=True)


class Phase3eSmokeFixesTests(unittest.TestCase):
    def test_a_hop1_to_hop2_terminal_complete_and_chain_inheritance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=state_dir)
            ws_key = store.ensure_worktree(wt)
            sig_path = signal_file_path(state_dir, ws_key)
            seen_ids: list[str] = []

            def exec_hops(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                cli = [
                    sys.executable,
                    "-B",
                    "-m",
                    "baton_core.cli",
                    "--state-dir",
                    ctx["state_dir"],
                    "--worktree",
                    str(target_wt),
                    "--json",
                ]
                env = {
                    **os.environ,
                    "PYTHONPATH": str(SRC_DIR),
                    "BATON_T2_RUN_ID": ctx["run_id"],
                    "BATON_STATE_DIR": ctx["state_dir"],
                }
                if ctx["hop"] == 1:
                    p = subprocess.run(
                        [
                            *cli,
                            "pack",
                            "--input-json",
                            json.dumps(
                                {
                                    "goal": "Two-hop smoke flow",
                                    "checkpoint": "Hop 1 finished phase 1",
                                    "artifacts": ["work.py"],
                                    "next_actions": ["Run hop 2 and complete"],
                                }
                            ),
                            "--auto-relay",
                            "--emit-t2-signal",
                        ],
                        cwd=str(REPO_ROOT),
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(p.returncode, 0, p.stderr)
                    out = json.loads(p.stdout)
                    seen_ids.append(out["handoff_id"])
                    return RunnerOutcome(returncode=0, cost_usd=0.1)

                # Hop 2 must start with consumed Hop 1 signal already unlinked
                self.assertFalse(sig_path.exists())
                r = subprocess.run(
                    [*cli, "resume", "--id", ctx["handoff_id"]],
                    cwd=str(REPO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r.returncode, 0, r.stderr)
                p2 = subprocess.run(
                    [
                        *cli,
                        "pack",
                        "--input-json",
                        json.dumps(
                            {
                                "goal": "Two-hop smoke flow",
                                "checkpoint": "Hop 2 finished all work",
                                "artifacts": ["work.py"],
                                "next_actions": ["Done, stop cleanly"],
                            }
                        ),
                        "--terminal-state",
                        "complete",
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p2.returncode, 0, p2.stderr)
                out2 = json.loads(p2.stdout)
                seen_ids.append(out2["handoff_id"])
                self.assertEqual(out2["status"], "consumed")
                self.assertEqual(out2["relay_seq"], 2)
                return RunnerOutcome(returncode=0, cost_usd=0.1)

            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="codex",
                initial_prompt="Start smoke test",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=exec_hops,
            )
            self.assertTrue(res["ok"], res)
            self.assertFalse(res["refused_restart"])
            self.assertEqual(res["stop_reason"], "terminal_complete")
            self.assertEqual(len(res["iterations"]), 2)
            ho_1, ho_2 = seen_ids
            self.assertEqual(res["iterations"][1]["handoff_id"], ho_2)

            rec1 = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=ho_1)
            rec2 = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=ho_2)
            self.assertEqual(rec1["status"], "superseded")
            self.assertEqual(rec1["superseded_by"], ho_2)
            self.assertEqual(rec2["chain_id"], rec1["chain_id"])
            self.assertEqual(int(rec2["relay_seq"]), int(rec1["relay_seq"]) + 1)

    def test_a_terminal_state_with_emit_t2_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            def term_sig_exec(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Blocked terminal signal test",
                        "checkpoint": "Hit external blocker",
                        "artifacts": ["work.py"],
                        "next_actions": ["Await manual unblock"],
                    },
                    terminal_state="blocked",
                    emit_t2_signal=True,
                    t2_run_id=ctx["run_id"],
                )
                sig = json.loads(Path(packed["t2_signal_path"]).read_text(encoding="utf-8"))
                self.assertEqual(sig["terminal_state"], "blocked")
                return RunnerOutcome(returncode=0)

            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Run blocked check",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=term_sig_exec,
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["stop_reason"], "terminal_blocked")
            self.assertFalse(res["refused_restart"])

    def test_b_codex_rollout_vs_turn_completed_billing_and_c_stderr_tail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            codex_home = root / "codex_home"
            sess_dir = codex_home / "sessions" / "2026" / "11" / "26"
            wt.mkdir()
            sess_dir.mkdir(parents=True)
            _init_git_repo(wt)
            store = BatonStore(state_dir=state_dir)

            thread_id = "th_phase3e_smoke_01"
            rollout_path = sess_dir / f"rollout-2026-11-26T22-00-00-{thread_id}.jsonl"
            rows: list[dict[str, Any]] = [
                {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
                {"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {}}}},
            ]
            for idx in range(1, 13):
                inp = 10_000 + idx * 2_400 if idx < 12 else 38_798
                cached = 8_000 + idx * 2_400 if idx < 12 else 36_992
                ev = {
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {
                                "input_tokens": inp,
                                "cached_input_tokens": cached,
                                "cache_write_input_tokens": 0,
                                "output_tokens": 121,
                            },
                            "total_token_usage": {
                                "input_tokens": 30_000 * idx,
                                "cached_input_tokens": 25_000 * idx,
                                "output_tokens": 121 * idx,
                            },
                            "model_context_window": 475_000,
                        },
                    },
                }
                rows.append(ev)
                if idx in (3, 12):
                    # Duplicate heartbeat row must be deduplicated
                    rows.append(ev)
            rollout_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            parsed = extract_codex_rollout_observations(rollout_path)
            self.assertEqual(len(parsed), 12)
            self.assertEqual(parsed[-1].effective_context_tokens(), 38_798)
            self.assertEqual(parsed[-1].model_context_window, 475_000)
            self.assertEqual(evaluate_context_gate(parsed).action, "ok")

            child_py = root / "codex_stub.py"
            child_py.write_text(
                "\n".join(
                    [
                        "import json, os, sys",
                        "from pathlib import Path",
                        f"print(json.dumps({{'type': 'thread.started', 'thread_id': '{thread_id}'}}), flush=True)",
                        "print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 358321, 'cached_input_tokens': 320000, 'output_tokens': 1450}}), flush=True)",
                        "sys.stderr.write('E' * 600 + 'TAIL_MARKER_' + 'Z' * 1988)",
                        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])",
                        "from baton_core.snapshot import pack_handoff",
                        "from baton_core.storage import BatonStore",
                        "st = BatonStore(state_dir=Path(os.environ['BATON_STATE_DIR']))",
                        "pack_handoff(st, Path(sys.argv[3]), {'goal': 'Codex rollout smoke', 'checkpoint': 'Finished cleanly', 'artifacts': ['work.py'], 'next_actions': ['Verify metrics']}, terminal_state='complete')",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            old_codex_home = os.environ.get("CODEX_HOME")
            os.environ["CODEX_HOME"] = str(codex_home)
            try:
                res = run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="codex",
                    runner_cmd_template=["{python}", "-B", str(child_py), str(REPO_ROOT), str(SRC_DIR), "{worktree}"],
                    initial_prompt="Test rollout vs turn.completed",
                    allow_headless_exec=True,
                    cooldown_seconds=0.0,
                )
            finally:
                if old_codex_home is None:
                    os.environ.pop("CODEX_HOME", None)
                else:
                    os.environ["CODEX_HOME"] = old_codex_home

            self.assertTrue(res["ok"], res)
            self.assertEqual(res["stop_reason"], "terminal_complete")
            it = res["iterations"][0]
            self.assertEqual(it["observations_count"], 12)
            self.assertEqual(it["peak_context_tokens"], 38_798)
            self.assertEqual(it["last_context_tokens"], 38_798)
            self.assertEqual(it["uncached_input_tokens"], 1_806)
            self.assertEqual(it["cache_read_tokens"], 36_992)
            self.assertEqual(it["cache_write_tokens"], 0)
            self.assertEqual(it["cache_semantics"], "inclusive")
            self.assertEqual(it["gate_action"], "ok")
            self.assertEqual(it["billing_input_tokens"], 358_321)
            self.assertEqual(it["billing_cached_input_tokens"], 320_000)
            self.assertEqual(it["billing_output_tokens"], 1_450)
            self.assertEqual(len(it["stderr_tail"]), 2000)
            self.assertTrue(it["stderr_tail"].startswith("TAIL_MARKER_"))


if __name__ == "__main__":
    unittest.main()
