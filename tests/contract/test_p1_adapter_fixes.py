# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for P1 cross-host fixes (B1 Codex/dsh T1, B2 T2+live harness, B3 heartbeat, B5 isolation)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.universal.t1_hooks import (  # noqa: E402
    handle_codex_hook,
    handle_dsh_hook,
    normalize_usage_event,
)
from adapters.universal.t2_loop import (  # noqa: E402
    _build_continuation_prompt,
    build_baton_bootstrap_prompt,
    build_runner_command,
    prepare_runner_invocation,
    run_t2_loop,
)
from baton_core.errors import LeaseConflictError, ValidationError  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402
from bench.harness import LIVE_ARMS, run_live_benchmark  # noqa: E402

PY_EXE = sys.executable


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="Adapter Test",
        GIT_AUTHOR_EMAIL="adapter@baton-relay.local",
        GIT_COMMITTER_NAME="Adapter Test",
        GIT_COMMITTER_EMAIL="adapter@baton-relay.local",
        GIT_TERMINAL_PROMPT="0",
    )
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "app.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)


class P1AdapterFixesTests(unittest.TestCase):
    def test_b1_codex_inclusive_and_dsh_exclusive_t1_hooks(self) -> None:
        cx_roll = normalize_usage_event(
            "codex",
            {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 26548, "cached_input_tokens": 15488, "output_tokens": 412},
                        "total_token_usage": {"input_tokens": 900000, "cached_input_tokens": 700000},
                    },
                },
            },
        )
        self.assertEqual(cx_roll["value"], 26548)
        self.assertIn(cx_roll["cache_semantics"], ("included_in_input", "inclusive"))
        self.assertEqual(cx_roll["confidence"], "context_exact")

        cx_app = normalize_usage_event(
            "codex",
            {
                "method": "thread/tokenUsage/updated",
                "params": {"tokenUsage": {"last": {"inputTokens": 48000, "cachedInputTokens": 30000, "outputTokens": 200}}},
            },
        )
        self.assertEqual(cx_app["value"], 48000)

        cx_cum_only = normalize_usage_event(
            "codex",
            {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 900000}}}},
        )
        self.assertIsNone(cx_cum_only["value"])
        self.assertEqual(cx_cum_only["confidence"], "unknown")

        dsh_msg = normalize_usage_event(
            "dsh",
            {
                "type": "assistant/message",
                "data": {"usage": {"inputTokens": 4167, "cacheReadTokens": 9344, "cacheWriteTokens": 100, "outputTokens": 306, "reasoningTokens": 80}},
            },
        )
        self.assertEqual(dsh_msg["value"], 13611)
        self.assertIn(dsh_msg["cache_semantics"], ("excluded_from_input", "exclusive"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sess_dir = root / ".dsh" / "sessions"
            sess_dir.mkdir(parents=True)
            log_p = sess_dir / "s1.jsonl"
            rows = [
                {"type": "assistant/message", "id": f"m{i}", "stepIdx": i, "data": {"usage": {"inputTokens": 10000, "cacheReadTokens": 50000 + i * 9000, "cacheWriteTokens": 0, "outputTokens": 200}}}
                for i in range(1, 5)
            ]
            log_p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            dsh_res = handle_dsh_hook("PostToolUse", {"session_log_path": str(log_p), "tool_name": "read", "tool_input": {"limit": 10}})
            self.assertTrue(dsh_res["continue"])
            self.assertEqual(dsh_res["usage"]["value"], 96000)
            self.assertEqual(dsh_res["advisory"]["gate"]["action"], "soft_warn")

            t1 = REPO_ROOT / "adapters" / "universal" / "t1_hooks.py"
            for host_name, payload in (
                ("codex", {"type": "turn.completed", "usage": {"input_tokens": 20000, "cached_input_tokens": 12000, "output_tokens": 100}}),
                ("dsh", {"type": "assistant/message", "data": {"usage": {"inputTokens": 2000, "cacheReadTokens": 8000, "cacheWriteTokens": 0}}}),
            ):
                p = subprocess.run(
                    [PY_EXE, "-B", "-X", "utf8", str(t1), "--host", host_name, "--event", "PostToolUse"],
                    input=json.dumps(payload),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                out = json.loads(p.stdout)
                self.assertTrue(out["continue"])

    def test_b2_dsh_template_stdin_and_streaming_popen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            st = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=st)

            self.assertEqual(build_runner_command("dsh", wt, "hello")[:2], ["dsh", "--profile"])
            cmd, stdin_text = prepare_runner_invocation("codex", wt, "multi\nline prompt", use_stdin=True)
            self.assertEqual(cmd, ["codex", "exec", "--json", "-C", str(wt.resolve()), "-"])
            self.assertEqual(stdin_text, "multi\nline prompt")

            with self.assertRaises(ValidationError) as bad:
                build_runner_command("custom", wt, "hi", runner_cmd_template=["tool", "{evil}"])
            self.assertEqual(bad.exception.code, "UNSUPPORTED_TEMPLATE_PLACEHOLDER")

            child_py = root / "stream_child.py"
            child_py.write_text(
                "\n".join(
                    [
                        "import json, os, sys",
                        "from pathlib import Path",
                        "prompt = sys.stdin.read()",
                        "assert len(prompt) > 35000, len(prompt)",
                        "print(json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'last_token_usage': {'input_tokens': 102000, 'cached_input_tokens': 60000, 'output_tokens': 300}}}}), flush=True)",
                        "print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 358321, 'cached_input_tokens': 320000, 'output_tokens': 1450}}), flush=True)",
                        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])",
                        "from adapters.universal.t2_loop import write_handoff_ready_signal",
                        "from baton_core.snapshot import pack_handoff",
                        "from baton_core.storage import BatonStore",
                        "st = BatonStore(state_dir=Path(os.environ['BATON_STATE_DIR']))",
                        "wt = Path(sys.argv[3])",
                        "wk = st.ensure_worktree(wt)",
                        "p = pack_handoff(st, wt, {'goal': 'Stream stdin test goal', 'checkpoint': 'Parsed Codex usage stream', 'artifacts': ['app.py'], 'next_actions': ['Verify output in app.py']}, auto_relay=False)",
                        "write_handoff_ready_signal(st.state_dir, wk, run_id=os.environ['BATON_T2_RUN_ID'], handoff_id=p['handoff_id'])",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            big_prompt = "X" * 36000 + "\nCheck app.py"
            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="custom",
                runner_cmd_template=["{python}", "-B", str(child_py), str(REPO_ROOT), str(SRC_DIR), "{worktree}"],
                initial_prompt=big_prompt,
                allow_headless_exec=True,
                cooldown_seconds=0.0,
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["peak_context_tokens"], 102000)
            self.assertEqual(res["iterations"][0]["uncached_input_tokens"], 42000)
            self.assertEqual(res["iterations"][0]["cache_read_tokens"], 60000)
            self.assertEqual(res["iterations"][0]["billing_input_tokens"], 358321)
            self.assertEqual(res["iterations"][0]["billing_cached_input_tokens"], 320000)
            self.assertEqual(res["iterations"][0]["billing_output_tokens"], 1450)
            self.assertEqual(res["iterations"][0]["gate_action"], "soft_handoff")
            self.assertTrue(res["iterations"][0]["stdin_used"])

    def test_b3_heartbeat_renewal_and_lease_lost_abort(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            st = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=st)
            ws_key = store.ensure_worktree(wt)

            # 1) Long hop exceeding 0.35s TTL stays alive via 0.05s heartbeat
            def slow_ok(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> dict[str, Any]:
                time.sleep(0.55)
                with self.assertRaises(LeaseConflictError):
                    store.acquire_lease(workspace_key=ctx["workspace_key"], driver="t2")
                from baton_core.snapshot import pack_handoff
                from adapters.universal.t2_loop import write_handoff_ready_signal

                p = pack_handoff(store, target_wt, {"goal": "Heartbeat lease keepalive test", "checkpoint": "Completed slow baton step", "artifacts": ["app.py"], "next_actions": ["Verify lease state in app.py"]}, auto_relay=False)
                write_handoff_ready_signal(store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=p["handoff_id"])
                return {"returncode": 0}

            alive_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="dsh",
                initial_prompt="keepalive",
                allow_headless_exec=True,
                lease_ttl_seconds=0.35,
                heartbeat_interval_seconds=0.05,
                cooldown_seconds=0.0,
                runner_executor=slow_ok,
            )
            self.assertTrue(alive_res["ok"])

            # 2) Preempted lease aborts real subprocess immediately without deleting winner lease
            started_flag = root / "sleeper_started.flag"
            sleeper = root / "sleeper.py"
            sleeper.write_text(
                f"from pathlib import Path\nimport time\nPath({str(started_flag)!r}).write_text('started', encoding='utf-8')\ntime.sleep(10)\n",
                encoding="utf-8",
            )
            wt2 = root / "wt2"
            wt2.mkdir()
            _init_git_repo(wt2)
            store2 = BatonStore(state_dir=root / "state2")

            hijack_state: dict[str, Any] = {"rowcount": 0, "done_at": None, "error": None}

            def hijack_after_start() -> None:
                try:
                    deadline = time.monotonic() + 5.0
                    while not started_flag.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    if not started_flag.exists():
                        hijack_state["error"] = "sleeper_never_started"
                        return
                    c = store2._connect()
                    try:
                        c.execute("BEGIN IMMEDIATE")
                        cur = c.execute("UPDATE leases SET owner_token='hijacker', generation=999")
                        hijack_state["rowcount"] = int(cur.rowcount)
                        c.execute("COMMIT")
                        hijack_state["done_at"] = time.monotonic()
                    finally:
                        c.close()
                except Exception as exc:
                    hijack_state["error"] = repr(exc)

            import threading
            t_hijack = threading.Thread(target=hijack_after_start, daemon=True)
            t_hijack.start()
            t0 = time.monotonic()
            lost_res = run_t2_loop(
                store=store2,
                worktree=wt2,
                runner="custom",
                runner_cmd_template=["{python}", "-B", str(sleeper)],
                initial_prompt="hang",
                allow_headless_exec=True,
                lease_ttl_seconds=1.0,
                heartbeat_interval_seconds=0.04,
                cooldown_seconds=0.0,
            )
            finished_at = time.monotonic()
            elapsed = finished_at - t0
            t_hijack.join(timeout=2.0)
            self.assertIsNone(hijack_state["error"], hijack_state)
            self.assertEqual(hijack_state["rowcount"], 1, hijack_state)
            self.assertIsNotNone(hijack_state["done_at"])
            self.assertFalse(lost_res["ok"])
            self.assertEqual(lost_res["stop_reason"], "lease_lost")
            self.assertLess(finished_at - float(hijack_state["done_at"]), 3.0)
            self.assertLess(elapsed, 6.0)
            c_chk = store2._connect()
            row = c_chk.execute("SELECT owner_token, generation FROM leases").fetchone()
            c_chk.close()
            self.assertEqual(row["owner_token"], "hijacker")
            self.assertEqual(int(row["generation"]), 999)

    def test_b5_state_dir_guard_and_prompt_path_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            in_tree_store = BatonStore(state_dir=wt / ".baton")
            with self.assertRaises(ValidationError) as exc:
                run_t2_loop(
                    store=in_tree_store,
                    worktree=wt,
                    runner="dsh",
                    initial_prompt="bad",
                    allow_headless_exec=True,
                )
            self.assertEqual(exc.exception.code, "STATE_DIR_INSIDE_WORKTREE")

            ext_state = root / "ext_state"
            boot = build_baton_bootstrap_prompt("Do task", worktree=wt, state_dir=ext_state, run_id="run_abc")
            cont = _build_continuation_prompt("ho_1234", worktree=wt, state_dir=ext_state, run_id="run_abc")
            for text in (boot, cont):
                self.assertIn(str(Path(PY_EXE).resolve()), text)
                self.assertIn("baton.py", text)
                self.assertIn(f"--state-dir \"{ext_state.resolve()}\"", text)
                self.assertIn("--json resume", text)
                self.assertIn("--json pack", text)

    def test_b2_live_benchmark_harness_four_arms_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "live_out"
            summary = run_live_benchmark(
                host="fake",
                arms=list(LIVE_ARMS),
                tasks=["cache-refactor"],
                seeds=[20261126],
                out_dir=out_dir,
                compact_limit=64_000,
            )
            self.assertEqual(summary["total_trials"], 4)
            self.assertTrue(Path(summary["events_path"]).is_file())
            self.assertTrue(Path(summary["summary_path"]).is_file())
            by_arm = {ev["arm"]: ev for ev in summary["events"]}
            self.assertTrue(by_arm["baton_adaptive_v010"]["passed"], by_arm["baton_adaptive_v010"])
            self.assertFalse(by_arm["baton_adaptive_v010"]["host_auto_compacted"])
            self.assertTrue(by_arm["baton_fixed_120k"]["host_auto_compacted"])
            self.assertFalse(by_arm["single_session_native"]["passed"])
            for ev in summary["events"]:
                self.assertTrue(ev["repo_clean_after"])
                for key in ("delivered_bytes", "peak_context_tokens", "uncached_input_tokens", "cache_read_tokens", "cache_semantics", "baton_count", "handoff_latency_ms"):
                    self.assertIn(key, ev)


if __name__ == "__main__":
    unittest.main()
