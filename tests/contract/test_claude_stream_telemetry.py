# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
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

from adapters.universal.t2_loop import (
    _UsageStreamMonitor,
    prepare_runner_invocation,
    run_t2_loop,
)
from baton_core.context_gate import (
    extract_claude_result_billing,
    extract_claude_stream_observation,
    extract_event_metadata,
)
from baton_core.storage import BatonStore


def _init_git_repo(wt: Path) -> None:
    for cmd in (
        ["git", "init"],
        ["git", "config", "user.name", "Test User"],
        ["git", "config", "user.email", "test@example.com"],
    ):
        subprocess.run(cmd, cwd=str(wt), check=True, capture_output=True)
    (wt / "app.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(wt), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(wt), check=True, capture_output=True)


def _assistant_event(
    *,
    inp: int = 2,
    cache_create: int = 15_469,
    cache_read: int = 17_421,
    out: int = 4,
    request_id: str = "req_demo_001",
    parent_tool_use_id: str | None = None,
) -> dict:
    return {
        "type": "assistant",
        "parent_tool_use_id": parent_tool_use_id,
        "request_id": request_id,
        "session_id": "sess_demo_001",
        "uuid": f"uuid_{request_id}",
        "message": {
            "id": f"msg_{request_id}",
            "model": "claude-sonnet-4",
            "usage": {
                "input_tokens": inp,
                "cache_creation_input_tokens": cache_create,
                "cache_read_input_tokens": cache_read,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": 0,
                    "ephemeral_1h_input_tokens": cache_create,
                },
                "output_tokens": out,
            },
        },
    }


def _result_event(
    *,
    total_cost_usd: float | None = 0.316482,
    inp: int = 4,
    cache_create: int = 18_473,
    cache_read: int = 51_010,
    out: int = 267,
    model_usage: dict | None = None,
) -> dict:
    ev: dict = {
        "type": "result",
        "subtype": "success",
        "usage": {
            "input_tokens": inp,
            "cache_creation_input_tokens": cache_create,
            "cache_read_input_tokens": cache_read,
            "output_tokens": out,
        },
    }
    if total_cost_usd is not None:
        ev["total_cost_usd"] = total_cost_usd
    if model_usage is not None:
        ev["modelUsage"] = model_usage
    return ev


class ClaudeStreamTelemetryTests(unittest.TestCase):
    def test_extract_event_metadata_claude_fields(self) -> None:
        self.assertEqual(extract_event_metadata({"parent_tool_use_id": "toolu_demo_1"}), (None, "toolu_demo_1", True))
        self.assertEqual(extract_event_metadata({"parentToolUseId": "toolu_demo_2"}), (None, "toolu_demo_2", True))
        self.assertEqual(extract_event_metadata({"parent_tool_use_id": ""}), (None, None, False))
        self.assertEqual(extract_event_metadata({"parent_tool_use_id": None}), (None, None, False))
        self.assertEqual(extract_event_metadata({"is_sidechain": True}), (None, None, True))
        self.assertEqual(extract_event_metadata({"isSidechain": True}), (None, None, True))

    def test_extract_claude_stream_observation(self) -> None:
        obs = extract_claude_stream_observation(_assistant_event())
        assert obs is not None
        self.assertEqual(obs.effective_context_tokens(), 32_892)
        self.assertEqual(obs.cache_semantics, "excluded_from_input")
        self.assertEqual(obs.usage_scope, "single_turn")
        self.assertEqual(obs.confidence, "context_exact")
        self.assertEqual(obs.source, "claude_stream_json")
        self.assertEqual(obs.request_id, "req_demo_001")
        self.assertEqual(obs.model, "claude-sonnet-4")

        no_cache = extract_claude_stream_observation(
            {"type": "assistant", "usage": {"input_tokens": 120, "output_tokens": 9}}
        )
        assert no_cache is not None
        self.assertEqual(no_cache.cached_tokens, 0)
        self.assertEqual(no_cache.effective_context_tokens(), 120)

        self.assertIsNone(extract_claude_stream_observation(_assistant_event(parent_tool_use_id="toolu_sub_1")))
        self.assertIsNone(extract_claude_stream_observation(_result_event()))
        self.assertIsNone(extract_claude_stream_observation({**_assistant_event(), "usage_scope": "cumulative"}))

    def test_extract_claude_result_billing(self) -> None:
        b1 = extract_claude_result_billing(_result_event())
        assert b1 is not None
        self.assertAlmostEqual(b1["cost_usd"], 0.316482, places=6)
        self.assertEqual(b1["billing_input_tokens"], 69_487)
        self.assertEqual(b1["billing_cached_input_tokens"], 51_010)
        self.assertEqual(b1["billing_cache_creation_tokens"], 18_473)
        self.assertEqual(b1["billing_uncached_input_tokens"], 4)
        self.assertEqual(b1["billing_output_tokens"], 267)

        b2 = extract_claude_result_billing(
            _result_event(
                total_cost_usd=None,
                model_usage={"claude-sonnet-4": {"costUSD": 0.12}, "claude-haiku-4": {"costUSD": 0.03}},
            )
        )
        assert b2 is not None
        self.assertAlmostEqual(b2["cost_usd"], 0.15, places=6)
        self.assertIsNone(extract_claude_result_billing(_assistant_event()))

    def test_usage_stream_monitor_dedup_subagent_and_cost(self) -> None:
        mon = _UsageStreamMonitor("claude", None, None)
        mon.feed_line(json.dumps({"type": "system", "subtype": "init"}))
        mon.feed_line(json.dumps(_assistant_event(out=4, request_id="req_demo_1")))
        mon.feed_line(json.dumps(_assistant_event(out=55, request_id="req_demo_1")))
        mon.feed_line(
            json.dumps(
                _assistant_event(
                    inp=90_000,
                    cache_create=20_000,
                    cache_read=20_000,
                    request_id="req_sub_1",
                    parent_tool_use_id="toolu_sub_1",
                )
            )
        )
        mon.feed_line(json.dumps(_result_event(total_cost_usd=0.25)))
        self.assertEqual(len(mon._observations), 1)
        self.assertEqual(mon._observations[0].output_tokens, 55)
        self.assertEqual(mon.peak_context_tokens, 32_892)
        self.assertEqual(mon.gate_action, "ok")
        self.assertAlmostEqual(mon.cost_usd, 0.25, places=6)
        self.assertEqual(mon.billing_input_tokens, 69_487)

    def test_prepare_runner_invocation_claude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            wt.mkdir()
            cmd_short, stdin_short = prepare_runner_invocation("claude", wt, "Ping")
            self.assertEqual(cmd_short, ["claude", "-p", "--output-format", "stream-json", "--verbose", "Ping"])
            self.assertIsNone(stdin_short)

            multiline = "line1\nline2"
            cmd_ml, stdin_ml = prepare_runner_invocation("claude", wt, multiline)
            self.assertEqual(cmd_ml, ["claude", "-p", "--output-format", "stream-json", "--verbose"])
            self.assertEqual(stdin_ml, multiline)

            long_prompt = "a" * 4097
            cmd_long, stdin_long = prepare_runner_invocation("claude", wt, long_prompt)
            self.assertEqual(cmd_long, ["claude", "-p", "--output-format", "stream-json", "--verbose"])
            self.assertEqual(stdin_long, long_prompt)

    def test_e2e_default_executor_claude_stream_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=state_dir)
            ws_key = store.ensure_worktree(wt)

            fake_py = root / "fake_claude.py"
            fake_py.write_text(
                "\n".join(
                    [
                        "import json, sys, time",
                        "from pathlib import Path",
                        "cfg = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))",
                        "sys.path.insert(0, cfg['repo_root'])",
                        "sys.path.insert(0, cfg['src_dir'])",
                        "from adapters.universal.t2_loop import write_handoff_ready_signal",
                        "from baton_core.snapshot import pack_handoff",
                        "from baton_core.storage import BatonStore",
                        "for ev in cfg['events']:",
                        "    print(json.dumps(ev), flush=True)",
                        "if cfg.get('sleep_seconds', 0.0) > 0:",
                        "    time.sleep(float(cfg['sleep_seconds']))",
                        "if cfg.get('pack', False):",
                        "    st = BatonStore(state_dir=Path(cfg['state_dir']))",
                        "    packed = pack_handoff(",
                        "        st, Path(cfg['worktree']),",
                        "        {'goal': 'Verify Claude telemetry', 'checkpoint': 'Done', 'artifacts': ['app.py'], 'next_actions': ['Next']},",
                        "        auto_relay=bool(cfg.get('auto_relay', False)),",
                        "    )",
                        "    write_handoff_ready_signal(st.state_dir, cfg['workspace_key'], run_id=cfg['run_id'], handoff_id=packed['handoff_id'], cost_usd=0.0)",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            def _run_case(run_id: str, events: list[dict], *, auto_relay: bool = False, pack: bool = True, sleep_seconds: float = 0.0, **kw):
                cfg_p = root / f"{run_id}.json"
                cfg_p.write_text(
                    json.dumps(
                        {
                            "repo_root": str(REPO_ROOT),
                            "src_dir": str(SRC_DIR),
                            "state_dir": str(state_dir),
                            "worktree": str(wt),
                            "workspace_key": ws_key,
                            "run_id": run_id,
                            "events": events,
                            "auto_relay": auto_relay,
                            "pack": pack,
                            "sleep_seconds": sleep_seconds,
                        }
                    ),
                    encoding="utf-8",
                )
                return run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="Check status",
                    allow_headless_exec=True,
                    cooldown_seconds=0.0,
                    run_id=run_id,
                    runner_cmd_template=["{python}", "-B", str(fake_py), str(cfg_p), "{prompt}"],
                    **kw,
                )

            # Scenario A: Normal 1-hop completion
            res_a = _run_case(
                "run-claude-a",
                [{"type": "system", "subtype": "init"}, _assistant_event(), _result_event()],
                auto_relay=False,
            )
            self.assertTrue(res_a["ok"])
            self.assertEqual(res_a["stop_reason"], "auto_relay_disallowed")
            it_a = res_a["iterations"][0]
            self.assertEqual(it_a["peak_context_tokens"], 32_892)
            self.assertEqual(it_a["observations_count"], 1)
            self.assertEqual(it_a["gate_action"], "ok")
            self.assertAlmostEqual(it_a["cost_usd"], 0.316482, places=6)
            self.assertAlmostEqual(res_a["total_cost_usd"], 0.316482, places=6)
            self.assertEqual(it_a["billing_input_tokens"], 69_487)
            self.assertEqual(it_a["billing_cached_input_tokens"], 51_010)
            self.assertEqual(it_a["billing_output_tokens"], 267)

            # Scenario B: Streaming hard_stop early termination
            res_b = _run_case(
                "run-claude-b",
                [
                    {"type": "system", "subtype": "init"},
                    _assistant_event(inp=10, cache_create=50_000, cache_read=80_000, request_id="req_hard"),
                ],
                pack=False,
                sleep_seconds=8.0,
                watermark_early_stop="hard_stop",
                watermark_grace_seconds=0.0,
                hop_timeout_seconds=10.0,
                gate_lookahead_start=75_000,
                gate_soft_limit=100_000,
                gate_hard_limit=120_000,
            )
            self.assertTrue(res_b["watchdog"]["tripped"])
            self.assertEqual(res_b["watchdog"]["reason"], "watermark_hard_stop")
            self.assertTrue(res_b["iterations"][0]["watchdog_tripped"])
            self.assertEqual(res_b["iterations"][0]["watchdog_reason"], "watermark_hard_stop")
            self.assertEqual(res_b["stop_reason"], "watermark_hard_stop")

            # Scenario C: Budget exceeded from result.total_cost_usd
            res_c = _run_case(
                "run-claude-c",
                [{"type": "system", "subtype": "init"}, _assistant_event(), _result_event(total_cost_usd=0.45)],
                auto_relay=True,
                max_cost_usd=0.40,
                max_batons=3,
            )
            self.assertEqual(res_c["stop_reason"], "budget_exceeded")
            self.assertEqual(len(res_c["iterations"]), 1)
            self.assertAlmostEqual(res_c["total_cost_usd"], 0.45, places=6)


if __name__ == "__main__":
    unittest.main()
