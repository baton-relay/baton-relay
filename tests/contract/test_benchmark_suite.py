# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for the synthetic SWE benchmark suite and telemetry policy."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bench.harness import run_benchmark
from bench.stats import ALL_ARMS, REQUIRED_TASKS, load_events_jsonl, verify_replay


class BenchmarkSuiteContractTest(unittest.TestCase):
    def test_paired_run_and_offline_replay_match_exactly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="baton_bench_test_") as tmp_raw:
            tmp = Path(tmp_raw)
            events_p = tmp / "handoff_events_v1.jsonl"
            summary_p = tmp / "summary_v1.json"

            summary = run_benchmark(
                repeats=2,
                base_seed=9001,
                events_out=events_p,
                summary_out=summary_p,
            )
            self.assertEqual(summary["origin"], "synthetic")
            self.assertEqual(summary["total_events"], len(REQUIRED_TASKS) * len(ALL_ARMS) * 2)

            events = load_events_jsonl(events_p)
            self.assertTrue(all(ev["origin"] == "synthetic" for ev in events))
            self.assertTrue(all(ev["repo_clean_after"] is True for ev in events))

            # Relay arm must pass 100%, catch fixed-HEAD drift, and honor terminal gate
            relay = summary["by_arm"]["relay"]
            self.assertEqual(relay["pass_rate"], 1.0)
            self.assertEqual(relay["drift_block_rate"], 1.0)
            self.assertEqual(relay["terminal_gate_rate"], 1.0)
            self.assertEqual(relay["snapshot_within_4096_rate"], 1.0)

            # Ablation comparisons verify each mechanism contributes measurably
            self.assertLess(summary["by_arm"]["ablation_no_plan"]["terminal_gate_rate"], 1.0)
            self.assertGreater(
                summary["by_arm"]["ablation_no_lookahead"]["peak_context_tokens_mean"],
                relay["peak_context_tokens_mean"],
            )
            self.assertGreater(
                summary["by_arm"]["ablation_no_focus"]["reread_bytes_mean"],
                relay["reread_bytes_mean"],
            )

            # Offline replay matches stored summary identically
            replayed = verify_replay(events_p, summary_p, min_repeats=2)
            self.assertEqual(replayed, summary)

    def test_published_results_and_coarse_telemetry_policy(self) -> None:
        events_p = REPO_ROOT / "bench" / "results" / "handoff_events_v1.jsonl"
        summary_p = REPO_ROOT / "bench" / "results" / "summary_v1.json"
        if events_p.exists() and summary_p.exists():
            replayed = verify_replay(events_p, summary_p, min_repeats=10)
            self.assertTrue(replayed["pairing_verified"])
            for task in REQUIRED_TASKS:
                self.assertGreaterEqual(replayed["repeats_per_task"][task], 10)

        telemetry_p = REPO_ROOT / "bench" / "telemetry" / "production_summary_v1.jsonl"
        self.assertTrue(telemetry_p.exists())
        lines = [ln for ln in telemetry_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["disclosure_policy"], "option_a_coarse_bands_only")
        self.assertFalse(row["privacy_gates"]["per_event_rows_published"])
        self.assertFalse(row["privacy_gates"]["hmac_pseudonymous_rows_published"])
        self.assertTrue(row["privacy_gates"]["sub_threshold_recent_window_withheld"])
        self.assertEqual(row["observation_count_band"], "[200, 225)")
        self.assertEqual(row["snapshot_bytes_p50_band"], "[2560, 3072) B")
        self.assertEqual(row["source_waterline_p50_band"], "[130000, 140000) tokens")


if __name__ == "__main__":
    unittest.main()
