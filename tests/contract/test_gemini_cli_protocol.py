# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Offline protocol contract tests aligned with live Gemini CLI 0.71.1."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
for _p in (str(REPO_ROOT), str(SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.universal.t1_hooks import (  # noqa: E402
    _read_gemini_observations,
    handle_gemini_hook,
)
from adapters.universal.t2_loop import (  # noqa: E402
    RunnerOutcome,
    _UsageStreamMonitor,
    _build_continuation_prompt,
    _enrich_gemini_outcome,
    _extract_gemini_billing_compat,
    _find_gemini_usage_log_path,
    build_baton_bootstrap_prompt,
    prepare_runner_invocation,
)
from baton_core.storage import BatonStore  # noqa: E402


class GeminiCliProtocolContractTests(unittest.TestCase):
    def test_after_model_synthetic_request_id_folding_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = BatonStore(state_dir=Path(td) / "state")
            sid = "gem-live-sess-01"
            req_turn1 = {"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": "read file"}]}
            req_turn2 = {
                "model": "gemini-3.8-flash",
                "messages": [{"role": "user", "content": "read file"}, {"role": "tool", "content": "ok"}],
            }

            c1 = {
                "session_id": sid,
                "hook_event_name": "AfterModel",
                "llm_request": req_turn1,
                "llm_response": {
                    "text": "",
                    "candidates": [{"index": 0, "content": {"parts": []}}],
                    "usageMetadata": {"promptTokenCount": 10474, "totalTokenCount": 10649},
                },
            }
            c2 = {
                "session_id": sid,
                "hook_event_name": "AfterModel",
                "llm_request": req_turn1,
                "llm_response": {
                    "text": "",
                    "candidates": [{"index": 0, "content": {"parts": []}}],
                    "usageMetadata": {
                        "promptTokenCount": 10474,
                        "candidatesTokenCount": 22,
                        "totalTokenCount": 10789,
                    },
                },
            }
            c3_dup = json.loads(json.dumps(c2))
            c4_turn2 = {
                "session_id": sid,
                "hook_event_name": "AfterModel",
                "llm_request": req_turn2,
                "llm_response": {
                    "text": "done",
                    "candidates": [{"index": 0, "finishReason": "STOP"}],
                    "usageMetadata": {
                        "promptTokenCount": 10816,
                        "cachedContentTokenCount": 8432,
                        "candidatesTokenCount": 13,
                        "totalTokenCount": 10890,
                    },
                },
            }

            r1 = handle_gemini_hook("AfterModel", c1, store=store)
            r2 = handle_gemini_hook("AfterModel", c2, store=store)
            r3 = handle_gemini_hook("AfterModel", c3_dup, store=store)
            r4 = handle_gemini_hook("AfterModel", c4_turn2, store=store)

            self.assertTrue(r1["persisted"])
            self.assertTrue(r1["stream_open"])
            self.assertTrue(r2["persisted"])
            self.assertFalse(r3["persisted"])
            self.assertTrue(r3.get("deduped"))
            self.assertTrue(r4["persisted"])
            self.assertFalse(r4["stream_open"])
            self.assertEqual(r4["usage"]["value"], 10816)
            self.assertEqual(r4["usage"]["cache_semantics"], "included_in_input")

            log_path = _find_gemini_usage_log_path(store.state_dir, session_id=sid, min_mtime=0.0)
            self.assertIsNotNone(log_path)
            assert log_path is not None
            self.assertIn(hashlib.sha256(sid.encode("utf-8")).hexdigest()[:24], log_path.name)

            obs = _read_gemini_observations(log_path)
            self.assertEqual(len(obs), 2)
            self.assertTrue((obs[0].request_id or "").startswith("gemini_req:"))
            self.assertNotEqual(obs[0].request_id, obs[1].request_id)
            self.assertEqual(obs[0].model, "gemini-3.8-flash")
            self.assertEqual(obs[0].output_tokens, 22)
            self.assertEqual(obs[1].input_tokens, 10816)
            self.assertEqual(obs[1].cached_tokens, 8432)

    def test_after_model_repeated_synthetic_request_across_closed_turns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = BatonStore(state_dir=Path(td) / "state")
            sid = "gem-repeat-req-01"
            static_req = {"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": "same"}]}
            chunks = [
                {
                    "session_id": sid,
                    "llm_request": static_req,
                    "llm_response": {
                        "candidates": [{"index": 0}],
                        "usageMetadata": {"promptTokenCount": 10592, "candidatesTokenCount": 10},
                    },
                },
                {
                    "session_id": sid,
                    "llm_request": static_req,
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 10592, "candidatesTokenCount": 22},
                    },
                },
                {
                    "session_id": sid,
                    "llm_request": static_req,
                    "llm_response": {
                        "candidates": [{"index": 0}],
                        "usageMetadata": {"promptTokenCount": 25094},
                    },
                },
                {
                    "session_id": sid,
                    "llm_request": static_req,
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {
                            "promptTokenCount": 25396,
                            "cachedContentTokenCount": 10643,
                            "candidatesTokenCount": 24,
                        },
                    },
                },
            ]
            for ch in chunks:
                handle_gemini_hook("AfterModel", ch, store=store)
            log_path = _find_gemini_usage_log_path(store.state_dir, session_id=sid, min_mtime=0.0)
            assert log_path is not None
            obs = _read_gemini_observations(log_path)
            self.assertEqual(len(obs), 2)
            self.assertEqual([o.input_tokens for o in obs], [10592, 25396])
            self.assertNotEqual(obs[0].request_id, obs[1].request_id)
            mon = _UsageStreamMonitor("gemini", log_path, None, state_dir=store.state_dir, hop_wall_started_at=0.0)
            self.assertTrue(mon.poll_log())
            self.assertEqual(len(mon._observations), 2)
            self.assertEqual(mon.peak_context_tokens, 25396)

    def test_after_model_anonymous_stream_open_folding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = BatonStore(state_dir=Path(td) / "state")
            sid = "gem-anon-stream"
            chunks = [
                {
                    "session_id": sid,
                    "llm_response": {
                        "candidates": [{"index": 0}],
                        "usageMetadata": {"promptTokenCount": 5000, "candidatesTokenCount": 4},
                    },
                },
                {
                    "session_id": sid,
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 5000, "candidatesTokenCount": 19},
                    },
                },
                {
                    "session_id": sid,
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 6200, "candidatesTokenCount": 9},
                    },
                },
            ]
            for ch in chunks:
                handle_gemini_hook("AfterModel", ch, store=store)
            log_path = _find_gemini_usage_log_path(store.state_dir, session_id=sid, min_mtime=0.0)
            assert log_path is not None
            obs = _read_gemini_observations(log_path)
            self.assertEqual(len(obs), 2)
            self.assertEqual(obs[0].input_tokens, 5000)
            self.assertEqual(obs[0].output_tokens, 19)
            self.assertEqual(obs[1].input_tokens, 6200)

    def test_worktree_fallback_and_absolute_path_read_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wt = Path(td) / "proj"
            wt.mkdir()
            big = wt / "big_dump.log"
            big.write_bytes(b"x" * 70_000)
            state_dir = Path(td) / "state"
            store = BatonStore(state_dir=state_dir)

            r_cwd = handle_gemini_hook(
                "BeforeTool",
                {"cwd": str(wt), "tool_name": "read_file", "tool_input": {"file_path": "big_dump.log"}},
                store=store,
                worktree=None,
            )
            self.assertFalse(r_cwd["model_visible_injection"])
            self.assertIn("Large read advisory", r_cwd["hookSpecificOutput"].get("additionalContext", ""))

            with mock.patch.dict(os.environ, {"GEMINI_PROJECT_DIR": str(wt)}, clear=False):
                r_env = handle_gemini_hook(
                    "AfterTool",
                    {"tool_name": "read_file", "tool_input": {"absolute_path": str(big)}},
                    store=store,
                    worktree=None,
                )
            self.assertTrue(r_env["model_visible_injection"])
            self.assertIn("Large read advisory", r_env["hookSpecificOutput"].get("additionalContext", ""))

            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(REPO_ROOT / "adapters" / "universal" / "t1_hooks.py"),
                    "--host",
                    "gemini",
                    "--event",
                    "BeforeTool",
                    "--state-dir",
                    str(state_dir),
                ],
                input=json.dumps({"tool_name": "read_file", "tool_input": {"file_path": "big_dump.log"}}),
                text=True,
                capture_output=True,
                env={**os.environ, "GEMINI_CWD": str(wt)},
                check=True,
            )
            cli_out = json.loads(proc.stdout)
            self.assertIn("Large read advisory", cli_out["hookSpecificOutput"].get("additionalContext", ""))

    def test_gemini_injection_visibility_and_after_agent_loop_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = BatonStore(state_dir=Path(td) / "state")
            sid = "gem-vis-01"
            handle_gemini_hook(
                "AfterModel",
                {
                    "session_id": sid,
                    "llm_request": {"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": "hi"}]},
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 125_000, "cachedContentTokenCount": 40_000},
                    },
                },
                store=store,
            )
            r_ba = handle_gemini_hook("BeforeAgent", {"session_id": sid, "prompt": "next"}, store=store)
            self.assertTrue(r_ba["model_visible_injection"])
            self.assertIn("Context gate advisory", r_ba["hookSpecificOutput"].get("additionalContext", ""))

            r_aa = handle_gemini_hook("AfterAgent", {"session_id": sid, "stop_hook_active": False}, store=store)
            self.assertEqual(r_aa["lifecycle_boundary"], "final_model_response")
            self.assertFalse(r_aa["is_process_exit"])
            self.assertFalse(r_aa["auto_relay_triggered"])
            self.assertFalse(r_aa["model_visible_injection"])

            r_loop = handle_gemini_hook("AfterAgent", {"session_id": sid, "stop_hook_active": True}, store=store)
            self.assertEqual(r_loop["action"], "noop")
            self.assertEqual(r_loop["reason"], "stop_hook_active")

    def test_settings_snippet_and_t2_gemini_streaming_telemetry(self) -> None:
        snippet_path = REPO_ROOT / "adapters" / "universal" / "gemini_settings_snippet.json"
        data = json.loads(snippet_path.read_text(encoding="utf-8"))
        hooks = data["hooks"]
        self.assertEqual(set(hooks.keys()), {"BeforeTool", "AfterModel", "AfterTool", "BeforeAgent", "AfterAgent"})
        self.assertIn("read_file", hooks["BeforeTool"][0]["matcher"])
        for entries in hooks.values():
            for group in entries:
                for h in group["hooks"]:
                    cmd = h["command"]
                    self.assertFalse(cmd.startswith('"'), f"PowerShell-unsafe quoted executable: {cmd}")
                    self.assertNotIn("'", cmd)

        with tempfile.TemporaryDirectory() as td:
            wt = Path(td) / "wt"
            wt.mkdir()
            state_dir = Path(td) / "state"
            cmd_short, stdin_short = prepare_runner_invocation("gemini", wt, "hello")
            self.assertEqual(cmd_short, ["gemini", "-p", "hello", "--output-format", "stream-json"])
            self.assertIsNone(stdin_short)

            cmd_multi, stdin_multi = prepare_runner_invocation("gemini", wt, "line1\nline2")
            self.assertEqual(cmd_multi, ["gemini", "--output-format", "stream-json"])
            self.assertEqual(stdin_multi, "line1\nline2")

            sid = "gem-t2-sess-99"
            store = BatonStore(state_dir=state_dir)
            handle_gemini_hook(
                "AfterModel",
                {
                    "session_id": sid,
                    "llm_request": {"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": "a"}]},
                    "llm_response": {
                        "candidates": [{"index": 0, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 11200, "cachedContentTokenCount": 4200},
                    },
                },
                store=store,
            )

            init_line = json.dumps({"type": "init", "session_id": sid, "model": "gemini-3.8-flash"})
            res_obj = {
                "type": "result",
                "status": "success",
                "stats": {
                    "total_tokens": 21679,
                    "input_tokens": 21290,
                    "output_tokens": 35,
                    "cached": 8432,
                    "input": 12858,
                },
            }
            bill = _extract_gemini_billing_compat(res_obj)
            self.assertEqual(
                bill,
                {"billing_input_tokens": 21290, "billing_cached_input_tokens": 8432, "billing_output_tokens": 35},
            )

            mon = _UsageStreamMonitor("gemini", None, None, state_dir=state_dir, hop_wall_started_at=0.0)
            mon.feed_line(init_line)
            self.assertEqual(mon.gemini_session_id, sid)
            self.assertTrue(mon.poll_log())
            mon.feed_line(json.dumps(res_obj))
            self.assertEqual(mon.peak_context_tokens, 11200)
            self.assertEqual(mon.cache_read_tokens, 4200)
            self.assertEqual(mon.uncached_input_tokens, 7000)
            self.assertEqual(mon.billing_input_tokens, 21290)

            enriched = _enrich_gemini_outcome(
                RunnerOutcome(returncode=0, stdout=init_line + "\n" + json.dumps(res_obj) + "\n"),
                runner="gemini",
                state_dir=state_dir,
                usage_log_path=None,
                hop_wall_started_at=0.0,
            )
            self.assertEqual(enriched.peak_context_tokens, 11200)
            self.assertEqual(enriched.billing_input_tokens, 21290)
            self.assertEqual(enriched.billing_cached_input_tokens, 8432)
            self.assertEqual(enriched.observations_count, 1)

    def test_t2_prompts_enforce_workspace_relative_snapshots_and_terminal_complete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wt = Path(td) / "wt"
            wt.mkdir()
            state_dir = Path(td) / "state"
            boot = build_baton_bootstrap_prompt(
                "Execute hop 1.",
                worktree=wt,
                state_dir=state_dir,
                run_id="run_gem01",
            )
            cont = _build_continuation_prompt(
                "ho_20261201_0001",
                worktree=wt,
                state_dir=state_dir,
                run_id="run_gem01",
            )
            for prompt_text in (boot, cont):
                self.assertIn("strictly workspace-relative", prompt_text)
                self.assertIn("never embed external host paths", prompt_text)
                self.assertIn("--terminal-state complete --emit-t2-signal --t2-run-id run_gem01", prompt_text)
                self.assertIn("--auto-relay --emit-t2-signal --t2-run-id run_gem01", prompt_text)


if __name__ == "__main__":
    unittest.main()
