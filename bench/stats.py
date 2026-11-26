# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic aggregation and offline replay verifier for handoff_events_v1.jsonl."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

REQUIRED_TASKS = ("cache-refactor", "journal-migration", "build-log-triage")
MAIN_ARMS = ("relay", "manual_relay", "native_compact", "continuous")
ABLATION_ARMS = ("ablation_no_plan", "ablation_no_lookahead", "ablation_no_focus")
ALL_ARMS = MAIN_ARMS + ABLATION_ARMS


def _percentile(values: list[int | float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = (len(ordered) - 1) * p
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 3)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo), 3)


def _mean(values: list[int | float]) -> float:
    if not values:
        return 0.0
    return round(sum(float(v) for v in values) / len(values), 3)


def load_events_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        item = json.loads(raw)
        if item.get("schema") != "handoff-events/v1":
            raise ValueError(f"Line {line_no}: unexpected schema {item.get('schema')!r}")
        if item.get("origin") != "synthetic":
            raise ValueError(f"Line {line_no}: origin must be 'synthetic', got {item.get('origin')!r}")
        if item.get("usage_kind") not in {"synthetic_token_model", "live_provider_exact"}:
            raise ValueError(f"Line {line_no}: invalid usage_kind {item.get('usage_kind')!r}")
        if not isinstance(item.get("elapsed_us"), int) or item["elapsed_us"] < 0:
            raise ValueError(f"Line {line_no}: elapsed_us must be non-negative int")
        rows.append(item)
    return rows


def aggregate_events(events: list[dict[str, Any]], *, min_repeats: int = 10) -> dict[str, Any]:
    if not events:
        raise ValueError("No events to aggregate")

    by_task_arm: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    seeds_by_task_arm: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)

    for ev in events:
        key = (str(ev["task"]), str(ev["arm"]))
        by_task_arm[key].append(ev)
        seeds_by_task_arm[key].append((int(ev["repeat_idx"]), int(ev["seed"])))

    # Verify paired design: every task has all arms with identical (repeat_idx, seed) sets
    pairing_ok = True
    repeats_per_task: dict[str, int] = {}
    for task in REQUIRED_TASKS:
        ref = sorted(seeds_by_task_arm.get((task, "relay"), []))
        repeats_per_task[task] = len(ref)
        if len(ref) < min_repeats:
            pairing_ok = False
        for arm in ALL_ARMS:
            cur = sorted(seeds_by_task_arm.get((task, arm), []))
            if cur != ref:
                pairing_ok = False

    by_arm_summary: dict[str, Any] = {}
    for arm in ALL_ARMS:
        arm_rows = [ev for ev in events if ev["arm"] == arm]
        drift_rows = [ev for ev in arm_rows if ev["drift_detected"] is not None]
        snap_rows = [ev for ev in arm_rows if ev["snapshot_bytes"] > 0]
        by_arm_summary[arm] = {
            "arm_group": "main" if arm in MAIN_ARMS else "ablation",
            "n": len(arm_rows),
            "pass_rate": round(sum(1 for r in arm_rows if r["passed"]) / max(1, len(arm_rows)), 4),
            "constraint_retention_rate": round(
                sum(1 for r in arm_rows if r["constraint_retained"]) / max(1, len(arm_rows)), 4
            ),
            "drift_block_rate": (
                round(sum(1 for r in drift_rows if r["drift_detected"]) / len(drift_rows), 4)
                if drift_rows
                else None
            ),
            "terminal_gate_rate": round(
                sum(1 for r in arm_rows if r["terminal_gate_honored"]) / max(1, len(arm_rows)), 4
            ),
            "repo_clean_rate": round(
                sum(1 for r in arm_rows if r["repo_clean_after"]) / max(1, len(arm_rows)), 4
            ),
            "snapshot_within_4096_rate": (
                round(sum(1 for r in snap_rows if r["snapshot_bytes"] <= 4096) / len(snap_rows), 4)
                if snap_rows
                else None
            ),
            "snapshot_bytes_p50": _percentile([r["snapshot_bytes"] for r in snap_rows], 0.5) if snap_rows else 0.0,
            "emitted_fenced_bytes_p50": _percentile([r["emitted_fenced_bytes"] for r in snap_rows], 0.5) if snap_rows else 0.0,
            "reread_bytes_mean": _mean([r["reread_bytes"] for r in arm_rows]),
            "peak_context_tokens_mean": _mean([r["peak_context_tokens"] for r in arm_rows]),
            "total_billed_tokens_mean": _mean([r["total_billed_tokens"] for r in arm_rows]),
            "protocol_core_us_p50": _percentile([r["protocol_core_us"] for r in arm_rows], 0.5),
            "protocol_core_us_p95": _percentile([r["protocol_core_us"] for r in arm_rows], 0.95),
            "elapsed_us_p50": _percentile([r["elapsed_us"] for r in arm_rows], 0.5),
            "elapsed_us_p95": _percentile([r["elapsed_us"] for r in arm_rows], 0.95),
        }

    by_task_summary: dict[str, Any] = {}
    for task in REQUIRED_TASKS:
        t_entry: dict[str, Any] = {}
        for arm in ALL_ARMS:
            rows = by_task_arm.get((task, arm), [])
            t_entry[arm] = {
                "n": len(rows),
                "pass_rate": round(sum(1 for r in rows if r["passed"]) / max(1, len(rows)), 4),
                "reread_bytes_mean": _mean([r["reread_bytes"] for r in rows]),
                "peak_context_tokens_mean": _mean([r["peak_context_tokens"] for r in rows]),
                "total_billed_tokens_mean": _mean([r["total_billed_tokens"] for r in rows]),
            }
        by_task_summary[task] = t_entry

    return {
        "schema": "handoff-benchmark-summary/v1",
        "origin": "synthetic",
        "execution_mode": "synthetic_harness",
        "usage_kind": "synthetic_token_model",
        "total_events": len(events),
        "pairing_verified": pairing_ok,
        "repeats_per_task": repeats_per_task,
        "by_arm": by_arm_summary,
        "by_task": by_task_summary,
    }


def verify_replay(events_path: Path, summary_path: Path, *, min_repeats: int = 10) -> dict[str, Any]:
    events = load_events_jsonl(events_path)
    recomputed = aggregate_events(events, min_repeats=min_repeats)
    if not recomputed["pairing_verified"]:
        raise ValueError("Paired repeat integrity check failed during replay")
    if summary_path.exists():
        stored = json.loads(summary_path.read_text(encoding="utf-8"))
        if stored != recomputed:
            raise ValueError("Replayed summary does not match stored summary_v1.json")
    return recomputed
