# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Phase 3d contract tests for unified gate policy resolver and cross-host fixes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.hooks import handle_pre_invocation  # noqa: E402
from adapters.universal.t1_hooks import (  # noqa: E402
    handle_claude_hook,
    handle_gemini_hook,
    normalize_usage_event,
)
from adapters.universal.t2_loop import run_t2_loop  # noqa: E402
from baton_core.cli import main as cli_main  # noqa: E402
from baton_core.constants import EXIT_OK, EXIT_VALIDATION, SIGNAL_SCHEMA_VERSION  # noqa: E402
from baton_core.context_gate import (  # noqa: E402
    UsageObservation,
    evaluate_context_gate,
    read_claude_transcript_observations,
)
from baton_core.errors import ValidationError  # noqa: E402
from baton_core.gate_policy import GATE_PROFILES, resolve_gate_policy  # noqa: E402
from baton_core.snapshot import pack_handoff  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Phase3d Test",
            "GIT_AUTHOR_EMAIL": "p3d@baton-relay.local",
            "GIT_COMMITTER_NAME": "Phase3d Test",
            "GIT_COMMITTER_EMAIL": "p3d@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "work.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "work.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)


class Phase3dGatePolicyTests(unittest.TestCase):
    def test_1_profiles_headroom_boundary_and_errors(self) -> None:
        expected = {
            "default": (75_000, 100_000, 120_000),
            "antigravity-1m": (75_000, 100_000, 120_000),
            "legacy-120k": (75_000, 100_000, 120_000),
            "claude-200k": (75_000, 100_000, 120_000),
            "claude-1m": (75_000, 100_000, 120_000),
            "codex-272k": (75_000, 100_000, 120_000),
            "codex-400k": (75_000, 100_000, 120_000),
            "codex-1m": (75_000, 100_000, 120_000),
            "gemini-1m": (75_000, 100_000, 120_000),
            "shared-128k": (51_000, 69_000, 83_000),
            "shared-64k": (21_000, 29_000, 35_000),
        }
        self.assertEqual(set(GATE_PROFILES.keys()), set(expected.keys()))
        for name, (lk, sf, hd) in expected.items():
            pol = resolve_gate_policy(profile=name, environ={})
            self.assertEqual((pol.lookahead_start, pol.soft_limit, pol.hard_limit), (lk, sf, hd), name)
            if pol.effective_ceiling_u is not None:
                self.assertLess(pol.hard_limit + pol.headroom, pol.effective_ceiling_u)

        # Strict headroom boundary U = 132_000 -> 119K vs U = 132_001 -> 120K
        p_132k = resolve_gate_policy(context_window=132_000, output_reserve=0, environ={})
        self.assertEqual(p_132k.hard_limit, 119_000)
        p_132001 = resolve_gate_policy(context_window=132_001, output_reserve=0, environ={})
        self.assertEqual(p_132001.hard_limit, 120_000)

        # Compact overrides and compact_disabled
        p_claude_c100 = resolve_gate_policy(profile="claude-200k", compact_limit=100_000, environ={})
        self.assertEqual((p_claude_c100.lookahead_start, p_claude_c100.soft_limit, p_claude_c100.hard_limit), (54_000, 72_000, 87_000))
        p_cdis = resolve_gate_policy(profile="shared-128k", compact_limit=40_000, compact_disabled=True, environ={})
        self.assertEqual(p_cdis.effective_ceiling_u, 96_000)
        self.assertFalse(p_cdis.provisional)

        # Derived lookahead when explicit soft_limit < derived_lookahead
        p_low_soft = resolve_gate_policy(soft_limit=50_000, environ={})
        self.assertEqual(p_low_soft.lookahead_start, 37_000)

        # Error guards
        with self.assertRaises(ValidationError) as unk_p:
            resolve_gate_policy(profile="no-such-profile", environ={})
        self.assertEqual(unk_p.exception.code, "UNKNOWN_GATE_PROFILE")

        for u_bad in (12_000, 14_999):
            with self.assertRaises(ValidationError) as ins:
                resolve_gate_policy(compact_limit=u_bad, environ={})
            self.assertEqual(ins.exception.code, "INSUFFICIENT_HEADROOM")

        with self.assertRaises(ValidationError) as inv:
            resolve_gate_policy(profile="shared-64k", soft_limit=40_000, environ={})
        self.assertEqual(inv.exception.code, "INVALID_GATE_THRESHOLDS")

        # Unsafe high hard_limit override clamps safely to physical ceiling
        p_clamp = resolve_gate_policy(profile="shared-64k", hard_limit=99_000, environ={})
        self.assertTrue(p_clamp.clamped)
        self.assertEqual(p_clamp.hard_limit, 35_000)

    def test_2_precedence_cli_env_config_session_profile_and_cli_gate_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir()
            (state_dir / "gate_policy.json").write_text(
                json.dumps({"profile": "claude-200k", "compact_limit": 100_000}),
                encoding="utf-8",
            )
            env = {"BATON_GATE_COMPACT_LIMIT": "64000", "BATON_GATE_CONTEXT_WINDOW": "128000", "BATON_GATE_OUTPUT_RESERVE": "32000"}
            # Env overrides config/session; CLI overrides env
            pol_env = resolve_gate_policy(state_dir=state_dir, session_metadata={"compact_limit": 110_000}, environ=env)
            self.assertEqual((pol_env.lookahead_start, pol_env.soft_limit, pol_env.hard_limit), (31_000, 42_000, 51_000))
            pol_cli = resolve_gate_policy(compact_limit=120_000, state_dir=state_dir, environ=env)
            self.assertEqual(pol_cli.effective_ceiling_u, 96_000)
            self.assertEqual(pol_cli.hard_limit, 83_000)

            log_path = root / "usage.jsonl"
            log_path.write_text(
                "\n".join([
                    json.dumps({"stepIdx": 1, "usage": {"input_tokens": 22_000, "cached_tokens": 0}}),
                    json.dumps({"stepIdx": 2, "usage": {"input_tokens": 25_000, "cached_tokens": 0}}),
                ]) + "\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "baton_core.cli", "--state-dir", str(state_dir), "--json", "gate", "--log-file", str(log_path), "--cache-semantics", "included_in_input", "--usage-scope", "single_turn", "--profile", "shared-64k"],
                cwd=str(REPO_ROOT),
                env={**os.environ, "PYTHONPATH": str(SRC_DIR)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, EXIT_OK, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["gate"]["action"], "soft_warn")
            self.assertEqual(out["policy"]["hard_limit"], 35_000)

            # Native handle_pre_invocation honors session_metadata & user config precedence
            state_dir_s = root / "state_session"
            pre = handle_pre_invocation(
                {"conversationId": "c_p3d", "stepIdx": 3, "observations": [{"input_tokens": 22_000, "cached_tokens": 0, "cache_semantics": "included_in_input", "usage_scope": "single_turn"}, {"input_tokens": 25_000, "cached_tokens": 0, "cache_semantics": "included_in_input", "usage_scope": "single_turn"}], "session_metadata": {"profile": "shared-64k"}},
                store=BatonStore(state_dir=state_dir_s),
            )
            self.assertEqual(len(pre["injectSteps"]), 1)
            self.assertIn("soft_warn", pre["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_3_fix1_fix2_fix3_fix4_claude_and_core_fixes(self) -> None:
        # Fix 1: 3-part cache, write-only, missing breakdown -> None, nested envelopes
        res_3p = normalize_usage_event(
            "claude",
            {"usage": {"input_tokens": 8_000, "cache_creation_input_tokens": 35_000, "cache_read_input_tokens": 82_000}, "usage_scope": "single_turn"},
        )
        self.assertEqual((res_3p["value"], res_3p["confidence"]), (125_000, "context_exact"))
        res_wo = normalize_usage_event("claude", {"usage": {"input_tokens": 8_000, "cache_creation_input_tokens": 40_000}, "usage_scope": "single_turn"})
        self.assertEqual(res_wo["value"], 48_000)
        self.assertIsNone(UsageObservation(8_000, None, 0, "excluded_from_input", "single_turn", "context_exact").effective_context_tokens())
        cw_norm = normalize_usage_event("claude", {"context_window": {"context_window_size": 200_000, "current_usage": {"input_tokens": 8_000, "cache_creation_input_tokens": 35_000, "cache_read_input_tokens": 82_000}}})
        self.assertEqual(cw_norm["value"], 125_000)

        # Fix 2: Claude PreToolUse permission neutrality + Fix 1 hard_stop
        pre = handle_claude_hook("PreToolUse", {"tool_name": "Read", "tool_input": {"file_path": "a.py", "limit": 5}, "message": {"usage": {"input_tokens": 8_000, "cache_creation_input_tokens": 35_000, "cache_read_input_tokens": 82_000}}})
        self.assertNotIn("permissionDecision", pre["hookSpecificOutput"])
        self.assertEqual(pre["advisory"]["gate"]["action"], "hard_stop")

        # Fix 3: bounded transcript_path tail with dedup, sidechain skip, compact reset, H=2.0
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp) / "claude_sess.jsonl"
            lines = [
                json.dumps({"sessionId": "s1", "requestId": "r0", "message": {"id": "m0", "model": "claude-sonnet-4", "usage": {"input_tokens": 60_000, "cache_read_input_tokens": 0}}}),
                json.dumps({"sessionId": "s1", "type": "system", "subtype": "compact_boundary"}),
                json.dumps({"sessionId": "s1", "isSidechain": True, "requestId": "r_sub", "message": {"usage": {"input_tokens": 130_000, "cache_read_input_tokens": 0}}}),
                json.dumps({"sessionId": "s1", "requestId": "r1", "message": {"id": "m1", "model": "claude-sonnet-4", "usage": {"input_tokens": 76_000, "cache_read_input_tokens": 0}}}),
                json.dumps({"sessionId": "s1", "requestId": "r1", "message": {"id": "m1", "model": "claude-sonnet-4", "usage": {"input_tokens": 76_000, "cache_read_input_tokens": 0, "output_tokens": 90}}}),
                json.dumps({"sessionId": "s1", "requestId": "r2", "message": {"id": "m2", "model": "claude-sonnet-4", "usage": {"input_tokens": 84_000, "cache_read_input_tokens": 0}}}),
            ]
            tp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            obs = read_claude_transcript_observations(tp, session_id="s1", max_points=8)
            self.assertEqual(len(obs), 3)  # r0 (epoch 0), r1 deduped (epoch 1), r2 (epoch 1)
            hook_res = handle_claude_hook("PreToolUse", {"session_id": "s1", "transcript_path": str(tp), "tool_name": "Read", "tool_input": {"limit": 5}})
            self.assertTrue(hook_res["advisory"]["gate"]["window_reset"])
            self.assertEqual(hook_res["advisory"]["gate"]["action"], "soft_warn")
            self.assertAlmostEqual(hook_res["advisory"]["gate"]["horizon_steps"], 2.0, places=6)

        # Fix 4: transcript_bytes demoted, exact usage beats estimated_tokens, estimated capped at soft_handoff
        tb = normalize_usage_event("claude", {"transcript_bytes": 520_000})
        self.assertIsNone(tb["value"])
        self.assertEqual(tb["confidence"], "unknown")
        self.assertEqual(tb["advisory_read_bytes"], 520_000)
        exact_first = normalize_usage_event("claude", {"estimated_tokens": 130_000, "usage": {"input_tokens": 50_000, "cache_read_input_tokens": 0}, "usage_scope": "single_turn"})
        self.assertEqual((exact_first["value"], exact_first["confidence"]), (50_000, "context_exact"))
        est_ev = evaluate_context_gate([UsageObservation(130_000, 0, 0, "included_in_input", "single_turn", "context_estimated")])
        self.assertEqual(est_ev.action, "soft_handoff")

    def test_4_fix5_t2_signal_and_gemini_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=state_dir)

            # Missing run id fails closed when --emit-t2-signal is requested alone
            with self.assertRaises(ValidationError) as m_err:
                pack_handoff(store, wt, {"goal": "Check signal guard", "checkpoint": "Ready", "artifacts": ["work.py"], "next_actions": ["Run pack with t2_run_id"]}, emit_t2_signal=True)
            self.assertEqual(m_err.exception.code, "MISSING_T2_RUN_ID")

            # Pack with BATON_T2_RUN_ID writes signal atomically and feeds t2_loop
            def t2_child(_cmd, target_wt, ctx):
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "baton_core.cli", "--state-dir", ctx["state_dir"], "--worktree", str(target_wt), "--json", "pack", "--input-json", json.dumps({"goal": "Test T2 signal integration", "checkpoint": "Pack emitted signal cleanly", "artifacts": ["work.py"], "next_actions": ["Stop cleanly on auto_relay=False"]}), "--emit-t2-signal"],
                    cwd=str(REPO_ROOT),
                    env={**os.environ, "PYTHONPATH": str(SRC_DIR), "BATON_T2_RUN_ID": ctx["run_id"], "BATON_STATE_DIR": ctx["state_dir"]},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                parsed = json.loads(proc.stdout)
                sig_data = json.loads(Path(parsed["t2_signal_path"]).read_text(encoding="utf-8"))
                self.assertEqual(sig_data["schema"], SIGNAL_SCHEMA_VERSION)
                self.assertEqual(sig_data["signal_id"], parsed["t2_signal_id"])
                return {"returncode": 0, "cost_usd": 0.05}

            t2_res = run_t2_loop(store=store, worktree=wt, runner="gemini", initial_prompt="Run", allow_headless_exec=True, cooldown_seconds=0.0, runner_executor=t2_child)
            self.assertTrue(t2_res["ok"])
            self.assertEqual(t2_res["stop_reason"], "auto_relay_disallowed")

            # Gemini AfterModel persistence + chunk dedup -> BeforeAgent/AfterTool additionalContext & AfterAgent compat
            am1 = handle_gemini_hook("AfterModel", {"session_id": "g1", "requestId": "req1", "llm_response": {"usageMetadata": {"promptTokenCount": 76_000}}}, store=store)
            self.assertTrue(am1["persisted"])
            handle_gemini_hook("AfterModel", {"session_id": "g1", "requestId": "req1", "llm_response": {"usageMetadata": {"promptTokenCount": 76_000, "candidatesTokenCount": 120}}}, store=store)
            am2 = handle_gemini_hook("AfterModel", {"session_id": "g1", "requestId": "req2", "llm_response": {"usageMetadata": {"promptTokenCount": 84_000}}}, store=store)
            self.assertEqual(am2["advisory"]["gate"]["action"], "soft_warn")
            self.assertAlmostEqual(am2["advisory"]["gate"]["horizon_steps"], 2.0, places=6)

            ba = handle_gemini_hook("BeforeAgent", {"session_id": "g1"}, store=store)
            self.assertTrue(ba["model_visible_injection"])
            self.assertIn("Context gate advisory", ba["hookSpecificOutput"]["additionalContext"])
            at = handle_gemini_hook("AfterTool", {"session_id": "g1", "toolName": "read_file", "toolInput": {"limit": 10}}, store=store)
            self.assertTrue(at["model_visible_injection"])
            self.assertIn("Context gate advisory", at["hookSpecificOutput"]["additionalContext"])
            aa = handle_gemini_hook("AfterAgent", {"session_id": "g1"}, store=store)
            self.assertFalse(aa["model_visible_injection"])


if __name__ == "__main__":
    unittest.main()
