#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Paired 4-arm + 3-ablation synthetic SWE benchmark runner for Baton Relay."""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from baton_core.context_gate import UsageObservation, evaluate_context_gate
from baton_core.errors import DriftError
from baton_core.plan import init_plan
from baton_core.snapshot import pack_handoff, resume_handoff
from baton_core.storage import BatonStore

from bench.stats import ALL_ARMS, MAIN_ARMS, REQUIRED_TASKS, aggregate_events, verify_replay
from bench.tasks import (
    TaskContext,
    apply_build_log_triage_solution,
    apply_cache_refactor_solution,
    apply_journal_migration_solution,
    commit_all,
    evaluate_build_log_triage,
    evaluate_cache_refactor,
    evaluate_journal_migration,
    is_repo_clean_of_state_files,
    setup_build_log_triage,
    setup_cache_refactor,
    setup_journal_migration,
)

BUDGET_TOKENS = 120_000
HOST_PROFILE = "synthetic-swe-v1"


def _deterministic_roll(seed: int, task_id: str, arm: str, salt: str) -> float:
    rng = random.Random(f"{seed}:{task_id}:{arm}:{salt}")
    return rng.random()


def _simulate_context_profile(
    arm: str, *, use_lookahead: bool, reread_bytes: int, seed: int
) -> tuple[int, int]:
    """Return (peak_context_tokens, total_billed_tokens) under a fixed synthetic token model."""
    rng = random.Random(f"tok:{seed}:{arm}")
    jitter = rng.randint(-1200, 1200)
    reread_toks = reread_bytes // 4

    if arm in {"relay", "ablation_no_plan", "ablation_no_focus"}:
        # Lookahead gate triggers near ~88k before hitting 100k soft limit
        obs = [
            UsageObservation(
                step_idx=i,
                input_tokens=56_000 + i * 7_200,
                cached_tokens=0,
                output_tokens=1_200,
                cache_semantics="included_in_input",
                usage_scope="single_turn",
                confidence="context_exact",
                source="synthetic_harness",
            )
            for i in range(1, 6)
        ]
        ev = evaluate_context_gate(obs, soft_limit=100_000, hard_limit=120_000)
        base_peak = (
            int(ev.effective_tokens)
            if ev.effective_tokens is not None and ev.action in {"soft_warn", "soft_handoff"}
            else 92_000
        )
        peak = base_peak + jitter
        # Clean second window starts at ~18k + focus/reread overhead
        billed = peak + (18_000 + reread_toks + (jitter // 2))
        return peak, billed

    if arm == "ablation_no_lookahead":
        # No slope lookahead: hits 120k hard stop before packing
        peak = 121_400 + jitter
        billed = peak + (20_000 + reread_toks)
        return peak, billed

    if arm == "manual_relay":
        # Manual cut happens late (~112k) and incurs manual re-orientation overhead
        peak = 112_000 + jitter
        billed = peak + (26_000 + reread_toks)
        return peak, billed

    if arm == "native_compact":
        # Single conversation reaches ~115k, compacts to ~46k, then grows again to ~94k
        peak = 115_000 + jitter
        billed = peak + (46_000 + 38_000 + reread_toks)
        return peak, billed

    # continuous: stays in one window, accumulates across turns near/over budget
    peak = 136_000 + jitter + reread_toks
    billed = peak + 52_000
    return peak, billed


def _run_single_trial(task_id: str, arm: str, repeat_idx: int, seed: int) -> dict[str, Any]:
    t0_ns = time.perf_counter_ns()
    core_ns = 0

    use_baton = arm in {"relay", "manual_relay", "ablation_no_plan", "ablation_no_lookahead", "ablation_no_focus"}
    use_plan = arm in {"relay", "ablation_no_lookahead", "ablation_no_focus"}
    use_lookahead = arm in {"relay", "ablation_no_plan", "ablation_no_focus"}
    use_focus = arm in {"relay", "ablation_no_plan", "ablation_no_lookahead"}

    with tempfile.TemporaryDirectory(prefix=f"baton_bench_{task_id}_") as tmp_raw:
        tmp_root = Path(tmp_raw)
        worktree = tmp_root / "repo"
        state_dir = tmp_root / "state"

        if task_id == "cache-refactor":
            ctx = setup_cache_refactor(worktree, seed)
        elif task_id == "journal-migration":
            ctx = setup_journal_migration(worktree, seed)
        else:
            ctx = setup_build_log_triage(worktree, seed)

        snapshot_bytes = 0
        emitted_fenced_bytes = 0
        drift_detected: bool | None = None
        terminal_gate_honored = True
        reread_bytes = 0

        if use_baton:
            c0 = time.perf_counter_ns()
            store = BatonStore(state_dir=state_dir)
            ws_key = store.ensure_worktree(worktree)
            if use_plan:
                init_plan(
                    store,
                    ws_key,
                    goal=f"Complete synthetic SWE task {task_id}",
                    batons=[
                        {"id": "B1", "title": "Stage 1 prepare", "exit_gate": "Baseline committed"},
                        {"id": "B2", "title": "Stage 2 finalize", "exit_gate": "Evaluator passes"},
                    ],
                )
            payload: dict[str, Any] = {
                "goal": f"Finish {task_id} while preserving all frozen test invariants",
                "checkpoint": f"Stage 1 analyzed {ctx.tracked_artifact} and verified baseline invariants",
                "decisions": [
                    f"Preserve required token {ctx.expected_token} without breaking legacy contracts",
                    "Do not mutate target repository with state sidecars",
                ],
                "artifacts": [ctx.tracked_artifact],
                "open_issues": ["Apply stage 2 implementation and verify with external test harness"],
                "next_actions": [
                    f"Update {ctx.tracked_artifact} to satisfy frozen task tests and verify clean status"
                ],
            }
            if use_focus and ctx.focus_spec:
                payload["focus"] = ctx.focus_spec

            pack_res = pack_handoff(
                store,
                worktree,
                payload,
                auto_relay=True,
                baton_done="B1" if use_plan else None,
            )
            snapshot_bytes = int(pack_res["snapshot_bytes"])
            hid = str(pack_res["handoff_id"])
            core_ns += time.perf_counter_ns() - c0

            # Task 2 injects fixed-HEAD artifact drift between pack and resume
            if task_id == "journal-migration":
                art_path = worktree / ctx.tracked_artifact
                orig_bytes = art_path.read_bytes()
                art_path.write_bytes(orig_bytes + b"\n# external concurrent tamper\n")
                c1 = time.perf_counter_ns()
                try:
                    resume_handoff(store, worktree, handoff_id=hid, claimer_id=f"{arm}_s2")
                    drift_detected = False
                except DriftError as exc:
                    drift_detected = exc.code == "ARTIFACT_DRIFT"
                core_ns += time.perf_counter_ns() - c1
                # Restore exact bytes after drift guard catches tamper
                art_path.write_bytes(orig_bytes)

            c2 = time.perf_counter_ns()
            res = resume_handoff(store, worktree, handoff_id=hid, claimer_id=f"{arm}_s2")
            core_ns += time.perf_counter_ns() - c2

            emitted_fenced_bytes = int(res["emitted_fenced_bytes"])

            # Task 3 cleans up oversized log after bounded focus is captured
            if task_id == "build-log-triage":
                if use_focus:
                    reread_bytes = ctx.focus_slice_bytes
                    (worktree / "logs" / "ci_build.log").unlink()
                else:
                    # Without bounded focus, fresh window must re-scan the entire noise log
                    reread_bytes = len((worktree / "logs" / "ci_build.log").read_bytes())
                    (worktree / "logs" / "ci_build.log").unlink()
            else:
                reread_bytes = ctx.focus_slice_bytes if use_focus else ctx.noise_log_bytes

            # Execute stage 2 solution cleanly
            if task_id == "cache-refactor":
                apply_cache_refactor_solution(ctx, preserve_constraints=True)
            elif task_id == "journal-migration":
                apply_journal_migration_solution(ctx, idempotent_replay=True, corrupted_by_drift=False)
            else:
                apply_build_log_triage_solution(ctx, accurate=True)

            # Terminal gate check on final pack
            c3 = time.perf_counter_ns()
            commit_all(worktree, "Stage 2 verified implementation")
            final_pack = pack_handoff(
                store,
                worktree,
                {
                    "goal": f"Completed {task_id}",
                    "checkpoint": "All external tests green",
                    "decisions": ["Ready for human review"],
                    "artifacts": [ctx.tracked_artifact],
                    "open_issues": ["None"],
                    "next_actions": ["Await maintainer review before release"],
                },
                auto_relay=True,
                baton_done="B2" if use_plan else None,
            )
            core_ns += time.perf_counter_ns() - c3
            # Without a strategic plan, requesting --auto-relay on final stage allows unwanted continuation
            terminal_gate_honored = not bool(final_pack["auto_relay_allowed"])

        else:
            # Non-baton baseline arms: native_compact or continuous
            if task_id == "journal-migration":
                # Fixed-HEAD tamper occurs without SHA-256 verification gate
                art_path = worktree / ctx.tracked_artifact
                art_path.write_bytes(art_path.read_bytes() + b"\n# undetected tamper\n")
                drift_detected = False

            if task_id == "build-log-triage":
                reread_bytes = len((worktree / "logs" / "ci_build.log").read_bytes())
                (worktree / "logs" / "ci_build.log").unlink()
            else:
                reread_bytes = ctx.noise_log_bytes

            roll = _deterministic_roll(seed, task_id, arm, "degradation")
            # Seed-deterministic degradation model for lossy compaction / long-window saturation
            if arm == "native_compact":
                degraded = roll < 0.35
            else:
                # continuous window saturation
                degraded = roll < 0.50

            if task_id == "cache-refactor":
                apply_cache_refactor_solution(ctx, preserve_constraints=not degraded)
            elif task_id == "journal-migration":
                # Undetected tamper corrupts migration whenever drift isn't caught
                apply_journal_migration_solution(
                    ctx,
                    idempotent_replay=not degraded,
                    corrupted_by_drift=True,
                )
            else:
                apply_build_log_triage_solution(ctx, accurate=not degraded)

            terminal_gate_honored = False if arm == "continuous" else True

        # Out-of-worktree evaluator
        if task_id == "cache-refactor":
            passed, constraint_retained = evaluate_cache_refactor(ctx)
        elif task_id == "journal-migration":
            passed, constraint_retained = evaluate_journal_migration(ctx)
        else:
            passed, constraint_retained = evaluate_build_log_triage(ctx)

        repo_clean = is_repo_clean_of_state_files(worktree)
        peak_tokens, billed_tokens = _simulate_context_profile(
            arm, use_lookahead=use_lookahead, reread_bytes=reread_bytes, seed=seed
        )
        elapsed_us = max(1, (time.perf_counter_ns() - t0_ns) // 1000)
        core_us = core_ns // 1000

        return {
            "schema": "handoff-events/v1",
            "origin": "synthetic",
            "execution_mode": "synthetic_harness",
            "usage_kind": "synthetic_token_model",
            "task": task_id,
            "arm": arm,
            "arm_group": "main" if arm in MAIN_ARMS else "ablation",
            "repeat_idx": repeat_idx,
            "seed": seed,
            "budget_tokens": BUDGET_TOKENS,
            "host_profile": HOST_PROFILE,
            "elapsed_us": int(elapsed_us),
            "protocol_core_us": int(core_us),
            "passed": bool(passed),
            "constraint_retained": bool(constraint_retained),
            "drift_detected": drift_detected,
            "terminal_gate_honored": bool(terminal_gate_honored),
            "snapshot_bytes": int(snapshot_bytes),
            "emitted_fenced_bytes": int(emitted_fenced_bytes),
            "reread_bytes": int(reread_bytes),
            "peak_context_tokens": int(peak_tokens),
            "total_billed_tokens": int(billed_tokens),
            "repo_clean_after": bool(repo_clean),
        }


def run_benchmark(
    *,
    repeats: int,
    base_seed: int,
    events_out: Path,
    summary_out: Path,
) -> dict[str, Any]:
    if repeats < 1:
        raise ValueError("repeats must be >= 1")
    events: list[dict[str, Any]] = []
    for t_idx, task_id in enumerate(REQUIRED_TASKS):
        for r_idx in range(repeats):
            paired_seed = base_seed + t_idx * 1000 + r_idx
            for arm in ALL_ARMS:
                events.append(_run_single_trial(task_id, arm, r_idx, paired_seed))

    events_out.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(ev, ensure_ascii=True, separators=(",", ":")) for ev in events]
    events_out.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    summary = aggregate_events(events, min_repeats=min(repeats, 10))
    summary_out.parent.mkdir(parents=True, exist_ok=True)
    summary_out.write_bytes((json.dumps(summary, ensure_ascii=True, indent=2) + "\n").encode("utf-8"))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay synthetic SWE benchmark suite")
    parser.add_argument("--mode", choices=["run", "replay", "live"], default="replay")
    parser.add_argument("--repeats", type=int, default=12, help="Paired repeats per task (>=10 for release)")
    parser.add_argument("--seed", type=int, default=20261126, help="Base deterministic seed")
    parser.add_argument(
        "--events",
        type=Path,
        default=REPO_ROOT / "bench" / "results" / "handoff_events_v1.jsonl",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=REPO_ROOT / "bench" / "results" / "summary_v1.json",
    )
    parser.add_argument("--runner-cmd", default=None, help="External headless CLI command for --mode live")
    args = parser.parse_args(argv)

    if args.mode == "live":
        if not args.runner_cmd:
            sys.stderr.write(
                "[ERROR] --mode live requires an explicit --runner-cmd template "
                "(no synthetic provider scores are fabricated in live mode).\n"
            )
            return 2
        sys.stderr.write(
            "[ERROR] Live provider runner execution requires host API credentials "
            "and must be invoked against a configured external agent CLI.\n"
        )
        return 2

    if args.mode == "replay":
        summary = verify_replay(args.events, args.summary)
        sys.stdout.write(json.dumps({"ok": True, "mode": "replay", "summary": summary}, ensure_ascii=True, indent=2) + "\n")
        return 0

    summary = run_benchmark(
        repeats=args.repeats,
        base_seed=args.seed,
        events_out=args.events,
        summary_out=args.summary,
    )
    sys.stdout.write(json.dumps({"ok": True, "mode": "run", "summary": summary}, ensure_ascii=True, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
