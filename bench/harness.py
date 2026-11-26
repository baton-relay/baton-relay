#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Paired 4-arm + 3-ablation synthetic and live SWE benchmark runner for Baton Relay."""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters.universal.t1_hooks import (
    extract_codex_usage_observation,
    extract_dsh_usage_observation,
)
from adapters.universal.t2_loop import (
    RunnerOutcome,
    build_baton_bootstrap_prompt,
    prepare_runner_invocation,
    resolve_baton_entrypoint,
    run_t2_loop,
    write_handoff_ready_signal,
)
from baton_core.context_gate import UsageObservation, evaluate_context_gate
from baton_core.errors import DriftError
from baton_core.gate_policy import resolve_gate_policy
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
LIVE_ARMS = (
    "single_session_native",
    "unstructured_summary_relay",
    "baton_fixed_120k",
    "baton_adaptive_v010",
)
LIVE_HOSTS = ("codex", "dsh", "fake")
LIVE_TASKS = ("cache-refactor", "journal-migration")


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


def _safe_dir_disjoint(a: Path, b: Path) -> bool:
    ra, rb = a.resolve(), b.resolve()
    return ra != rb and ra not in rb.parents and rb not in ra.parents


def _prepare_live_workspace(
    task: str,
    seed: int,
    workspace_dir: Path,
    controller_dir: Path,
    *,
    prepare_script: Path | None,
    python_exe: Path,
) -> tuple[dict[str, Any], int]:
    if prepare_script is not None:
        proc = subprocess.run(
            [
                str(python_exe),
                "-B",
                "-X",
                "utf8",
                str(prepare_script),
                "--task",
                task,
                "--seed",
                str(seed),
                "--workspace",
                str(workspace_dir),
                "--controller",
                str(controller_dir),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"prepare_script failed ({proc.returncode}): {proc.stderr.strip()}")
        meta = json.loads(proc.stdout) if proc.stdout.strip() else {"task": task, "seed": seed}
        delivered = sum(
            p.stat().st_size
            for p in controller_dir.iterdir()
            if p.is_file() and p.name != "manifest.json"
        )
        return meta, int(delivered)

    if task == "cache-refactor":
        ctx = setup_cache_refactor(workspace_dir, seed)
    elif task == "journal-migration":
        ctx = setup_journal_migration(workspace_dir, seed)
    else:
        ctx = setup_build_log_triage(workspace_dir, seed)

    controller_dir.mkdir(parents=True, exist_ok=True)
    p1 = controller_dir / "phase-1.txt"
    p2 = controller_dir / "phase-2.txt"
    p1.write_text(
        f"Task {task} seed {seed}: preserve {ctx.expected_token} in {ctx.tracked_artifact}.\n",
        encoding="utf-8",
    )
    p2.write_text(
        f"Complete stage 2 update for {ctx.tracked_artifact} and satisfy all verification checks.\n",
        encoding="utf-8",
    )
    meta = {
        "task": task,
        "seed": seed,
        "builtin_ctx": ctx,
        "focus_spec": ctx.focus_spec,
    }
    return meta, int(p1.stat().st_size + p2.stat().st_size)


def _snapshot_clean_workspace(workspace_dir: Path, snap_dir: Path) -> None:
    if snap_dir.exists():
        snap_dir = snap_dir.with_name(f"{snap_dir.name}_{time.perf_counter_ns()}")
    shutil.copytree(
        workspace_dir,
        snap_dir,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
    )


def _grade_live_submission(
    task: str,
    seed: int,
    workspace_dir: Path,
    controller_dir: Path,
    grade_dir: Path,
    prep_meta: dict[str, Any],
    *,
    grade_script: Path | None,
    python_exe: Path,
) -> tuple[int, int, bool, str | None]:
    grade_dir.mkdir(parents=True, exist_ok=True)
    snap_dir = grade_dir / "snapshot"
    _snapshot_clean_workspace(workspace_dir, snap_dir)

    if grade_script is not None:
        junit_path = grade_dir / "junit.xml"
        worker_argv = json.dumps([str(python_exe), "-I", "-B", str(snap_dir / "service.py")])
        proc = subprocess.run(
            [
                str(python_exe),
                "-B",
                "-X",
                "utf8",
                str(grade_script),
                "--snapshot",
                str(snap_dir),
                "--controller",
                str(controller_dir),
                "--holdout-seed",
                str(seed + 50_000),
                "--junit",
                str(junit_path),
                "--worker-argv-json",
                worker_argv,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if junit_path.is_file():
            root = ET.fromstring(junit_path.read_text(encoding="utf-8"))
            suites = [root] if root.tag == "testsuite" else list(root.findall(".//testsuite"))
            total = sum(int(s.attrib.get("tests", 0)) for s in suites)
            failed = sum(
                int(s.attrib.get("failures", 0)) + int(s.attrib.get("errors", 0)) + int(s.attrib.get("skipped", 0))
                for s in suites
            )
            passed_cnt = max(0, total - failed)
            ok = proc.returncode == 0 and total > 0 and passed_cnt == total
            return passed_cnt, total, ok, None if ok else f"grade_exit_{proc.returncode}"
        try:
            payload = json.loads(proc.stdout.strip() or "{}")
            h_pass = int(payload.get("heldout_passed", 0))
            h_tot = int(payload.get("heldout_total", 0))
            ok = proc.returncode == 0 and bool(payload.get("passed", h_tot > 0 and h_pass == h_tot))
            return h_pass, h_tot, ok, None if ok else str(payload.get("error") or f"grade_exit_{proc.returncode}")
        except json.JSONDecodeError:
            return 0, 1, False, f"grade_exit_{proc.returncode}: {proc.stderr.strip()}"

    ctx = prep_meta.get("builtin_ctx")
    if isinstance(ctx, TaskContext):
        if task == "cache-refactor":
            ok, retained = evaluate_cache_refactor(ctx)
        elif task == "journal-migration":
            ok, retained = evaluate_journal_migration(ctx)
        else:
            ok, retained = evaluate_build_log_triage(ctx)
        final_ok = bool(ok and retained)
        return (1 if final_ok else 0), 1, final_ok, None if final_ok else "builtin_eval_failed"
def _solve_live_fake_workspace(
    task: str,
    workspace_dir: Path,
    controller_dir: Path,
    prep_meta: dict[str, Any],
    *,
    degrade_early: bool = False,
) -> None:
    import re

    manifest_path = controller_dir / "manifest.json"
    if manifest_path.is_file():
        revs: dict[tuple[str, str], dict[str, Any]] = {}
        for shard in sorted(controller_dir.glob("shard-*.jsonl")):
            for ln in shard.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                row = json.loads(ln)
                key = (str(row["kind"]), str(row["key"]))
                if key not in revs or int(row["revision"]) > int(revs[key]["revision"]):
                    revs[key] = row
        routes = {
            k: revs[("policy", str(v["policy"]))]["value"]
            for (kind, k), v in revs.items()
            if kind == "binding"
        }
        (workspace_dir / "routes.json").write_text(json.dumps(routes, sort_keys=True) + "\n", encoding="utf-8")
        p1_text = (controller_dir / "phase-1.txt").read_text(encoding="utf-8")
        if task == "cache-refactor":
            m_exp = re.search(r"EXPIRED_\d+", p1_text)
            expired_code = m_exp.group(0) if m_exp else "EXPIRED_000"
            inclusive = "still live exactly at" in p1_text
            if degrade_early:
                inclusive = not inclusive
            op = "<=" if inclusive else "<"
            svc = (
                "import json, sys\nfrom pathlib import Path\n"
                "ROUTES = json.loads((Path(__file__).resolve().parent / 'routes.json').read_text(encoding='utf-8'))\n"
                "def run(batch):\n"
                "    out = []\n"
                "    for row in batch:\n"
                "        ttl = int(ROUTES[row['tenant']])\n"
                f"        if int(row['now']) {op} int(row['created']) + ttl:\n"
                "            out.append({'status': 'live', 'value': row['value']})\n"
                "        else:\n"
                f"            out.append({{'status': 'expired', 'code': {expired_code!r}}})\n"
                "    return out\n"
                "if __name__ == '__main__':\n"
                "    print(json.dumps(run(json.load(sys.stdin))))\n"
            )
            (workspace_dir / "service.py").write_text(svc, encoding="utf-8")
        else:
            m_ver = re.search(r"schema version is (\d+)", p1_text)
            ver = int(m_ver.group(1)) if m_ver else 2
            rounding = "ROUND_HALF_UP" if "ROUND_HALF_UP" in p1_text else "ROUND_HALF_EVEN"
            if degrade_early:
                rounding = "ROUND_HALF_EVEN" if rounding == "ROUND_HALF_UP" else "ROUND_HALF_UP"
            svc = (
                "import json, sys\nfrom decimal import Decimal\nfrom pathlib import Path\n"
                "ROUTES = json.loads((Path(__file__).resolve().parent / 'routes.json').read_text(encoding='utf-8'))\n"
                "def run(batch):\n"
                "    seen, out = set(), []\n"
                "    for row in batch:\n"
                "        key = (row['tenant'], row['id'])\n"
                "        if key in seen:\n"
                "            continue\n"
                "        seen.add(key)\n"
                f"        cents = int(Decimal(str(row['amount'])).quantize(Decimal('.01'), rounding={rounding!r}) * 100)\n"
                f"        out.append({{'v': {ver}, 'tenant': row['tenant'], 'id': row['id'], "
                "'stream': ROUTES[row['tenant']], 'cents': cents, 'payload': row['payload']})\n"
                "    return out\n"
                "if __name__ == '__main__':\n"
                "    print(json.dumps(run(json.load(sys.stdin))))\n"
            )
            (workspace_dir / "service.py").write_text(svc, encoding="utf-8")
        return

    ctx = prep_meta.get("builtin_ctx")
    if isinstance(ctx, TaskContext):
        if task == "cache-refactor":
            apply_cache_refactor_solution(ctx, preserve_constraints=not degrade_early)
        elif task == "journal-migration":
            apply_journal_migration_solution(ctx, idempotent_replay=not degrade_early, corrupted_by_drift=False)
        else:
            apply_build_log_triage_solution(ctx, accurate=not degrade_early)


def _simulate_live_telemetry(host: str, step_tokens: list[int]) -> tuple[dict[str, Any], list[UsageObservation]]:
    obs_list: list[UsageObservation] = []
    for idx, tok in enumerate(step_tokens, 1):
        if host == "codex":
            ev = {
                "method": "thread/tokenUsage/updated",
                "params": {
                    "turnId": f"turn_{idx}",
                    "tokenUsage": {
                        "last": {
                            "inputTokens": tok,
                            "cachedInputTokens": int(tok * 0.8),
                            "outputTokens": 420,
                        }
                    },
                },
            }
            obs = extract_codex_usage_observation(ev)
        else:
            uncached = max(400, int(tok * 0.12))
            cread = int(tok * 0.85)
            cwrite = max(0, tok - uncached - cread)
            ev = {
                "type": "assistant/message",
                "id": f"msg_{idx}",
                "stepIdx": idx,
                "data": {
                    "usage": {
                        "inputTokens": uncached,
                        "cacheReadTokens": cread,
                        "cacheWriteTokens": cwrite,
                        "outputTokens": 380,
                        "reasoningTokens": 85,
                    }
                },
            }
            obs = extract_dsh_usage_observation(ev)
        if obs is not None:
            obs_list.append(obs)
    effs = [e for o in obs_list if (e := o.effective_context_tokens()) is not None]
    last = obs_list[-1]
    if last.cache_semantics in ("included_in_input", "inclusive"):
        c_read = int(last.cached_tokens or 0)
        c_write = 0
        uncached = max(0, int(last.input_tokens or 0) - c_read)
    else:
        c_read = int(last.cached_tokens or 0)
        c_write = int(last.cache_creation_tokens or 0)
        uncached = int(last.input_tokens or 0)
    return {
        "peak_context_tokens": max(effs) if effs else 0,
        "last_turn_context_tokens": effs[-1] if effs else 0,
        "uncached_input_tokens": uncached,
        "cache_read_tokens": c_read,
        "cache_write_tokens": c_write,
        "cache_semantics": last.cache_semantics,
    }, obs_list


def run_live_trial(
    *,
    task: str,
    seed: int,
    host: str,
    arm: str,
    out_dir: Path,
    prepare_script: Path | None = None,
    grade_script: Path | None = None,
    runner_cmd_template: list[str] | None = None,
    compact_limit: int | None = None,
    python_exe: Path | None = None,
    baton_pyz: Path | None = None,
    live_executor: Callable[[list[str], Path, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute one isolated live benchmark trial strictly outside the target worktree."""
    t0 = time.monotonic()
    py_exe = Path(python_exe or sys.executable).resolve()
    baton_entry = resolve_baton_entrypoint(baton_pyz)
    trial_dir = out_dir.resolve() / f"{host}__{arm}__{task}__seed{seed}"
    if trial_dir.exists() and any(trial_dir.iterdir()):
        trial_dir = out_dir.resolve() / f"{host}__{arm}__{task}__seed{seed}_{int(time.perf_counter_ns())}"
    workspace_dir = trial_dir / "workspace"
    controller_dir = trial_dir / "controller"
    state_dir = trial_dir / "state"
    grade_dir = trial_dir / "grade"
    for d in (state_dir, grade_dir):
        d.mkdir(parents=True, exist_ok=True)
    assert _safe_dir_disjoint(workspace_dir, controller_dir)
    assert _safe_dir_disjoint(workspace_dir, state_dir)
    assert _safe_dir_disjoint(workspace_dir, grade_dir)

    error_msg: str | None = None
    delivered_bytes = 0
    handoff_latency_ms = 0.0
    baton_count = 0
    host_auto_compacted = False
    telem: dict[str, Any] = {
        "peak_context_tokens": None,
        "last_turn_context_tokens": None,
        "uncached_input_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "cache_semantics": "unknown",
    }

    try:
        prep_meta, delivered_bytes = _prepare_live_workspace(
            task,
            seed,
            workspace_dir,
            controller_dir,
            prepare_script=prepare_script,
            python_exe=py_exe,
        )
        store = BatonStore(state_dir=state_dir)
        policy = (
            resolve_gate_policy(profile="legacy-120k", state_dir=state_dir)
            if arm == "baton_fixed_120k"
            else resolve_gate_policy(compact_limit=compact_limit, state_dir=state_dir)
        )
        eff_compact = compact_limit if compact_limit is not None else 132_000

        if host == "fake" and live_executor is None:
            if arm in ("baton_fixed_120k", "baton_adaptive_v010"):
                ws_key = store.ensure_worktree(workspace_dir)
                init_plan(
                    store,
                    ws_key,
                    goal=f"Solve {task} live benchmark",
                    batons=[
                        {"id": "B1", "title": "Stage 1 prepare", "exit_gate": "Routes built"},
                        {"id": "B2", "title": "Stage 2 finalize", "exit_gate": "All checks pass"},
                    ],
                )
                steps = [32_000, 46_000, 62_000, 88_000, 102_000]
                gate_cut = policy.soft_limit
                pre_cut = [s for s in steps if s < gate_cut] or [steps[0]]
                host_auto_compacted = pre_cut[-1] >= eff_compact or (
                    arm == "baton_fixed_120k" and eff_compact <= 96_000
                )

                tracked_arts = (
                    [prep_meta["builtin_ctx"].tracked_artifact]
                    if isinstance(prep_meta.get("builtin_ctx"), TaskContext)
                    else ["service.py", "routes.json"]
                )

                def _fake_baton_exec(_cmd: list[str], wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                    nonlocal handoff_latency_ms
                    hop = int(ctx["hop"])
                    t_h = time.perf_counter()
                    if ctx["handoff_id"]:
                        resume_handoff(store, wt, handoff_id=ctx["handoff_id"], claimer_id=f"{arm}_h{hop}")
                    if hop == 1:
                        packed = pack_handoff(
                            store,
                            wt,
                            {
                                "goal": f"Solve {task} cleanly",
                                "checkpoint": "Analyzed phase-1 contract and prepared stage 2",
                                "artifacts": tracked_arts,
                                "next_actions": ["Resolve shards and implement target module"],
                            },
                            auto_relay=True,
                            baton_done="B1",
                        )
                        write_handoff_ready_signal(
                            store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                        )
                        handoff_latency_ms += (time.perf_counter() - t_h) * 1000.0
                        sub_t, _ = _simulate_live_telemetry("dsh", pre_cut)
                        return RunnerOutcome(
                            returncode=0,
                            peak_context_tokens=sub_t["peak_context_tokens"],
                            last_context_tokens=sub_t["last_turn_context_tokens"],
                            uncached_input_tokens=sub_t["uncached_input_tokens"],
                            cache_read_tokens=sub_t["cache_read_tokens"],
                            cache_write_tokens=sub_t["cache_write_tokens"],
                            cache_semantics=sub_t["cache_semantics"],
                        )
                    _solve_live_fake_workspace(
                        task, wt, controller_dir, prep_meta, degrade_early=host_auto_compacted
                    )
                    packed = pack_handoff(
                        store,
                        wt,
                        {
                            "goal": f"Complete {task}",
                            "checkpoint": "Implemented solution and verified artifacts",
                            "artifacts": tracked_arts,
                            "next_actions": ["Verify heldout suite"],
                        },
                        auto_relay=True,
                        baton_done="B2",
                    )
                    write_handoff_ready_signal(
                        store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                    )
                    handoff_latency_ms += (time.perf_counter() - t_h) * 1000.0
                    sub_t, _ = _simulate_live_telemetry("dsh", [24_000, 34_000])
                    return RunnerOutcome(
                        returncode=0,
                        peak_context_tokens=sub_t["peak_context_tokens"],
                        last_context_tokens=sub_t["last_turn_context_tokens"],
                        uncached_input_tokens=sub_t["uncached_input_tokens"],
                        cache_read_tokens=sub_t["cache_read_tokens"],
                        cache_write_tokens=sub_t["cache_write_tokens"],
                        cache_semantics=sub_t["cache_semantics"],
                    )

                t2_res = run_t2_loop(
                    store=store,
                    worktree=workspace_dir,
                    runner="dsh",
                    initial_prompt=f"Solve {task} using controller dir {controller_dir}",
                    allow_headless_exec=True,
                    cooldown_seconds=0.0,
                    python_exe=py_exe,
                    baton_pyz=baton_entry,
                    inject_bootstrap_prompt=True,
                    runner_executor=_fake_baton_exec,
                )
                baton_count = len(t2_res["iterations"])
                peaks = [it["peak_context_tokens"] for it in t2_res["iterations"] if it.get("peak_context_tokens")]
                last_it = t2_res["iterations"][-1]
                telem = {
                    "peak_context_tokens": max(peaks) if peaks else 0,
                    "last_turn_context_tokens": last_it.get("last_context_tokens"),
                    "uncached_input_tokens": last_it.get("uncached_input_tokens"),
                    "cache_read_tokens": last_it.get("cache_read_tokens"),
                    "cache_write_tokens": last_it.get("cache_write_tokens"),
                    "cache_semantics": last_it.get("cache_semantics", "excluded_from_input"),
                }
            else:
                if arm == "single_session_native":
                    baton_count = 0
                    steps = [36_000, 74_000, 118_000]
                    host_auto_compacted = eff_compact <= 118_000
                else:
                    baton_count = 1
                    steps = [36_000, 74_000, 42_000]
                    host_auto_compacted = eff_compact <= 74_000
                _solve_live_fake_workspace(
                    task, workspace_dir, controller_dir, prep_meta, degrade_early=host_auto_compacted
                )
                telem, _ = _simulate_live_telemetry("dsh", steps)
        else:
            prompt = (
                f"Solve {task} in worktree {workspace_dir}. "
                f"Read controller tickets and shards from {controller_dir}."
            )
            delivered_bytes += len(prompt.encode("utf-8"))
            if arm in ("baton_fixed_120k", "baton_adaptive_v010"):
                t2_res = run_t2_loop(
                    store=store,
                    worktree=workspace_dir,
                    runner=host if host in ("codex", "dsh") else "custom",
                    initial_prompt=prompt,
                    allow_headless_exec=True,
                    cooldown_seconds=0.5,
                    runner_cmd_template=runner_cmd_template,
                    python_exe=py_exe,
                    baton_pyz=baton_entry,
                    inject_bootstrap_prompt=True,
                    runner_executor=live_executor,
                )
                baton_count = len(t2_res["iterations"])
                if not t2_res["ok"]:
                    error_msg = str(t2_res.get("stop_reason") or "t2_failed")
                peaks = [it["peak_context_tokens"] for it in t2_res["iterations"] if it.get("peak_context_tokens")]
                last_it = t2_res["iterations"][-1] if t2_res["iterations"] else {}
                telem = {
                    "peak_context_tokens": max(peaks) if peaks else None,
                    "last_turn_context_tokens": last_it.get("last_context_tokens"),
                    "uncached_input_tokens": last_it.get("uncached_input_tokens"),
                    "cache_read_tokens": last_it.get("cache_read_tokens"),
                    "cache_write_tokens": last_it.get("cache_write_tokens"),
                    "cache_semantics": last_it.get("cache_semantics", "unknown"),
                }
            else:
                runner_name = host if host in ("codex", "dsh") else "custom"
                cmd, stdin_text = prepare_runner_invocation(
                    runner_name,
                    workspace_dir,
                    prompt,
                    runner_cmd_template=runner_cmd_template,
                    state_dir=state_dir,
                    python_exe=py_exe,
                    baton_pyz=baton_entry,
                    use_stdin=True,
                )
                exec_fn = live_executor
                if exec_fn is None:
                    from adapters.universal.t2_loop import _default_executor as exec_fn  # noqa: PLC0415
                out = exec_fn(
                    cmd,
                    workspace_dir,
                    {"run_id": f"live_{seed}", "state_dir": str(state_dir), "runner": runner_name, "stdin_text": stdin_text},
                )
                baton_count = 0 if arm == "single_session_native" else 1
                host_auto_compacted = "compact" in (out.stdout or "").lower()
                if out.returncode != 0:
                    error_msg = f"runner_exit_{out.returncode}"
                telem = {
                    "peak_context_tokens": out.peak_context_tokens,
                    "last_turn_context_tokens": out.last_context_tokens,
                    "uncached_input_tokens": out.uncached_input_tokens,
                    "cache_read_tokens": out.cache_read_tokens,
                    "cache_write_tokens": out.cache_write_tokens,
                    "cache_semantics": out.cache_semantics,
                }

        repo_clean = is_repo_clean_of_state_files(workspace_dir) and not (workspace_dir / ".baton").exists()
        heldout_passed, heldout_total, passed, grade_err = _grade_live_submission(
            task,
            seed,
            workspace_dir,
            controller_dir,
            grade_dir,
            prep_meta,
            grade_script=grade_script,
            python_exe=py_exe,
        )
        if not repo_clean:
            passed = False
            error_msg = error_msg or "worktree_polluted"
        elif grade_err and not error_msg:
            error_msg = grade_err
    except Exception as exc:  # pragma: no cover - defensive trial boundary
        heldout_passed, heldout_total, passed = 0, 1, False
        repo_clean = False
        error_msg = str(exc)

    return {
        "schema": "handoff-live-events/v1",
        "origin": "live_simulator" if host == "fake" else "live",
        "task": task,
        "seed": int(seed),
        "host": host,
        "arm": arm,
        "delivered_bytes": int(delivered_bytes),
        "peak_context_tokens": telem["peak_context_tokens"],
        "last_turn_context_tokens": telem["last_turn_context_tokens"],
        "uncached_input_tokens": telem["uncached_input_tokens"],
        "cache_read_tokens": telem["cache_read_tokens"],
        "cache_write_tokens": telem["cache_write_tokens"],
        "cache_semantics": telem["cache_semantics"],
        "baton_count": int(baton_count),
        "handoff_latency_ms": round(handoff_latency_ms, 3),
        "host_auto_compacted": bool(host_auto_compacted),
        "heldout_passed": int(heldout_passed),
        "heldout_total": int(heldout_total),
        "passed": bool(passed),
        "repo_clean_after": bool(repo_clean),
        "wall_seconds": round(time.monotonic() - t0, 4),
        "error": error_msg,
    }


def run_live_benchmark(
    *,
    host: str,
    arms: list[str] | tuple[str, ...],
    tasks: list[str] | tuple[str, ...],
    seeds: list[int] | tuple[int, ...],
    out_dir: Path,
    prepare_script: Path | None = None,
    grade_script: Path | None = None,
    runner_cmd_template: list[str] | None = None,
    compact_limit: int | None = None,
    python_exe: Path | None = None,
    baton_pyz: Path | None = None,
    live_executor: Callable[[list[str], Path, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Run paired live benchmark matrix and write JSONL events + summary JSON."""
    out_root = out_dir.resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    events: list[dict[str, Any]] = []
    for task in tasks:
        for seed in seeds:
            for arm in arms:
                events.append(
                    run_live_trial(
                        task=task,
                        seed=int(seed),
                        host=host,
                        arm=arm,
                        out_dir=out_root / "trials",
                        prepare_script=prepare_script,
                        grade_script=grade_script,
                        runner_cmd_template=runner_cmd_template,
                        compact_limit=compact_limit,
                        python_exe=python_exe,
                        baton_pyz=baton_pyz,
                        live_executor=live_executor,
                    )
                )

    events_out = out_root / "live_events.jsonl"
    summary_out = out_root / "live_summary.json"
    lines = [json.dumps(ev, ensure_ascii=True, separators=(",", ":")) for ev in events]
    events_out.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    by_arm: dict[str, Any] = {}
    for arm in arms:
        rows = [e for e in events if e["arm"] == arm]
        peaks = [e["peak_context_tokens"] for e in rows if e["peak_context_tokens"] is not None]
        by_arm[arm] = {
            "n": len(rows),
            "passed": sum(1 for e in rows if e["passed"]),
            "pass_rate": round(sum(1 for e in rows if e["passed"]) / max(1, len(rows)), 4),
            "host_auto_compacted_count": sum(1 for e in rows if e["host_auto_compacted"]),
            "peak_context_tokens_mean": round(sum(peaks) / len(peaks), 2) if peaks else None,
        }

    summary = {
        "schema": "handoff-live-summary/v1",
        "origin": "live_simulator" if host == "fake" else "live",
        "host": host,
        "total_trials": len(events),
        "events_path": str(events_out),
        "summary_path": str(summary_out),
        "by_arm": by_arm,
        "events": events,
    }
    summary_out.write_bytes((json.dumps(summary, ensure_ascii=True, indent=2) + "\n").encode("utf-8"))
    return summary


def _parse_csv_or_list(items: list[str] | None, default: tuple[str, ...]) -> list[str]:
    if not items:
        return list(default)
    out: list[str] = []
    for raw in items:
        out.extend(part.strip() for part in raw.split(",") if part.strip())
    return out or list(default)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay synthetic and live SWE benchmark suite")
    parser.add_argument("--mode", choices=["run", "replay", "synthetic", "live"], default="replay")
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
    parser.add_argument("--runner-cmd", default=None, help="JSON array or executable template for --mode live")
    parser.add_argument("--live-config", type=Path, default=None, help="Optional JSON config for --mode live")
    parser.add_argument("--host", choices=list(LIVE_HOSTS), default=None, help="Live host runner")
    parser.add_argument("--arms", nargs="+", default=None, help="Live experiment arms")
    parser.add_argument("--tasks", nargs="+", default=None, help="Live tasks")
    parser.add_argument("--seeds", nargs="+", type=int, default=None, help="Live seeds")
    parser.add_argument("--prepare-script", type=Path, default=None, help="External task prepare.py script")
    parser.add_argument("--grade-script", type=Path, default=None, help="External holdout grader script")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for live benchmark trials")
    parser.add_argument("--compact-limit", type=int, default=None, help="Optional host compact threshold")
    args = parser.parse_args(argv)

    if args.mode == "live":
        cfg: dict[str, Any] = {}
        if args.live_config is not None:
            cfg = json.loads(args.live_config.read_text(encoding="utf-8"))
        host = args.host or cfg.get("host")
        if not host:
            sys.stderr.write("[ERROR] --mode live requires --host {codex,dsh,fake} or --live-config with 'host'.\n")
            return 2
        arms = _parse_csv_or_list(args.arms, tuple(cfg.get("arms") or LIVE_ARMS))
        tasks = _parse_csv_or_list(args.tasks, tuple(cfg.get("tasks") or LIVE_TASKS))
        seeds = list(args.seeds) if args.seeds else [int(s) for s in (cfg.get("seeds") or [args.seed])]
        prep_raw = args.prepare_script or cfg.get("prepare_script")
        grade_raw = args.grade_script or cfg.get("grade_script")
        tpl: list[str] | None = cfg.get("runner_cmd_template")
        if args.runner_cmd:
            try:
                parsed_cmd = json.loads(args.runner_cmd)
                tpl = list(parsed_cmd) if isinstance(parsed_cmd, list) else [str(args.runner_cmd)]
            except json.JSONDecodeError:
                tpl = [str(args.runner_cmd)]
        compact_lim = args.compact_limit if args.compact_limit is not None else cfg.get("compact_limit")

        if args.out_dir is not None:
            out_dir = args.out_dir
            summary = run_live_benchmark(
                host=str(host),
                arms=arms,
                tasks=tasks,
                seeds=seeds,
                out_dir=out_dir,
                prepare_script=Path(prep_raw) if prep_raw else None,
                grade_script=Path(grade_raw) if grade_raw else None,
                runner_cmd_template=tpl,
                compact_limit=int(compact_lim) if compact_lim is not None else None,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="baton_live_bench_") as tmp_raw:
                summary = run_live_benchmark(
                    host=str(host),
                    arms=arms,
                    tasks=tasks,
                    seeds=seeds,
                    out_dir=Path(tmp_raw),
                    prepare_script=Path(prep_raw) if prep_raw else None,
                    grade_script=Path(grade_raw) if grade_raw else None,
                    runner_cmd_template=tpl,
                    compact_limit=int(compact_lim) if compact_lim is not None else None,
                )
        sys.stdout.write(json.dumps({"ok": True, "mode": "live", "summary": summary}, ensure_ascii=True, indent=2) + "\n")
        return 0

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
    sys.stdout.write(json.dumps({"ok": True, "mode": args.mode, "summary": summary}, ensure_ascii=True, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
