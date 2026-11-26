# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Explicit T2 outer headless CLI loop runner with strict four-domain and budget guards."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


def _ensure_core_path() -> None:
    try:
        import baton_core  # noqa: F401
        return
    except ImportError:
        pass
    repo_root = Path(__file__).resolve().parents[2]
    for cand in (
        repo_root / "src",
        repo_root / "scripts" / "baton.pyz",
        repo_root / "dist" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts",
    ):
        if (cand.is_dir() and (cand / "baton_core").is_dir()) or (cand.is_file() and cand.suffix == ".pyz"):
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return


_ensure_core_path()

from baton_core.constants import EXIT_ERROR, EXIT_OK
from baton_core.errors import BatonError, LeaseConflictError, ValidationError
from baton_core.storage import BatonStore, utc_now_iso

_SAFE_HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,64}$")

RUNNER_TEMPLATES: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "-p", "{prompt}"),
    "gemini": ("gemini", "-p", "{prompt}"),
    "codex": ("codex", "exec", "-C", "{worktree}", "{prompt}"),
}


@dataclass(frozen=True)
class RunnerOutcome:
    """Normalized execution result from a single headless runner invocation."""

    returncode: int
    cost_usd: float = 0.0
    cancelled: bool = False
    stdout: str = ""
    stderr: str = ""


def build_runner_command(runner: str, worktree: Path, prompt: str) -> list[str]:
    """Build fixed argument vector for an authorized headless runner (no shell)."""
    if runner not in RUNNER_TEMPLATES:
        raise ValidationError("UNSUPPORTED_RUNNER", f"Unsupported T2 runner: {runner!r}")
    resolved_wt = str(worktree.resolve())
    return [
        part.replace("{worktree}", resolved_wt).replace("{prompt}", prompt)
        for part in RUNNER_TEMPLATES[runner]
    ]


def _build_continuation_prompt(handoff_id: str) -> str:
    if not _SAFE_HANDOFF_ID_RE.match(handoff_id):
        raise ValidationError("INVALID_HANDOFF_ID", f"Unsafe handoff_id in signal: {handoff_id!r}")
    return (
        f"Resume Baton Relay handoff {handoff_id}. "
        f"Verify and claim it with baton resume --id {handoff_id}, execute the verified next actions, "
        "and pack a successor snapshot before exiting if additional work remains."
    )


def signal_file_path(state_dir: Path, workspace_key: str) -> Path:
    """Return user-local T2 readiness signal path strictly outside any target repository."""
    return state_dir.resolve() / "signals" / workspace_key / ".handoff_ready.json"


def write_handoff_ready_signal(
    state_dir: Path,
    workspace_key: str,
    *,
    run_id: str,
    handoff_id: str,
    signal_id: str | None = None,
    cost_usd: float = 0.0,
    cancelled: bool = False,
) -> Path:
    """Atomically persist .handoff_ready.json inside user-local state_dir."""
    target = signal_file_path(state_dir, workspace_key)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "baton-signal/v1",
        "signal_id": signal_id or f"sig_{secrets.token_hex(8)}",
        "run_id": run_id,
        "workspace_key": workspace_key,
        "handoff_id": handoff_id,
        "cost_usd": float(cost_usd),
        "cancelled": bool(cancelled),
        "created_at": utc_now_iso(),
    }
    raw = (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    tmp = target.parent / f".{target.name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        os.close(fd)
    os.replace(str(tmp), str(target))
    return target


def _default_executor(cmd: list[str], worktree: Path, ctx: dict[str, Any]) -> RunnerOutcome:
    env = dict(os.environ)
    run_id = str(ctx.get("run_id") or "").strip()
    state_dir = str(ctx.get("state_dir") or "").strip()
    if run_id:
        env["BATON_T2_RUN_ID"] = run_id
    if state_dir:
        env["BATON_STATE_DIR"] = state_dir
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(worktree),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            check=False,
        )
        return RunnerOutcome(
            returncode=int(proc.returncode),
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )
    except KeyboardInterrupt:
        return RunnerOutcome(returncode=130, cancelled=True)


def _coerce_outcome(raw: Any) -> RunnerOutcome:
    if isinstance(raw, RunnerOutcome):
        return raw
    if isinstance(raw, subprocess.CompletedProcess):
        return RunnerOutcome(
            returncode=int(raw.returncode),
            stdout=str(raw.stdout or ""),
            stderr=str(raw.stderr or ""),
        )
    if isinstance(raw, dict):
        return RunnerOutcome(
            returncode=int(raw.get("returncode", 0)),
            cost_usd=float(raw.get("cost_usd", 0.0)),
            cancelled=bool(raw.get("cancelled", False)),
            stdout=str(raw.get("stdout", "")),
            stderr=str(raw.get("stderr", "")),
        )
    raise ValidationError("INVALID_RUNNER_OUTCOME", "Runner executor returned unsupported outcome type.")


def run_t2_loop(
    *,
    store: BatonStore,
    worktree: Path,
    runner: str,
    initial_prompt: str,
    allow_headless_exec: bool = False,
    authorized_runners: set[str] | frozenset[str] | None = None,
    enabled_drivers: list[str] | None = None,
    max_batons: int = 5,
    max_cost_usd: float = 5.0,
    cooldown_seconds: float = 2.0,
    dry_run: bool = False,
    runner_executor: Callable[[list[str], Path, dict[str, Any]], Any] | None = None,
    clock: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run guarded outer T2 headless continuation loop with zero target-repo pollution."""
    if runner not in RUNNER_TEMPLATES:
        raise ValidationError("UNSUPPORTED_RUNNER", f"Unsupported T2 runner: {runner!r}")
    if max_batons < 1:
        raise ValidationError("INVALID_MAX_BATONS", "max_batons must be >= 1.")
    if max_cost_usd <= 0.0:
        raise ValidationError("INVALID_BUDGET", "max_cost_usd must be > 0.")
    if cooldown_seconds < 0.0:
        raise ValidationError("INVALID_COOLDOWN", "cooldown_seconds must be >= 0.")

    authorized = bool(allow_headless_exec) or (authorized_runners is not None and runner in authorized_runners)
    if not authorized:
        raise LeaseConflictError(
            "HEADLESS_EXEC_NOT_AUTHORIZED",
            "T2 headless execution requires explicit --allow-headless-exec or authorized runner configuration.",
        )

    resolved_wt = worktree.resolve()
    ws_key = store.ensure_worktree(resolved_wt)
    active_run_id = run_id or f"run_{secrets.token_hex(8)}"
    trusted = list(enabled_drivers) if enabled_drivers is not None else ["t2"]

    store.bind_session_driver(
        workspace_key=ws_key,
        host_namespace=f"t2:{runner}",
        host_profile="headless",
        host_session_id=active_run_id,
        enabled_drivers=trusted,
        requested_driver="t2",
    )

    probe_lease = store.acquire_lease(workspace_key=ws_key, driver="t2", now_epoch=float(clock()))
    store.release_lease(probe_lease, clear_pending=True)

    sig_path = signal_file_path(store.state_dir, ws_key)
    first_cmd = build_runner_command(runner, resolved_wt, initial_prompt)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "run_id": active_run_id,
            "workspace_key": ws_key,
            "runner": runner,
            "planned_command": first_cmd,
            "signal_path": str(sig_path),
            "iterations": [],
            "total_cost_usd": 0.0,
            "stop_reason": "dry_run",
            "refused_restart": False,
        }

    executor = runner_executor or _default_executor
    seen_signal_ids: set[str] = set()
    iterations: list[dict[str, Any]] = []
    total_cost_usd = 0.0
    current_prompt = initial_prompt
    pending_handoff_id: str | None = None
    stop_reason = "completed"
    clean_stop_reasons = frozenset({"auto_relay_disallowed", "max_batons_reached"})

    while True:
        hop = len(iterations) + 1
        cmd = build_runner_command(runner, resolved_wt, current_prompt)
        ctx = {
            "run_id": active_run_id,
            "state_dir": str(store.state_dir),
            "workspace_key": ws_key,
            "runner": runner,
            "hop": hop,
            "handoff_id": pending_handoff_id,
            "signal_path": sig_path,
        }

        lease = store.acquire_lease(workspace_key=ws_key, driver="t2", now_epoch=float(clock()))
        creation_tag: str | None = None
        outcome: RunnerOutcome
        try:
            if pending_handoff_id is not None:
                creation_tag = store.reserve_dispatch_intent(
                    handoff_id=pending_handoff_id,
                    workspace_key=ws_key,
                    lease=lease,
                )
            try:
                outcome = _coerce_outcome(executor(cmd, resolved_wt, ctx))
            except KeyboardInterrupt:
                outcome = RunnerOutcome(returncode=130, cancelled=True)

            if pending_handoff_id is not None:
                if outcome.cancelled or outcome.returncode == 130:
                    disp_state = "cancelled"
                elif outcome.returncode == 0:
                    disp_state = "dispatched"
                else:
                    disp_state = "failed"
                store.mark_dispatch_outcome(
                    handoff_id=pending_handoff_id,
                    state=disp_state,
                    target_session_id=f"{active_run_id}:hop{hop}",
                )
        finally:
            store.release_lease(lease, clear_pending=True)

        hop_finished_at = float(clock())
        sig_data: dict[str, Any] | None = None
        if sig_path.is_file():
            try:
                parsed = json.loads(sig_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    sig_data = parsed
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                sig_data = None

        step_cost = max(0.0, float(outcome.cost_usd))
        if step_cost == 0.0 and sig_data is not None:
            step_cost = max(0.0, float(sig_data.get("cost_usd") or 0.0))
        total_cost_usd += step_cost

        iterations.append(
            {
                "hop": hop,
                "handoff_id": pending_handoff_id,
                "creation_tag": creation_tag,
                "command": cmd,
                "returncode": outcome.returncode,
                "cost_usd": step_cost,
                "cancelled": outcome.cancelled,
            }
        )

        # Guard 1: User cancellation or non-zero exit strictly blocks continuation
        if outcome.cancelled or outcome.returncode == 130:
            stop_reason = "user_cancelled"
            break
        if outcome.returncode != 0:
            stop_reason = "non_zero_exit"
            break

        # Guard 2: Unique .handoff_ready.json signal must exist in state_dir and validate
        if not sig_path.is_file():
            stop_reason = "missing_signal"
            break
        if sig_data is None:
            stop_reason = "invalid_signal"
            break
        if bool(sig_data.get("cancelled")):
            stop_reason = "user_cancelled"
            break
        if sig_data.get("run_id") != active_run_id or sig_data.get("workspace_key") != ws_key:
            stop_reason = "signal_mismatch"
            break

        signal_id = str(sig_data.get("signal_id") or "").strip()
        if not signal_id or signal_id in seen_signal_ids:
            stop_reason = "duplicate_signal"
            break

        next_hid = str(sig_data.get("handoff_id") or "").strip()
        if not _SAFE_HANDOFF_ID_RE.match(next_hid):
            stop_reason = "invalid_signal"
            break

        # Guard 3: Verify handoff exists in 'ready' state and allows auto_relay
        try:
            record = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=next_hid)
            _, manifest = store.load_verified_payload(record)
        except BatonError:
            stop_reason = "handoff_not_ready"
            break

        if str(record.get("status")) != "ready":
            stop_reason = "handoff_not_ready"
            break
        if manifest.get("auto_relay_allowed") is not True:
            stop_reason = "auto_relay_disallowed"
            break

        # Guard 4: Enforce cost budget and max_batons ceilings before spawning next process
        if total_cost_usd >= max_cost_usd:
            stop_reason = "budget_exceeded"
            break
        if len(iterations) >= max_batons:
            stop_reason = "max_batons_reached"
            break

        seen_signal_ids.add(signal_id)
        if cooldown_seconds > 0.0:
            elapsed = max(0.0, float(clock()) - hop_finished_at)
            if elapsed < cooldown_seconds:
                sleep_fn(cooldown_seconds - elapsed)

        pending_handoff_id = next_hid
        current_prompt = _build_continuation_prompt(next_hid)

    return {
        "ok": stop_reason in clean_stop_reasons,
        "dry_run": False,
        "run_id": active_run_id,
        "workspace_key": ws_key,
        "runner": runner,
        "signal_path": str(sig_path),
        "iterations": iterations,
        "total_cost_usd": round(total_cost_usd, 6),
        "seen_signal_ids": sorted(seen_signal_ids),
        "stop_reason": stop_reason,
        "refused_restart": stop_reason not in clean_stop_reasons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay explicit T2 headless continuation runner")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Target worktree root")
    parser.add_argument("--state-dir", type=Path, default=None, help="Override user-local state directory")
    parser.add_argument("--runner", required=True, choices=sorted(RUNNER_TEMPLATES.keys()))
    parser.add_argument("--prompt", required=True, help="Initial prompt for the first headless invocation")
    parser.add_argument("--allow-headless-exec", action="store_true", help="Explicit opt-in for headless spawns")
    parser.add_argument("--max-batons", type=int, default=5)
    parser.add_argument("--max-cost-usd", type=float, default=5.0)
    parser.add_argument("--cooldown-seconds", type=float, default=2.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    try:
        store = BatonStore(state_dir=args.state_dir)
        res = run_t2_loop(
            store=store,
            worktree=args.worktree,
            runner=args.runner,
            initial_prompt=args.prompt,
            allow_headless_exec=bool(args.allow_headless_exec),
            max_batons=int(args.max_batons),
            max_cost_usd=float(args.max_cost_usd),
            cooldown_seconds=float(args.cooldown_seconds),
            dry_run=bool(args.dry_run),
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=True, indent=2) + "\n")
        return EXIT_OK if res["ok"] else EXIT_ERROR
    except BatonError as exc:
        err = {"ok": False, "error": exc.to_dict()}
        if args.as_json:
            sys.stdout.write(json.dumps(err, ensure_ascii=True, indent=2) + "\n")
        else:
            sys.stderr.write(f"[ERROR:{exc.code}] {exc.message}\n")
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
