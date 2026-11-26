# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for streaming --focus (#5), context_gate (#6), fencing, and four-domain leases."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from baton_core.context_gate import (
    UsageObservation,
    evaluate_context_gate,
    extract_event_metadata,
    read_tail_jsonl_observations,
)
from baton_core.errors import DriftError, LeaseConflictError, UnknownEffectError, ValidationError
from baton_core.fence import fence_untrusted_data, sanitize_untrusted_text
from baton_core.focus import read_focus_slice, verify_focus_slice
from baton_core.storage import BatonStore


class SecurityAndGateContractTests(unittest.TestCase):
    def test_defect_5_streaming_focus_confinement_and_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            outside = root / "outside"
            wt.mkdir()
            outside.mkdir()
            secret = outside / "secret.txt"
            secret.write_text("TOP_SECRET\n", encoding="utf-8")

            # Relative traversal and absolute path blocked
            for bad in ("../outside/secret.txt", str(secret), "/etc/passwd", "C:/Windows/win.ini"):
                with self.assertRaises(ValidationError) as ctx:
                    read_focus_slice(wt, f"{bad}#L1-L5")
                self.assertEqual(ctx.exception.code, "FOCUS_OUT_OF_BOUNDS")

            # Escaping symlink blocked (best-effort on Windows if privilege allows)
            link_path = wt / "escape_link.txt"
            try:
                os.symlink(secret, link_path)
            except OSError:
                pass
            else:
                with self.assertRaises(ValidationError) as ctx:
                    read_focus_slice(wt, "escape_link.txt#L1-L2")
                self.assertEqual(ctx.exception.code, "FOCUS_OUT_OF_BOUNDS")

            # Streaming scan budget enforced without full-file read
            big = wt / "big.log"
            with big.open("wb") as fh:
                for i in range(400):
                    fh.write(f"line-{i:04d}-{'x' * 200}\n".encode("utf-8"))

            ok_slice = read_focus_slice(wt, "big.log#L5-L10", max_scan_bytes=8192)
            self.assertEqual(ok_slice.line_count, 6)
            self.assertLess(ok_slice.bytes_scanned, 4096)

            with self.assertRaises(ValidationError) as over:
                read_focus_slice(wt, "big.log#L300-L310", max_scan_bytes=4096)
            self.assertEqual(over.exception.code, "FOCUS_SCAN_EXCEEDED")

            # Focus digest drift detection
            meta = ok_slice.metadata_dict()
            text = big.read_text(encoding="utf-8").replace("line-0006", "MUTATED-6")
            big.write_text(text, encoding="utf-8")
            with self.assertRaises(DriftError) as drift:
                verify_focus_slice(wt, meta)
            self.assertEqual(drift.exception.code, "FOCUS_DRIFT")

    def test_defect_6_context_gate_semantics_reset_horizon_and_stepidx(self) -> None:
        # 1) Cache semantics: no double-counting for included_in_input; unknown/cumulative -> None
        inc = UsageObservation(input_tokens=80_000, cached_tokens=60_000, output_tokens=500, cache_semantics="included_in_input", usage_scope="single_turn", confidence="context_exact")
        exc = UsageObservation(input_tokens=20_000, cached_tokens=60_000, output_tokens=500, cache_semantics="excluded_from_input", usage_scope="single_turn", confidence="context_exact")
        unk = UsageObservation(input_tokens=50_000, cached_tokens=10_000, output_tokens=500, cache_semantics="unknown", usage_scope="single_turn")
        cum = UsageObservation(input_tokens=50_000, cached_tokens=10_000, output_tokens=500, cache_semantics="included_in_input", usage_scope="cumulative")
        self.assertEqual(inc.effective_context_tokens(), 80_000)
        self.assertEqual(exc.effective_context_tokens(), 80_000)
        self.assertIsNone(unk.effective_context_tokens())
        self.assertIsNone(cum.effective_context_tokens())

        # 2) Missing/corrupt tail file yields 'unknown', NEVER 0
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.jsonl"
            obs = read_tail_jsonl_observations(missing, cache_semantics="included_in_input", usage_scope="single_turn")
            ev = evaluate_context_gate(obs)
            self.assertEqual(ev.action, "unknown")
            self.assertIsNone(ev.effective_tokens)

            # Bounded tail read with official stepIdx field
            log_file = Path(tmp) / "usage.jsonl"
            lines = [
                json.dumps({"stepIdx": 7, "usage": {"input_tokens": 76_000, "cached_tokens": 30_000}}),
                json.dumps({"stepIdx": 8, "usage": {"input_tokens": 84_000, "cached_tokens": 35_000}}),
            ]
            log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tail_obs = read_tail_jsonl_observations(log_file, cache_semantics="included_in_input", usage_scope="single_turn")
            self.assertEqual(len(tail_obs), 2)
            self.assertEqual(tail_obs[-1].step_idx, 8)

        # 3) Exact drop == 10,000 triggers inclusive window reset
        reset_obs = [
            UsageObservation(90_000, 0, 0, "included_in_input", "single_turn", "context_exact"),
            UsageObservation(80_000, 0, 0, "included_in_input", "single_turn", "context_exact"),
        ]
        ev_reset = evaluate_context_gate(reset_obs)
        self.assertTrue(ev_reset.window_reset)
        self.assertEqual(ev_reset.action, "ok")

        # 4) Unrounded H gating: H=3.04 stays 'ok'; H=2.99 triggers 'soft_warn'
        obs_no_warn = [
            UsageObservation(79_600, 0, 0, "included_in_input", "single_turn", "context_exact"),
            UsageObservation(84_600, 0, 0, "included_in_input", "single_turn", "context_exact"),
        ]  # delta=5000, rem=15400 => H=3.08 > 3.0
        self.assertEqual(evaluate_context_gate(obs_no_warn).action, "ok")
        obs_warn = [
            UsageObservation(80_100, 0, 0, "included_in_input", "single_turn", "context_exact"),
            UsageObservation(85_100, 0, 0, "included_in_input", "single_turn", "context_exact"),
        ]  # delta=5000, rem=14900 => H=2.98 <= 3.0
        self.assertEqual(evaluate_context_gate(obs_warn).action, "soft_warn")

        # 5) stepIdx + subagent parentConversationId exemption
        step_idx, parent_id, is_sub = extract_event_metadata({"stepIdx": 14, "parentConversationId": "conv_root"})
        self.assertEqual((step_idx, parent_id, is_sub), (14, "conv_root", True))
        ev_sub = evaluate_context_gate(obs_warn, event={"stepIdx": 14, "parentConversationId": "conv_root"})
        self.assertEqual(ev_sub.action, "skip_subagent")
        self.assertTrue(ev_sub.is_subagent)

    def test_random_nonce_fence_and_sanitization(self) -> None:
        raw = "hello\x1b[31mred\x1b[0m\u202espoof\x07world"
        cleaned = sanitize_untrusted_text(raw, single_line=False)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\u202e", cleaned)
        self.assertIn("\\x07", cleaned)

        f1 = fence_untrusted_data("body text", source="focus_slice", ref_id="ho_123")
        f2 = fence_untrusted_data("body text", source="focus_slice", ref_id="ho_123")
        self.assertNotEqual(f1.nonce, f2.nonce)
        self.assertEqual(len(f1.nonce), 32)

        # Closing delimiter preserved even under tight byte truncation
        bounded = fence_untrusted_data("A" * 1000, source="snapshot_text", ref_id="ho_123", max_total_bytes=200)
        self.assertTrue(bounded.truncated)
        self.assertLessEqual(bounded.byte_length, 200)
        self.assertTrue(bounded.rendered.endswith(f"<<<END_BATON_UNTRUSTED_DATA:{bounded.nonce}>>>"))

    def test_four_domain_mutex_leases_and_dispatch_intents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)

            # Domain 2 + 1: native priority and worktree native vs t2 mutex
            selected = store.bind_session_driver(
                workspace_key=ws_key,
                host_namespace="antigravity",
                host_profile="default",
                host_session_id="s1",
                enabled_drivers=["native", "t1", "t2"],
                requested_driver="native",
            )
            self.assertEqual(selected, "native")
            with self.assertRaises(LeaseConflictError) as mutex:
                store.bind_session_driver(
                    workspace_key=ws_key,
                    host_namespace="cli",
                    host_profile="default",
                    host_session_id="s2",
                    enabled_drivers=["t2"],
                    requested_driver="t2",
                )
            self.assertEqual(mutex.exception.code, "WORKTREE_DRIVER_MUTEX")

            # Domain 3 + 4: CAS lease, clock regression, expired-with-pending -> UnknownEffectError
            l1 = store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=1000.0)
            self.assertEqual(l1.generation, 1)

            with self.assertRaises(LeaseConflictError) as clk:
                store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=999.0)
            self.assertEqual(clk.exception.code, "CLOCK_REGRESSION")

            tag = store.reserve_dispatch_intent(handoff_id="ho_test_1", workspace_key=ws_key, lease=l1)
            self.assertTrue(tag.startswith("baton-relay:ho_test_1:"))

            # Lease expired while pending intent is unresolved MUST block secondary creation
            with self.assertRaises(UnknownEffectError):
                store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=2000.0)

            # Resolving intent to 'dispatched' allows next generation lease
            store.mark_dispatch_outcome(handoff_id="ho_test_1", state="dispatched", target_session_id="conv_new")
            l2 = store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=2001.0)
            self.assertEqual(l2.generation, 2)

            # Incompatible schema version fails closed
            conn = sqlite3.connect(str(store.db_path))
            conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
            conn.commit()
            conn.close()
            with self.assertRaises(LeaseConflictError) as ver:
                BatonStore(state_dir=root / "state")
            self.assertEqual(ver.exception.code, "INCOMPATIBLE_STATE_VERSION")


if __name__ == "__main__":
    unittest.main()
