# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Explicit T2 outer headless CLI loop runner with strict four-domain and budget guards."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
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
        repo_root / "scripts",
        repo_root / "dist" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts",
    ):
        if (cand.is_dir() and (cand / "baton_core").is_dir()) or (cand.is_file() and cand.suffix == ".pyz"):
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return


_ensure_core_path()

import baton_core.context_gate as _cg_mod
import baton_core.errors as _errors_mod
import baton_core.storage as _storage_mod
from baton_core.constants import EXIT_ERROR, EXIT_OK
from baton_core.context_gate import UsageObservation, evaluate_context_gate
from baton_core.errors import BatonError, LeaseConflictError, ValidationError
from baton_core.gate_policy import GatePolicy, resolve_gate_policy
from baton_core.storage import BatonStore, LeaseHandle, atomic_write_bytes, to_win_long_path, utc_now_iso


def _load_t2_watchdog() -> Any:
    try:
        from adapters.universal import t2_watchdog as mod
        return mod
    except ImportError:
        pass
    sibling = Path(__file__).resolve().with_name("t2_watchdog.py")
    if sibling.is_file():
        spec = importlib.util.spec_from_file_location("_baton_t2_watchdog_sibling", sibling)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules["_baton_t2_watchdog_sibling"] = mod
            spec.loader.exec_module(mod)
            return mod
    raise ImportError("Unable to locate adapters/universal/t2_watchdog.py")


_WD_MOD = _load_t2_watchdog()
WATCHDOG_EARLY_STOP_MODES = _WD_MOD.WATCHDOG_EARLY_STOP_MODES
WatchdogConfig = _WD_MOD.WatchdogConfig
WatchdogTrip = _WD_MOD.WatchdogTrip
HopWatchdog = _WD_MOD.HopWatchdog
spawn_kwargs_for_process_tree = _WD_MOD.spawn_kwargs_for_process_tree
terminate_process_tree = _WD_MOD.terminate_process_tree

_SAFE_HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,64}$")
_SAFE_RUNNER_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,48}$")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
ALLOWED_TEMPLATE_PLACEHOLDERS = frozenset({"worktree", "prompt", "state_dir", "python", "baton_pyz"})

RUNNER_TEMPLATES: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "-p", "--output-format", "stream-json", "--verbose", "{prompt}"),
    "gemini": ("gemini", "-p", "{prompt}", "--output-format", "stream-json"),
    "codex": ("codex", "exec", "-C", "{worktree}", "{prompt}"),
    "dsh": ("dsh", "--profile", "headless", "--json", "-"),
}
STDIN_RUNNER_TEMPLATES: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "-p", "--output-format", "stream-json", "--verbose"),
    "gemini": ("gemini", "--output-format", "stream-json"),
    "codex": ("codex", "exec", "--json", "-C", "{worktree}", "-"),
    "dsh": ("dsh", "--profile", "headless", "--json", "-"),
}


@dataclass(frozen=True)
class RunnerOutcome:
    """Normalized execution result from a single headless runner invocation."""

    returncode: int
    cost_usd: float = 0.0
    cancelled: bool = False
    stdout: str = ""
    stderr: str = ""
    peak_context_tokens: int | None = None
    last_context_tokens: int | None = None
    uncached_input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cache_semantics: str = "unknown"
    gate_action: str = "unknown"
    lease_lost: bool = False
    observations_count: int = 0
    billing_input_tokens: int | None = None
    billing_cached_input_tokens: int | None = None
    billing_output_tokens: int | None = None
    watchdog_tripped: bool = False
    watchdog_reason: str | None = None
    watchdog_detail: str | None = None
    watchdog_elapsed_seconds: float | None = None
    watchdog_idle_seconds: float | None = None
    watchdog: dict[str, Any] | None = None


def resolve_baton_entrypoint(baton_path: Path | str | None = None) -> Path:
    """Locate the installed baton.pyz zipapp (or baton.py source CLI fallback)."""
    if baton_path is not None:
        return Path(baton_path).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    for cand in (
        repo_root / "scripts" / "baton.pyz",
        repo_root / "scripts" / "baton.py",
        repo_root / "dist" / "baton.pyz",
        repo_root / "dist" / "universal-skill" / "baton-relay" / "scripts" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts" / "baton.py",
    ):
        if cand.is_file():
            return cand.resolve()
    return (repo_root / "skills" / "baton-relay" / "scripts" / "baton.py").resolve()


def _validate_external_state_dir(state_dir: Path, worktree: Path) -> Path:
    core_fn = getattr(_storage_mod, "validate_external_state_dir", None)
    if core_fn is not None:
        return Path(core_fn(state_dir, worktree, allow_in_tree=False))
    resolved_state = state_dir.resolve()
    resolved_wt = worktree.resolve()
    if resolved_state == resolved_wt or resolved_wt in resolved_state.parents:
        code = getattr(_errors_mod, "STATE_DIR_INSIDE_WORKTREE", "STATE_DIR_INSIDE_WORKTREE")
        raise ValidationError(
            code,
            f"State directory {resolved_state} must reside strictly outside worktree {resolved_wt}.",
            {"state_dir": str(resolved_state), "worktree": str(resolved_wt)},
        )
    return resolved_state


def _substitute_template(
    template: Sequence[str],
    values: dict[str, str],
) -> tuple[list[str], bool]:
    cmd: list[str] = []
    has_prompt_arg = False
    for raw_part in template:
        if not isinstance(raw_part, str) or not raw_part:
            raise ValidationError("INVALID_RUNNER_TEMPLATE", "Each runner template element must be a non-empty string.")
        stripped = _PLACEHOLDER_RE.sub("", raw_part)
        if "{" in stripped or "}" in stripped:
            raise ValidationError("INVALID_RUNNER_TEMPLATE", f"Unmatched brace in runner template token: {raw_part!r}")
        for name in _PLACEHOLDER_RE.findall(raw_part):
            if name not in ALLOWED_TEMPLATE_PLACEHOLDERS:
                raise ValidationError(
                    "UNSUPPORTED_TEMPLATE_PLACEHOLDER",
                    f"Placeholder {{{name}}} is not permitted in runner template.",
                )
            if name == "state_dir" and not values["state_dir"]:
                raise ValidationError("MISSING_STATE_DIR", "Template uses {state_dir} but no state_dir was provided.")
            if name == "prompt":
                has_prompt_arg = True
        rendered = _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], raw_part)
        cmd.append(rendered)
    return cmd, has_prompt_arg


def prepare_runner_invocation(
    runner: str,
    worktree: Path,
    prompt: str,
    *,
    runner_cmd_template: Sequence[str] | None = None,
    state_dir: Path | None = None,
    python_exe: Path | str | None = None,
    baton_pyz: Path | str | None = None,
    use_stdin: bool | None = None,
) -> tuple[list[str], str | None]:
    """Build fixed argument vector and optional UTF-8 stdin payload (never shell=True)."""
    values = {
        "worktree": str(worktree.resolve()),
        "prompt": prompt,
        "state_dir": str(state_dir.resolve()) if state_dir is not None else "",
        "python": str(Path(python_exe or sys.executable).resolve()),
        "baton_pyz": str(resolve_baton_entrypoint(baton_pyz)),
    }

    if runner_cmd_template is not None:
        if isinstance(runner_cmd_template, (str, bytes)) or not isinstance(runner_cmd_template, Sequence):
            raise ValidationError("INVALID_RUNNER_TEMPLATE", "runner_cmd_template must be a non-empty argv sequence.")
        if len(runner_cmd_template) == 0:
            raise ValidationError("INVALID_RUNNER_TEMPLATE", "runner_cmd_template must not be empty.")
        if not _SAFE_RUNNER_NAME_RE.match(runner or ""):
            raise ValidationError("UNSUPPORTED_RUNNER", f"Invalid runner identifier: {runner!r}")
        cmd, has_prompt_arg = _substitute_template(runner_cmd_template, values)
        stdin_text = None if (has_prompt_arg and use_stdin is not True) else prompt
        return cmd, stdin_text

    if runner not in RUNNER_TEMPLATES:
        raise ValidationError("UNSUPPORTED_RUNNER", f"Unsupported T2 runner: {runner!r}")

    template = RUNNER_TEMPLATES[runner]
    if runner in ("codex", "claude", "gemini"):
        long_or_multiline = len(prompt.encode("utf-8")) > 4096 or "\n" in prompt
        if use_stdin is True or (use_stdin is None and long_or_multiline):
            template = STDIN_RUNNER_TEMPLATES[runner]
    elif runner == "dsh":
        template = STDIN_RUNNER_TEMPLATES["dsh"]

    cmd, has_prompt_arg = _substitute_template(template, values)
    stdin_text = prompt if (use_stdin is True or not has_prompt_arg) else None
    return cmd, stdin_text


def build_runner_command(
    runner: str,
    worktree: Path,
    prompt: str,
    *,
    runner_cmd_template: Sequence[str] | None = None,
    state_dir: Path | None = None,
    python_exe: Path | str | None = None,
    baton_pyz: Path | str | None = None,
    use_stdin: bool | None = None,
) -> list[str]:
    """Build fixed argument vector for an authorized headless runner (no shell)."""
    cmd, _ = prepare_runner_invocation(
        runner,
        worktree,
        prompt,
        runner_cmd_template=runner_cmd_template,
        state_dir=state_dir,
        python_exe=python_exe,
        baton_pyz=baton_pyz,
        use_stdin=use_stdin,
    )
    return cmd


def build_baton_bootstrap_prompt(
    initial_prompt: str,
    *,
    worktree: Path,
    state_dir: Path,
    python_exe: Path | str | None = None,
    baton_pyz: Path | str | None = None,
    run_id: str | None = None,
) -> str:
    """Inject explicit Python, baton.pyz, external --state-dir, and global --json paths."""
    py = str(Path(python_exe or sys.executable).resolve())
    baton = str(resolve_baton_entrypoint(baton_pyz))
    st = str(state_dir.resolve())
    wt = str(worktree.resolve())
    run_flag = f" --t2-run-id {run_id}" if run_id else ""
    header = (
        "Baton Relay environment (keep all state strictly outside the worktree; never create .baton inside the repo):\n"
        f"- Python: {py}\n"
        f"- Baton CLI: {baton}\n"
        f"- External --state-dir: {st}\n"
        f"- Target --worktree: {wt}\n"
        "- Place global --json before the subcommand.\n"
        "- Keep snapshot JSON fields (goal, checkpoint, next_actions, artifacts) concise and strictly workspace-relative; "
        "never embed external host paths, Python/CLI executable paths, or --state-dir paths inside snapshot payloads "
        "(the outer T2 runner supplies those paths to successor hops).\n"
        f'  Pack checkpoint: "{py}" -B -X utf8 "{baton}" --state-dir "{st}" --worktree "{wt}" --json '
        f"pack --input-json <payload.json> --auto-relay --emit-t2-signal{run_flag}\n"
        f'  Pack final completion: "{py}" -B -X utf8 "{baton}" --state-dir "{st}" --worktree "{wt}" --json '
        f"pack --input-json <payload.json> --terminal-state complete --emit-t2-signal{run_flag}\n"
        f'  Resume handoff: "{py}" -B -X utf8 "{baton}" --state-dir "{st}" --worktree "{wt}" --json '
        "resume --id <handoff_id>\n"
    )
    return f"{header}\n{initial_prompt}"


def _build_continuation_prompt(
    handoff_id: str,
    *,
    worktree: Path | None = None,
    state_dir: Path | None = None,
    python_exe: Path | str | None = None,
    baton_pyz: Path | str | None = None,
    run_id: str | None = None,
) -> str:
    if not _SAFE_HANDOFF_ID_RE.match(handoff_id):
        raise ValidationError("INVALID_HANDOFF_ID", f"Unsafe handoff_id in signal: {handoff_id!r}")
    py = str(Path(python_exe or sys.executable).resolve())
    baton = str(resolve_baton_entrypoint(baton_pyz))
    st = str(state_dir.resolve()) if state_dir is not None else "<external_state_dir>"
    wt = str(worktree.resolve()) if worktree is not None else "."
    run_flag = f" --t2-run-id {run_id}" if run_id else ""
    return (
        f"Resume Baton Relay handoff {handoff_id}. "
        "Keep all state files outside the worktree, place global --json before the subcommand, "
        "and keep snapshot JSON fields (goal, checkpoint, next_actions, artifacts) concise and strictly workspace-relative "
        "(never embed external host paths, Python/CLI executable paths, or --state-dir paths inside snapshot payloads).\n"
        f"1. Verify and claim: \"{py}\" -B -X utf8 \"{baton}\" --state-dir \"{st}\" --worktree \"{wt}\" --json "
        f"resume --id {handoff_id}\n"
        "2. Execute the verified next actions.\n"
        "3. Before exiting, pack a snapshot:\n"
        f"   - If more hops are needed: \"{py}\" -B -X utf8 \"{baton}\" "
        f"--state-dir \"{st}\" --worktree \"{wt}\" --json pack --input-json <payload.json> "
        f"--auto-relay --emit-t2-signal{run_flag}\n"
        f"   - When finished (replace --auto-relay with --terminal-state complete): \"{py}\" -B -X utf8 \"{baton}\" "
        f"--state-dir \"{st}\" --worktree \"{wt}\" --json pack --input-json <payload.json> "
        f"--terminal-state complete --emit-t2-signal{run_flag}"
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
    terminal_state: str | None = None,
) -> Path:
    """Atomically persist .handoff_ready.json inside user-local state_dir."""
    target = signal_file_path(state_dir, workspace_key)
    payload: dict[str, Any] = {
        "schema": "baton-signal/v1",
        "signal_id": signal_id or f"sig_{secrets.token_hex(8)}",
        "run_id": run_id,
        "workspace_key": workspace_key,
        "handoff_id": handoff_id,
        "cost_usd": float(cost_usd),
        "cancelled": bool(cancelled),
        "created_at": utc_now_iso(),
    }
    if terminal_state:
        payload["terminal_state"] = str(terminal_state)
    raw = (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(target, raw)
    return target


_T1_HOOKS_MOD: Any = None


def _get_t1_hooks() -> Any:
    global _T1_HOOKS_MOD
    if _T1_HOOKS_MOD is not None:
        return _T1_HOOKS_MOD
    try:
        from adapters.universal import t1_hooks as mod
        _T1_HOOKS_MOD = mod
        return mod
    except ImportError:
        pass
    sibling = Path(__file__).resolve().with_name("t1_hooks.py")
    if sibling.is_file():
        spec = importlib.util.spec_from_file_location("_baton_t1_hooks_sibling", sibling)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules["_baton_t1_hooks_sibling"] = mod
            spec.loader.exec_module(mod)
            _T1_HOOKS_MOD = mod
            return mod
    return None


def _extract_stream_obs(runner: str, obj: dict[str, Any]) -> UsageObservation | None:
    t1 = _get_t1_hooks()
    if runner == "claude" or (obj.get("type") == "assistant" and isinstance(obj.get("message"), dict)):
        fn = getattr(_cg_mod, "extract_claude_stream_observation", None) or (
            getattr(t1, "extract_claude_stream_observation", None) if t1 is not None else None
        )
        if callable(fn):
            obs = fn(obj)
            if obs is not None:
                return obs
    if runner == "codex" or "tokenUsage" in obj or obj.get("type") in ("event_msg", "turn.completed"):
        fn = getattr(_cg_mod, "extract_codex_usage_observation", None) or (
            getattr(t1, "extract_codex_usage_observation", None) if t1 is not None else None
        )
        if fn is not None:
            obs = fn(obj)
            if obs is not None:
                return obs
    if runner == "gemini" and str(obj.get("source") or "").strip() == "gemini_after_model":
        raw_inp = obj.get("input_tokens")
        if isinstance(raw_inp, (int, float)) and not isinstance(raw_inp, bool) and int(raw_inp) >= 0:
            raw_cached = obj.get("cached_tokens")
            cached_val = int(raw_cached) if isinstance(raw_cached, (int, float)) and not isinstance(raw_cached, bool) and int(raw_cached) >= 0 else 0
            raw_out = obj.get("output_tokens")
            out_val = int(raw_out) if isinstance(raw_out, (int, float)) and not isinstance(raw_out, bool) and int(raw_out) >= 0 else None
            raw_step = obj.get("stepIdx")
            step_val = int(raw_step) if isinstance(raw_step, (int, float)) and not isinstance(raw_step, bool) else None
            req_id = str(obj.get("request_id")).strip() if obj.get("request_id") else None
            model = str(obj.get("model")).strip() if obj.get("model") else None
            return UsageObservation(
                input_tokens=int(raw_inp),
                cached_tokens=cached_val,
                output_tokens=out_val,
                cache_semantics="included_in_input",
                usage_scope="single_turn",
                confidence="context_exact",
                source="gemini_after_model",
                step_idx=step_val,
                request_id=req_id,
                model=model,
            )
    if runner == "dsh" or any(k in obj for k in ("inputTokens", "data")) or obj.get("type") in ("assistant/message", "status"):
        fn = getattr(_cg_mod, "extract_dsh_usage_observation", None) or (
            getattr(t1, "extract_dsh_usage_observation", None) if t1 is not None else None
        )
        if fn is not None:
            obs = fn(obj)
            if obs is not None:
                return obs
    return None


def _renew_lease_compat(
    store: BatonStore,
    lease: LeaseHandle,
    *,
    ttl_seconds: float,
    now_epoch: float | None = None,
) -> LeaseHandle:
    renew_fn = getattr(store, "renew_lease", None)
    if renew_fn is not None:
        kwargs: dict[str, Any] = {"ttl_seconds": float(ttl_seconds)}
        if now_epoch is not None:
            try:
                if "now_epoch" in inspect.signature(renew_fn).parameters:
                    kwargs["now_epoch"] = float(now_epoch)
            except (TypeError, ValueError):
                pass
        return renew_fn(lease, **kwargs)

    now = time.time() if now_epoch is None else float(now_epoch)
    lost_code = getattr(_errors_mod, "LEASE_LOST", "LEASE_LOST")
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT owner_token, driver, generation, expires_at, last_seen_epoch "
            "FROM leases WHERE workspace_key = ?",
            (lease.workspace_key,),
        ).fetchone()
        if row is None or row["owner_token"] != lease.owner_token or int(row["generation"]) != lease.generation:
            raise LeaseConflictError(lost_code, "Lease ownership or generation lost before renewal.")
        if now < float(row["last_seen_epoch"]):
            raise LeaseConflictError("CLOCK_REGRESSION", "Clock regressed during lease renewal.")
        if now >= float(row["expires_at"]):
            raise LeaseConflictError(lost_code, "Lease expired before renewal.")
        new_exp = now + float(ttl_seconds)
        conn.execute(
            "UPDATE leases SET expires_at = ?, last_seen_epoch = ? "
            "WHERE workspace_key = ? AND owner_token = ? AND generation = ?",
            (new_exp, now, lease.workspace_key, lease.owner_token, lease.generation),
        )
        conn.execute("COMMIT")
        return LeaseHandle(lease.workspace_key, lease.owner_token, lease.driver, lease.generation, new_exp)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _terminate_process_tree(proc: subprocess.Popen[bytes], *, grace_seconds: float = 1.5) -> None:
    terminate_process_tree(proc, grace_seconds=grace_seconds)


def _tail_text(text: str | None, *, max_chars: int = 2000) -> str:
    if not text:
        return ""
    return text if len(text) <= max_chars else text[-max_chars:]


def _latest_handoff_compat(store: BatonStore, workspace_key: str) -> dict[str, Any] | None:
    fn = getattr(store, "get_latest_handoff_record", None)
    if callable(fn):
        return fn(workspace_key=workspace_key)
    conn = store._connect()
    try:
        row = conn.execute(
            "SELECT * FROM handoffs WHERE workspace_key = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (workspace_key,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _resolve_codex_sessions_dir(runner: str, codex_sessions_dir: Path | None) -> Path | None:
    if codex_sessions_dir is not None:
        return codex_sessions_dir.expanduser()
    if runner == "codex":
        codex_home = os.environ.get("CODEX_HOME", "").strip()
        if codex_home:
            return Path(codex_home).expanduser() / "sessions"
        default_dir = Path.home() / ".codex" / "sessions"
        if default_dir.is_dir():
            return default_dir
    return None


def _find_codex_rollout_path(
    sessions_dir: Path | None,
    *,
    thread_id: str | None,
    min_mtime: float,
) -> Path | None:
    if sessions_dir is None or not sessions_dir.is_dir():
        return None
    if thread_id:
        cands = [p for p in sessions_dir.rglob(f"*{thread_id}.jsonl") if p.is_file()]
        if cands:
            cands.sort(key=lambda p: (p.name.startswith("rollout-"), p.stat().st_mtime), reverse=True)
            return cands[0]
    recent: list[tuple[float, Path]] = []
    threshold = min_mtime - 0.25
    for p in sessions_dir.rglob("rollout-*.jsonl"):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file() and st.st_mtime >= threshold:
            recent.append((st.st_mtime, p))
    if recent:
        recent.sort(key=lambda item: item[0], reverse=True)
        return recent[0][1]
    return None


def _extract_codex_billing_compat(obj: dict[str, Any]) -> dict[str, int] | None:
    fn = getattr(_cg_mod, "extract_codex_billing_from_event", None)
    if callable(fn):
        return fn(obj)
    if str(obj.get("type") or "").strip() == "turn.completed" and isinstance(obj.get("usage"), dict):
        u = obj["usage"]
        inp = u.get("input_tokens") if "input_tokens" in u else u.get("inputTokens")
        if isinstance(inp, (int, float)) and not isinstance(inp, bool) and int(inp) >= 0:
            cached = u.get("cached_input_tokens") if "cached_input_tokens" in u else u.get("cachedInputTokens")
            out = u.get("output_tokens") if "output_tokens" in u else u.get("outputTokens")
            return {
                "billing_input_tokens": int(inp),
                "billing_cached_input_tokens": int(cached or 0) if not isinstance(cached, bool) else 0,
                "billing_output_tokens": int(out or 0) if not isinstance(out, bool) else 0,
            }
    return None


def _extract_claude_billing_compat(obj: dict[str, Any]) -> dict[str, Any] | None:
    fn = getattr(_cg_mod, "extract_claude_result_billing", None)
    if callable(fn):
        return fn(obj)
    if str(obj.get("type") or "").strip() != "result":
        return None
    cost_usd: float | None = None
    raw_cost = obj.get("total_cost_usd")
    if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool) and float(raw_cost) >= 0.0:
        cost_usd = float(raw_cost)
    elif isinstance(obj.get("modelUsage"), dict) and obj["modelUsage"]:
        total = 0.0
        found_cost = False
        for item in obj["modelUsage"].values():
            if isinstance(item, dict):
                c = item.get("costUSD")
                if isinstance(c, (int, float)) and not isinstance(c, bool) and float(c) >= 0.0:
                    total += float(c)
                    found_cost = True
        if found_cost:
            cost_usd = total
    b_inp: int | None = None
    b_cached: int | None = None
    b_create: int | None = None
    b_uncached: int | None = None
    b_out: int | None = None
    u = obj.get("usage")
    if isinstance(u, dict):
        raw_inp = u.get("input_tokens")
        if isinstance(raw_inp, (int, float)) and not isinstance(raw_inp, bool) and int(raw_inp) >= 0:
            cr = u.get("cache_read_input_tokens") if "cache_read_input_tokens" in u else u.get("cached_tokens")
            cc = u.get("cache_creation_input_tokens") if "cache_creation_input_tokens" in u else u.get("cache_creation_tokens")
            out = u.get("output_tokens")
            cr_i = int(cr or 0) if isinstance(cr, (int, float)) and not isinstance(cr, bool) else 0
            cc_i = int(cc or 0) if isinstance(cc, (int, float)) and not isinstance(cc, bool) else 0
            out_i = int(out or 0) if isinstance(out, (int, float)) and not isinstance(out, bool) else 0
            b_uncached = int(raw_inp)
            b_cached = cr_i
            b_create = cc_i
            b_inp = b_uncached + cc_i + cr_i
            b_out = out_i
    if cost_usd is None and b_inp is None:
        return None
    return {
        "cost_usd": cost_usd,
        "billing_input_tokens": b_inp,
        "billing_cached_input_tokens": b_cached,
        "billing_output_tokens": b_out,
        "billing_cache_creation_tokens": b_create,
        "billing_uncached_input_tokens": b_uncached,
    }


def _extract_gemini_billing_compat(obj: dict[str, Any]) -> dict[str, int] | None:
    if str(obj.get("type") or "").strip() != "result":
        return None
    stats = obj.get("stats")
    if not isinstance(stats, dict):
        return None

    def _as_int(v: Any) -> int | None:
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and int(v) >= 0 else None

    b_inp = _as_int(stats.get("input_tokens"))
    b_cached = _as_int(stats.get("cached"))
    b_out = _as_int(stats.get("output_tokens"))
    non_cached = _as_int(stats.get("input"))
    if b_inp is None and non_cached is not None:
        b_inp = non_cached + (b_cached or 0)
    if b_inp is None and isinstance(stats.get("models"), dict) and stats["models"]:
        tot_inp = 0
        tot_cached = 0
        tot_out = 0
        found = False
        for item in stats["models"].values():
            if not isinstance(item, dict):
                continue
            mi = _as_int(item.get("input_tokens"))
            mc = _as_int(item.get("cached"))
            mo = _as_int(item.get("output_tokens"))
            mn = _as_int(item.get("input"))
            if mi is None and mn is not None:
                mi = mn + (mc or 0)
            if mi is not None:
                tot_inp += mi
                tot_cached += mc or 0
                tot_out += mo or 0
                found = True
        if found:
            b_inp = tot_inp
            b_cached = tot_cached
            b_out = tot_out
    if b_inp is None:
        return None
    return {
        "billing_input_tokens": b_inp,
        "billing_cached_input_tokens": b_cached or 0,
        "billing_output_tokens": b_out or 0,
    }


def _find_gemini_usage_log_path(
    state_dir: Path | None,
    *,
    session_id: str | None,
    min_mtime: float,
) -> Path | None:
    if state_dir is None:
        return None
    gemini_dir = state_dir / "gemini"
    if not gemini_dir.is_dir():
        return None
    if session_id:
        for hex_len in (24, 16):
            digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:hex_len]
            exact = gemini_dir / f"usage_{digest}.jsonl"
            if exact.is_file():
                return exact
    recent: list[tuple[float, Path]] = []
    threshold = min_mtime - 0.5
    for p in gemini_dir.glob("usage_*.jsonl"):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file() and st.st_mtime >= threshold:
            recent.append((st.st_mtime, p))
    if recent:
        recent.sort(key=lambda item: item[0], reverse=True)
        return recent[0][1]
    return None


def _extract_codex_rollout_obs_compat(rollout_path: Path) -> tuple[list[UsageObservation], dict[str, int] | None]:
    obs_fn = getattr(_cg_mod, "extract_codex_rollout_observations", None)
    bill_fn = getattr(_cg_mod, "extract_codex_rollout_billing", None)
    if callable(obs_fn):
        obs_list = list(obs_fn(rollout_path))
        billing = bill_fn(rollout_path) if callable(bill_fn) else None
        return obs_list, billing
    t1 = _get_t1_hooks()
    read_fn = getattr(_cg_mod, "read_codex_rollout_observations", None) or (
        getattr(t1, "read_codex_rollout_observations", None) if t1 is not None else None
    )
    obs_list = list(read_fn(rollout_path)) if callable(read_fn) else []
    return obs_list, None


class _UsageStreamMonitor:
    """Incrementally collect Codex/dsh usage observations during a streaming hop."""

    def __init__(
        self,
        runner: str,
        usage_log_path: Path | None,
        dsh_sessions_dir: Path | None,
        codex_sessions_dir: Path | None = None,
        state_dir: Path | None = None,
        hop_wall_started_at: float | None = None,
        gate_policy: GatePolicy | None = None,
        on_telemetry: Callable[[UsageObservation, int, str], None] | None = None,
    ) -> None:
        self.runner = runner
        self.usage_log_path = usage_log_path
        self.dsh_sessions_dir = dsh_sessions_dir
        self.codex_sessions_dir = codex_sessions_dir
        self.state_dir = Path(state_dir) if state_dir is not None else None
        self.hop_wall_started_at = hop_wall_started_at if hop_wall_started_at is not None else time.time()
        self.gate_policy = gate_policy
        self._on_telemetry = on_telemetry
        self._active_log: Path | None = usage_log_path
        self._log_offset = 0
        self._observations: list[UsageObservation] = []
        self._seen_req: set[str] = set()
        self.codex_thread_id: str | None = None
        self.gemini_session_id: str | None = None
        self.peak_context_tokens: int | None = None
        self.last_context_tokens: int | None = None
        self.uncached_input_tokens: int | None = None
        self.cache_read_tokens: int | None = None
        self.cache_write_tokens: int | None = None
        self.cache_semantics: str = "unknown"
        self.gate_action: str = "unknown"
        self.billing_input_tokens: int | None = None
        self.billing_cached_input_tokens: int | None = None
        self.billing_output_tokens: int | None = None
        self.cost_usd: float = 0.0

    def _apply_obs_metrics(self, obs: UsageObservation) -> None:
        eff = obs.effective_context_tokens()
        if eff is None:
            return
        if self.peak_context_tokens is None or eff > self.peak_context_tokens:
            self.peak_context_tokens = eff
        self.last_context_tokens = eff
        self.cache_semantics = obs.cache_semantics
        if obs.cache_semantics in ("included_in_input", "inclusive"):
            cached = int(obs.cached_tokens or 0)
            self.cache_read_tokens = cached
            self.cache_write_tokens = int(obs.cache_creation_tokens or 0)
            self.uncached_input_tokens = max(0, int(obs.input_tokens or 0) - cached)
        elif obs.cache_semantics in ("excluded_from_input", "exclusive"):
            self.cache_read_tokens = int(obs.cached_tokens or 0)
            self.cache_write_tokens = int(obs.cache_creation_tokens or 0)
            self.uncached_input_tokens = int(obs.input_tokens or 0)
        if self.gate_policy is not None:
            ev = evaluate_context_gate(
                self._observations[-8:],
                soft_limit=self.gate_policy.soft_limit,
                hard_limit=self.gate_policy.hard_limit,
                lookahead_start=self.gate_policy.lookahead_start,
            )
        else:
            ev = evaluate_context_gate(self._observations[-8:])
        self.gate_action = ev.action

    def _record_obs(self, obs: UsageObservation) -> bool:
        eff = obs.effective_context_tokens()
        if eff is None:
            return False
        if obs.request_id:
            if obs.request_id in self._seen_req:
                for idx in range(len(self._observations) - 1, -1, -1):
                    prev = self._observations[idx]
                    if prev.request_id == obs.request_id:
                        if prev == obs:
                            return False
                        self._observations[idx] = obs
                        valid_effs = [
                            e for e in (o.effective_context_tokens() for o in self._observations) if e is not None
                        ]
                        self.peak_context_tokens = max(valid_effs) if valid_effs else None
                        self._apply_obs_metrics(obs)
                        if callable(self._on_telemetry) and prev.effective_context_tokens() != eff:
                            self._on_telemetry(obs, eff, self.gate_action)
                        return True
                return False
            self._seen_req.add(obs.request_id)
        self._observations.append(obs)
        self._apply_obs_metrics(obs)
        if callable(self._on_telemetry):
            self._on_telemetry(obs, eff, self.gate_action)
        return True

    def feed_line(self, line: str) -> bool:
        raw = line.strip()
        if not raw or not raw.startswith("{"):
            return False
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return False
        if not isinstance(obj, dict):
            return False
        updated = False
        if obj.get("type") == "thread.started" and isinstance(obj.get("thread_id"), str):
            tid = obj["thread_id"].strip()
            if tid:
                self.codex_thread_id = tid
        if obj.get("type") == "init" and isinstance(obj.get("session_id"), str):
            sid = obj["session_id"].strip()
            if sid:
                self.gemini_session_id = sid
        billing = _extract_codex_billing_compat(obj)
        if billing is not None:
            self.billing_input_tokens = billing["billing_input_tokens"]
            self.billing_cached_input_tokens = billing["billing_cached_input_tokens"]
            self.billing_output_tokens = billing["billing_output_tokens"]
            updated = True
        claude_billing = _extract_claude_billing_compat(obj)
        if claude_billing is not None:
            if claude_billing.get("cost_usd") is not None:
                self.cost_usd = float(claude_billing["cost_usd"])
            if claude_billing.get("billing_input_tokens") is not None:
                self.billing_input_tokens = int(claude_billing["billing_input_tokens"])
                self.billing_cached_input_tokens = int(claude_billing["billing_cached_input_tokens"] or 0)
                self.billing_output_tokens = int(claude_billing["billing_output_tokens"] or 0)
            updated = True
        else:
            gemini_billing = _extract_gemini_billing_compat(obj)
            if gemini_billing is not None:
                self.billing_input_tokens = gemini_billing["billing_input_tokens"]
                self.billing_cached_input_tokens = gemini_billing["billing_cached_input_tokens"]
                self.billing_output_tokens = gemini_billing["billing_output_tokens"]
                updated = True
        obs = _extract_stream_obs(self.runner, obj)
        if obs is not None and self._record_obs(obs):
            updated = True
        return updated

    def finalize_gemini_usage(self) -> None:
        if self.runner != "gemini":
            return
        log_path = self.usage_log_path or _find_gemini_usage_log_path(
            self.state_dir,
            session_id=self.gemini_session_id,
            min_mtime=self.hop_wall_started_at,
        )
        if log_path is None or not log_path.is_file():
            return
        t1 = _get_t1_hooks()
        read_fn = getattr(t1, "_read_gemini_observations", None) if t1 is not None else None
        if not callable(read_fn):
            return
        obs_list = list(read_fn(log_path, max_points=64))
        if not obs_list:
            return
        self._observations = []
        self._seen_req.clear()
        self.peak_context_tokens = None
        self.last_context_tokens = None
        for obs in obs_list:
            if obs.effective_context_tokens() is not None:
                self._observations.append(obs)
        if self._observations:
            for obs in self._observations:
                self._apply_obs_metrics(obs)

    def finalize_codex_rollout(self) -> None:
        if self.runner != "codex" and self.codex_sessions_dir is None:
            return
        rollout_path = _find_codex_rollout_path(
            self.codex_sessions_dir,
            thread_id=self.codex_thread_id,
            min_mtime=self.hop_wall_started_at,
        )
        if rollout_path is None:
            return
        rollout_obs, rollout_billing = _extract_codex_rollout_obs_compat(rollout_path)
        if rollout_obs:
            self._observations = []
            self._seen_req.clear()
            self.peak_context_tokens = None
            self.last_context_tokens = None
            for obs in rollout_obs:
                if obs.effective_context_tokens() is not None:
                    self._observations.append(obs)
            if self._observations:
                for obs in self._observations:
                    self._apply_obs_metrics(obs)
        if self.billing_input_tokens is None and rollout_billing is not None:
            self.billing_input_tokens = rollout_billing["billing_input_tokens"]
            self.billing_cached_input_tokens = rollout_billing["billing_cached_input_tokens"]
            self.billing_output_tokens = rollout_billing["billing_output_tokens"]

    def poll_log(self) -> bool:
        if self._active_log is None and self.dsh_sessions_dir is not None and self.dsh_sessions_dir.is_dir():
            cands = sorted(self.dsh_sessions_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                self._active_log = cands[0]
        if self._active_log is None and self.codex_sessions_dir is not None:
            self._active_log = _find_codex_rollout_path(
                self.codex_sessions_dir,
                thread_id=self.codex_thread_id,
                min_mtime=self.hop_wall_started_at,
            )
        if self._active_log is None and self.runner == "gemini" and self.state_dir is not None:
            self._active_log = _find_gemini_usage_log_path(
                self.state_dir,
                session_id=self.gemini_session_id,
                min_mtime=self.hop_wall_started_at,
            )
        if self._active_log is None or not self._active_log.is_file():
            return False
        try:
            size = self._active_log.stat().st_size
            if size <= self._log_offset:
                return False
            with self._active_log.open("rb") as fh:
                fh.seek(self._log_offset)
                chunk = fh.read()
                self._log_offset = fh.tell()
        except OSError:
            return False
        updated = False
        for raw_ln in chunk.splitlines():
            if self.feed_line(raw_ln.decode("utf-8", errors="replace")):
                updated = True
        return updated


def _default_executor(cmd: list[str], worktree: Path, ctx: dict[str, Any]) -> RunnerOutcome:
    env = dict(os.environ)
    run_id = str(ctx.get("run_id") or "").strip()
    state_dir = str(ctx.get("state_dir") or "").strip()
    if run_id:
        env["BATON_T2_RUN_ID"] = run_id
    if state_dir:
        env["BATON_STATE_DIR"] = state_dir
    env.setdefault("PYTHONIOENCODING", "utf-8")

    stdin_text = ctx.get("stdin_text")
    stdin_bytes = stdin_text.encode("utf-8") if isinstance(stdin_text, str) else None
    wd_cfg = ctx.get("watchdog_config")
    if not isinstance(wd_cfg, WatchdogConfig):
        wd_cfg = WatchdogConfig()
    gate_policy = ctx.get("gate_policy")
    mono_clock = ctx.get("_mono_clock") or time.monotonic
    watchdog = HopWatchdog(wd_cfg, mono_clock=mono_clock)
    monitor = _UsageStreamMonitor(
        str(ctx.get("runner") or ""),
        ctx.get("usage_log_path"),
        ctx.get("dsh_sessions_dir"),
        codex_sessions_dir=ctx.get("codex_sessions_dir"),
        state_dir=Path(state_dir) if state_dir else None,
        hop_wall_started_at=ctx.get("hop_wall_started_at"),
        gate_policy=gate_policy if isinstance(gate_policy, GatePolicy) else None,
        on_telemetry=lambda _obs, _eff, _act: watchdog.note_activity("telemetry"),
    )
    lease_lost_event: threading.Event | None = ctx.get("_lease_lost_event")
    reg_proc = ctx.get("_register_proc")

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(worktree),
            env=env,
            shell=False,
            stdin=subprocess.PIPE if stdin_bytes is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **spawn_kwargs_for_process_tree(),
        )
    except OSError as exc:
        return RunnerOutcome(returncode=127, stderr=str(exc), watchdog=watchdog.snapshot())

    if callable(reg_proc):
        reg_proc(proc)

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    line_lock = threading.Lock()
    parsed_idx = 0

    def _pump(stream: Any, target: list[str], stream_name: str) -> None:
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                text = raw.decode("utf-8", errors="replace")
                with line_lock:
                    target.append(text)
                watchdog.note_activity(stream_name)
        except OSError:
            pass

    def _write_stdin() -> None:
        if proc.stdin is None or stdin_bytes is None:
            return
        try:
            proc.stdin.write(stdin_bytes)
            proc.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_pump, args=(proc.stdout, stdout_lines, "stdout"), daemon=True)
    t_err = threading.Thread(target=_pump, args=(proc.stderr, stderr_lines, "stderr"), daemon=True)
    t_out.start()
    t_err.start()
    t_in: threading.Thread | None = None
    if stdin_bytes is not None:
        t_in = threading.Thread(target=_write_stdin, daemon=True)
        t_in.start()

    lease_lost = False
    try:
        while proc.poll() is None:
            if lease_lost_event is not None and lease_lost_event.is_set():
                lease_lost = True
                _terminate_process_tree(proc, grace_seconds=wd_cfg.terminate_grace_seconds)
                break
            with line_lock:
                new_lines = stdout_lines[parsed_idx:]
                parsed_idx = len(stdout_lines)
            for ln in new_lines:
                monitor.feed_line(ln)
            if monitor.poll_log():
                watchdog.note_activity("telemetry")
            trip = watchdog.evaluate(
                gate_action=monitor.gate_action,
                effective_tokens=monitor.last_context_tokens,
            )
            if trip is not None:
                if lease_lost_event is not None and lease_lost_event.is_set():
                    lease_lost = True
                _terminate_process_tree(proc, grace_seconds=wd_cfg.terminate_grace_seconds)
                break
            if lease_lost_event is not None:
                lease_lost_event.wait(timeout=0.02)
            else:
                time.sleep(0.02)
    except KeyboardInterrupt:
        _terminate_process_tree(proc, grace_seconds=wd_cfg.terminate_grace_seconds)
        return RunnerOutcome(returncode=130, cancelled=True, watchdog=watchdog.snapshot())

    if t_in is not None:
        t_in.join(timeout=1.0)
    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass
    with line_lock:
        for ln in stdout_lines[parsed_idx:]:
            monitor.feed_line(ln)
    monitor.poll_log()
    monitor.finalize_codex_rollout()
    monitor.finalize_gemini_usage()

    if lease_lost_event is not None and lease_lost_event.is_set():
        lease_lost = True
    wd_snap = watchdog.snapshot()
    rc = proc.poll()
    return RunnerOutcome(
        returncode=int(rc if rc is not None else -1),
        cost_usd=monitor.cost_usd,
        stdout="".join(stdout_lines),
        stderr="".join(stderr_lines),
        peak_context_tokens=monitor.peak_context_tokens,
        last_context_tokens=monitor.last_context_tokens,
        uncached_input_tokens=monitor.uncached_input_tokens,
        cache_read_tokens=monitor.cache_read_tokens,
        cache_write_tokens=monitor.cache_write_tokens,
        cache_semantics=monitor.cache_semantics,
        gate_action=monitor.gate_action,
        lease_lost=lease_lost,
        observations_count=len(monitor._observations),
        billing_input_tokens=monitor.billing_input_tokens,
        billing_cached_input_tokens=monitor.billing_cached_input_tokens,
        billing_output_tokens=monitor.billing_output_tokens,
        watchdog_tripped=bool(wd_snap["tripped"]),
        watchdog_reason=wd_snap["reason"],
        watchdog_detail=wd_snap["detail"],
        watchdog_elapsed_seconds=wd_snap["elapsed_seconds"],
        watchdog_idle_seconds=wd_snap["idle_seconds"],
        watchdog=wd_snap,
    )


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
            peak_context_tokens=raw.get("peak_context_tokens"),
            last_context_tokens=raw.get("last_context_tokens"),
            uncached_input_tokens=raw.get("uncached_input_tokens"),
            cache_read_tokens=raw.get("cache_read_tokens"),
            cache_write_tokens=raw.get("cache_write_tokens"),
            cache_semantics=str(raw.get("cache_semantics", "unknown")),
            gate_action=str(raw.get("gate_action", "unknown")),
            lease_lost=bool(raw.get("lease_lost", False)),
            observations_count=int(raw.get("observations_count", 0)),
            billing_input_tokens=raw.get("billing_input_tokens"),
            billing_cached_input_tokens=raw.get("billing_cached_input_tokens"),
            billing_output_tokens=raw.get("billing_output_tokens"),
            watchdog_tripped=bool(raw.get("watchdog_tripped", False)),
            watchdog_reason=raw.get("watchdog_reason"),
            watchdog_detail=raw.get("watchdog_detail"),
            watchdog_elapsed_seconds=raw.get("watchdog_elapsed_seconds"),
            watchdog_idle_seconds=raw.get("watchdog_idle_seconds"),
            watchdog=raw.get("watchdog") if isinstance(raw.get("watchdog"), dict) else None,
        )
    raise ValidationError("INVALID_RUNNER_OUTCOME", "Runner executor returned unsupported outcome type.")


def _enrich_codex_outcome(
    outcome: RunnerOutcome,
    *,
    runner: str,
    codex_sessions_dir: Path | None,
    hop_wall_started_at: float,
    gate_policy: GatePolicy | None = None,
) -> RunnerOutcome:
    if runner != "codex" and codex_sessions_dir is None:
        return outcome
    if outcome.observations_count > 0 and outcome.billing_input_tokens is not None:
        return outcome
    monitor = _UsageStreamMonitor(
        runner,
        None,
        None,
        codex_sessions_dir=codex_sessions_dir,
        hop_wall_started_at=hop_wall_started_at,
        gate_policy=gate_policy,
    )
    for ln in (outcome.stdout or "").splitlines():
        monitor.feed_line(ln)
    monitor.finalize_codex_rollout()
    use_obs = outcome.observations_count == 0 and len(monitor._observations) > 0
    return RunnerOutcome(
        returncode=outcome.returncode,
        cost_usd=outcome.cost_usd,
        cancelled=outcome.cancelled,
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        peak_context_tokens=monitor.peak_context_tokens if use_obs else outcome.peak_context_tokens,
        last_context_tokens=monitor.last_context_tokens if use_obs else outcome.last_context_tokens,
        uncached_input_tokens=monitor.uncached_input_tokens if use_obs else outcome.uncached_input_tokens,
        cache_read_tokens=monitor.cache_read_tokens if use_obs else outcome.cache_read_tokens,
        cache_write_tokens=monitor.cache_write_tokens if use_obs else outcome.cache_write_tokens,
        cache_semantics=monitor.cache_semantics if use_obs else outcome.cache_semantics,
        gate_action=monitor.gate_action if use_obs else outcome.gate_action,
        lease_lost=outcome.lease_lost,
        observations_count=len(monitor._observations) if use_obs else outcome.observations_count,
        billing_input_tokens=(
            outcome.billing_input_tokens if outcome.billing_input_tokens is not None else monitor.billing_input_tokens
        ),
        billing_cached_input_tokens=(
            outcome.billing_cached_input_tokens
            if outcome.billing_cached_input_tokens is not None
            else monitor.billing_cached_input_tokens
        ),
        billing_output_tokens=(
            outcome.billing_output_tokens
            if outcome.billing_output_tokens is not None
            else monitor.billing_output_tokens
        ),
        watchdog_tripped=outcome.watchdog_tripped,
        watchdog_reason=outcome.watchdog_reason,
        watchdog_detail=outcome.watchdog_detail,
        watchdog_elapsed_seconds=outcome.watchdog_elapsed_seconds,
        watchdog_idle_seconds=outcome.watchdog_idle_seconds,
        watchdog=outcome.watchdog,
    )


def _enrich_gemini_outcome(
    outcome: RunnerOutcome,
    *,
    runner: str,
    state_dir: Path | None,
    usage_log_path: Path | None,
    hop_wall_started_at: float,
    gate_policy: GatePolicy | None = None,
) -> RunnerOutcome:
    if runner != "gemini":
        return outcome
    if outcome.observations_count > 0 and outcome.billing_input_tokens is not None:
        return outcome
    monitor = _UsageStreamMonitor(
        runner,
        usage_log_path,
        None,
        state_dir=state_dir,
        hop_wall_started_at=hop_wall_started_at,
        gate_policy=gate_policy,
    )
    for ln in (outcome.stdout or "").splitlines():
        monitor.feed_line(ln)
    monitor.finalize_gemini_usage()
    use_obs = outcome.observations_count == 0 and len(monitor._observations) > 0
    return RunnerOutcome(
        returncode=outcome.returncode,
        cost_usd=outcome.cost_usd,
        cancelled=outcome.cancelled,
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        peak_context_tokens=monitor.peak_context_tokens if use_obs else outcome.peak_context_tokens,
        last_context_tokens=monitor.last_context_tokens if use_obs else outcome.last_context_tokens,
        uncached_input_tokens=monitor.uncached_input_tokens if use_obs else outcome.uncached_input_tokens,
        cache_read_tokens=monitor.cache_read_tokens if use_obs else outcome.cache_read_tokens,
        cache_write_tokens=monitor.cache_write_tokens if use_obs else outcome.cache_write_tokens,
        cache_semantics=monitor.cache_semantics if use_obs else outcome.cache_semantics,
        gate_action=monitor.gate_action if use_obs else outcome.gate_action,
        lease_lost=outcome.lease_lost,
        observations_count=len(monitor._observations) if use_obs else outcome.observations_count,
        billing_input_tokens=(
            outcome.billing_input_tokens if outcome.billing_input_tokens is not None else monitor.billing_input_tokens
        ),
        billing_cached_input_tokens=(
            outcome.billing_cached_input_tokens
            if outcome.billing_cached_input_tokens is not None
            else monitor.billing_cached_input_tokens
        ),
        billing_output_tokens=(
            outcome.billing_output_tokens
            if outcome.billing_output_tokens is not None
            else monitor.billing_output_tokens
        ),
        watchdog_tripped=outcome.watchdog_tripped,
        watchdog_reason=outcome.watchdog_reason,
        watchdog_detail=outcome.watchdog_detail,
        watchdog_elapsed_seconds=outcome.watchdog_elapsed_seconds,
        watchdog_idle_seconds=outcome.watchdog_idle_seconds,
        watchdog=outcome.watchdog,
    )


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
    lease_ttl_seconds: float = 30.0,
    heartbeat_interval_seconds: float = 10.0,
    runner_cmd_template: Sequence[str] | None = None,
    use_stdin: bool | None = None,
    python_exe: Path | str | None = None,
    baton_pyz: Path | str | None = None,
    inject_bootstrap_prompt: bool = False,
    usage_log_path: Path | None = None,
    dsh_sessions_dir: Path | None = None,
    codex_sessions_dir: Path | None = None,
    watchdog_config: WatchdogConfig | None = None,
    hop_timeout_seconds: float | None = None,
    idle_timeout_seconds: float | None = None,
    watermark_early_stop: str = "off",
    watermark_grace_seconds: float = 0.0,
    terminate_grace_seconds: float = 1.5,
    gate_policy: GatePolicy | None = None,
    gate_profile: str | None = None,
    gate_quality_budget: int | None = None,
    gate_hard_limit: int | None = None,
    gate_soft_limit: int | None = None,
    gate_lookahead_start: int | None = None,
    gate_context_window: int | None = None,
    gate_output_reserve: int | None = None,
    gate_compact_limit: int | None = None,
    gate_headroom: int | None = None,
    gate_window_mode: str | None = None,
    gate_compact_disabled: bool | None = None,
    dry_run: bool = False,
    runner_executor: Callable[[list[str], Path, dict[str, Any]], Any] | None = None,
    clock: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run guarded outer T2 headless continuation loop with zero target-repo pollution."""
    if runner_cmd_template is None and runner not in RUNNER_TEMPLATES:
        raise ValidationError("UNSUPPORTED_RUNNER", f"Unsupported T2 runner: {runner!r}")
    if max_batons < 1:
        raise ValidationError("INVALID_MAX_BATONS", "max_batons must be >= 1.")
    if max_cost_usd <= 0.0:
        raise ValidationError("INVALID_BUDGET", "max_cost_usd must be > 0.")
    if cooldown_seconds < 0.0:
        raise ValidationError("INVALID_COOLDOWN", "cooldown_seconds must be >= 0.")
    if lease_ttl_seconds <= 0.0:
        raise ValidationError("INVALID_LEASE_TTL", "lease_ttl_seconds must be > 0.")
    if heartbeat_interval_seconds < 0.0:
        raise ValidationError("INVALID_HEARTBEAT", "heartbeat_interval_seconds must be >= 0.")

    effective_wd = (
        watchdog_config
        if watchdog_config is not None
        else WatchdogConfig(
            hop_timeout_seconds=hop_timeout_seconds,
            idle_timeout_seconds=idle_timeout_seconds,
            watermark_early_stop=watermark_early_stop,
            watermark_grace_seconds=watermark_grace_seconds,
            terminate_grace_seconds=terminate_grace_seconds,
        )
    )
    if not isinstance(effective_wd, WatchdogConfig):
        raise ValidationError("INVALID_WATCHDOG_CONFIG", "watchdog_config must be a WatchdogConfig instance.")

    effective_policy = (
        gate_policy
        if gate_policy is not None
        else resolve_gate_policy(
            profile=gate_profile,
            quality_budget=gate_quality_budget,
            hard_limit=gate_hard_limit,
            soft_limit=gate_soft_limit,
            lookahead_start=gate_lookahead_start,
            context_window=gate_context_window,
            output_reserve=gate_output_reserve,
            compact_limit=gate_compact_limit,
            headroom=gate_headroom,
            window_mode=gate_window_mode,
            compact_disabled=gate_compact_disabled,
            state_dir=store.state_dir,
        )
    )

    authorized = bool(allow_headless_exec) or (authorized_runners is not None and runner in authorized_runners)
    if not authorized:
        raise LeaseConflictError(
            "HEADLESS_EXEC_NOT_AUTHORIZED",
            "T2 headless execution requires explicit --allow-headless-exec or authorized runner configuration.",
        )

    resolved_wt = worktree.resolve()
    _validate_external_state_dir(store.state_dir, resolved_wt)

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

    probe_lease = store.acquire_lease(
        workspace_key=ws_key, driver="t2", ttl_seconds=lease_ttl_seconds, now_epoch=float(clock())
    )
    store.release_lease(probe_lease, clear_pending=True)

    sig_path = signal_file_path(store.state_dir, ws_key)
    sig_fs = Path(to_win_long_path(sig_path))
    first_prompt = (
        build_baton_bootstrap_prompt(
            initial_prompt,
            worktree=resolved_wt,
            state_dir=store.state_dir,
            python_exe=python_exe,
            baton_pyz=baton_pyz,
            run_id=active_run_id,
        )
        if inject_bootstrap_prompt
        else initial_prompt
    )
    first_cmd, first_stdin = prepare_runner_invocation(
        runner,
        resolved_wt,
        first_prompt,
        runner_cmd_template=runner_cmd_template,
        state_dir=store.state_dir,
        python_exe=python_exe,
        baton_pyz=baton_pyz,
        use_stdin=use_stdin,
    )

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "run_id": active_run_id,
            "workspace_key": ws_key,
            "runner": runner,
            "planned_command": first_cmd,
            "planned_stdin": first_stdin is not None,
            "signal_path": str(sig_path),
            "iterations": [],
            "total_cost_usd": 0.0,
            "watchdog": {"config": effective_wd.to_dict(), "tripped": False, "tripped_hop": None, "reason": None, "detail": None},
            "gate_policy": effective_policy.to_dict(),
            "stop_reason": "dry_run",
            "refused_restart": False,
        }

    executor = runner_executor or _default_executor
    effective_codex_sessions_dir = _resolve_codex_sessions_dir(runner, codex_sessions_dir)
    seen_signal_ids: set[str] = set()
    iterations: list[dict[str, Any]] = []
    total_cost_usd = 0.0
    current_prompt = first_prompt
    pending_handoff_id: str | None = None
    stop_reason = "completed"
    lease_lost_error: dict[str, Any] | None = None
    clean_stop_reasons = frozenset({"auto_relay_disallowed", "max_batons_reached"})

    while True:
        hop = len(iterations) + 1
        pre_hop_latest = _latest_handoff_compat(store, ws_key)
        pre_hop_latest_id = str(pre_hop_latest["handoff_id"]) if pre_hop_latest is not None else None
        hop_wall_started_at = time.time()
        cmd, stdin_text = prepare_runner_invocation(
            runner,
            resolved_wt,
            current_prompt,
            runner_cmd_template=runner_cmd_template,
            state_dir=store.state_dir,
            python_exe=python_exe,
            baton_pyz=baton_pyz,
            use_stdin=use_stdin,
        )
        lease = store.acquire_lease(
            workspace_key=ws_key, driver="t2", ttl_seconds=lease_ttl_seconds, now_epoch=float(clock())
        )
        hb_lock = threading.Lock()
        lease_box: dict[str, Any] = {"lease": lease, "lost_error": None}
        proc_box: dict[str, Any] = {"proc": None}
        stop_hb = threading.Event()
        lease_lost_event = threading.Event()

        def _register_proc(proc: subprocess.Popen[bytes]) -> None:
            with hb_lock:
                proc_box["proc"] = proc
                if lease_lost_event.is_set():
                    _terminate_process_tree(proc, grace_seconds=effective_wd.terminate_grace_seconds)

        ctx = {
            "run_id": active_run_id,
            "state_dir": str(store.state_dir),
            "workspace_key": ws_key,
            "runner": runner,
            "hop": hop,
            "handoff_id": pending_handoff_id,
            "signal_path": sig_path,
            "stdin_text": stdin_text,
            "usage_log_path": usage_log_path,
            "dsh_sessions_dir": dsh_sessions_dir,
            "codex_sessions_dir": effective_codex_sessions_dir,
            "hop_wall_started_at": hop_wall_started_at,
            "watchdog_config": effective_wd,
            "gate_policy": effective_policy,
            "_lease_lost_event": lease_lost_event,
            "_register_proc": _register_proc,
        }

        def _heartbeat_worker() -> None:
            while not stop_hb.wait(heartbeat_interval_seconds):
                try:
                    with hb_lock:
                        if lease_box["lost_error"] is not None:
                            return
                        now_ep = None if clock is time.time else float(clock())
                        lease_box["lease"] = _renew_lease_compat(
                            store,
                            lease_box["lease"],
                            ttl_seconds=lease_ttl_seconds,
                            now_epoch=now_ep,
                        )
                except BatonError as exc:
                    with hb_lock:
                        lease_box["lost_error"] = exc
                        proc_ref = proc_box["proc"]
                    lease_lost_event.set()
                    if proc_ref is not None:
                        _terminate_process_tree(proc_ref, grace_seconds=effective_wd.terminate_grace_seconds)
                    return

        hb_thread: threading.Thread | None = None
        if heartbeat_interval_seconds > 0.0:
            hb_thread = threading.Thread(target=_heartbeat_worker, daemon=True)
            hb_thread.start()

        creation_tag: str | None = None
        outcome: RunnerOutcome
        try:
            if pending_handoff_id is not None:
                creation_tag = store.reserve_dispatch_intent(
                    handoff_id=pending_handoff_id,
                    workspace_key=ws_key,
                    lease=lease_box["lease"],
                )
            try:
                outcome = _coerce_outcome(executor(cmd, resolved_wt, ctx))
            except KeyboardInterrupt:
                outcome = RunnerOutcome(returncode=130, cancelled=True)
            finally:
                stop_hb.set()
                if hb_thread is not None:
                    hb_thread.join(timeout=2.0)

            outcome = _enrich_codex_outcome(
                outcome,
                runner=runner,
                codex_sessions_dir=effective_codex_sessions_dir,
                hop_wall_started_at=hop_wall_started_at,
                gate_policy=effective_policy,
            )
            outcome = _enrich_gemini_outcome(
                outcome,
                runner=runner,
                state_dir=store.state_dir,
                usage_log_path=usage_log_path,
                hop_wall_started_at=hop_wall_started_at,
                gate_policy=effective_policy,
            )

            with hb_lock:
                lost_exc = lease_box["lost_error"]
                latest_lease = lease_box["lease"]

            if pending_handoff_id is not None and lost_exc is None:
                if outcome.cancelled or outcome.returncode == 130:
                    disp_state = "cancelled"
                elif outcome.watchdog_tripped:
                    disp_state = "failed"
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
            stop_hb.set()
            if hb_thread is not None and hb_thread.is_alive():
                hb_thread.join(timeout=2.0)
            with hb_lock:
                lost_exc = lease_box["lost_error"]
                latest_lease = lease_box["lease"]
            if lost_exc is None:
                store.release_lease(latest_lease, clear_pending=True)

        hop_finished_at = float(clock())
        with hb_lock:
            lost_exc = lease_box["lost_error"]
        if lost_exc is not None or outcome.lease_lost:
            lease_lost_error = (
                lost_exc.to_dict()
                if isinstance(lost_exc, BatonError)
                else {"code": getattr(_errors_mod, "LEASE_LOST", "LEASE_LOST"), "message": "Lease lost during hop execution."}
            )
            iterations.append(
                {
                    "hop": hop,
                    "handoff_id": pending_handoff_id,
                    "creation_tag": creation_tag,
                    "command": cmd,
                    "stdin_used": stdin_text is not None,
                    "returncode": outcome.returncode,
                    "cost_usd": max(0.0, float(outcome.cost_usd)),
                    "cancelled": outcome.cancelled,
                    "lease_lost": True,
                    "error": lease_lost_error,
                    "peak_context_tokens": outcome.peak_context_tokens,
                    "last_context_tokens": outcome.last_context_tokens,
                    "uncached_input_tokens": outcome.uncached_input_tokens,
                    "cache_read_tokens": outcome.cache_read_tokens,
                    "cache_write_tokens": outcome.cache_write_tokens,
                    "cache_semantics": outcome.cache_semantics,
                    "gate_action": outcome.gate_action,
                    "observations_count": outcome.observations_count,
                    "billing_input_tokens": outcome.billing_input_tokens,
                    "billing_cached_input_tokens": outcome.billing_cached_input_tokens,
                    "billing_output_tokens": outcome.billing_output_tokens,
                    "watchdog_tripped": bool(outcome.watchdog_tripped),
                    "watchdog_reason": outcome.watchdog_reason,
                    "watchdog": outcome.watchdog,
                    "stderr_tail": _tail_text(outcome.stderr, max_chars=2000),
                }
            )
            stop_reason = "lease_lost"
            break

        sig_data: dict[str, Any] | None = None
        if sig_fs.is_file():
            try:
                parsed = json.loads(sig_fs.read_text(encoding="utf-8"))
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
                "stdin_used": stdin_text is not None,
                "returncode": outcome.returncode,
                "cost_usd": step_cost,
                "cancelled": outcome.cancelled,
                "lease_lost": False,
                "peak_context_tokens": outcome.peak_context_tokens,
                "last_context_tokens": outcome.last_context_tokens,
                "uncached_input_tokens": outcome.uncached_input_tokens,
                "cache_read_tokens": outcome.cache_read_tokens,
                "cache_write_tokens": outcome.cache_write_tokens,
                "cache_semantics": outcome.cache_semantics,
                "gate_action": outcome.gate_action,
                "observations_count": outcome.observations_count,
                "billing_input_tokens": outcome.billing_input_tokens,
                "billing_cached_input_tokens": outcome.billing_cached_input_tokens,
                "billing_output_tokens": outcome.billing_output_tokens,
                "watchdog_tripped": bool(outcome.watchdog_tripped),
                "watchdog_reason": outcome.watchdog_reason,
                "watchdog": outcome.watchdog,
                "stderr_tail": _tail_text(outcome.stderr, max_chars=2000),
            }
        )

        # Guard 1: User cancellation, watchdog trip, or non-zero exit strictly blocks continuation
        if outcome.cancelled or outcome.returncode == 130:
            stop_reason = "user_cancelled"
            break
        if outcome.watchdog_tripped:
            stop_reason = str(outcome.watchdog_reason or "watchdog_tripped")
            break
        if outcome.returncode != 0:
            stop_reason = "non_zero_exit"
            break

        # Guard 2: Check for terminal closeout in store if no fresh signal was emitted
        sig_id_candidate = str(sig_data.get("signal_id") or "").strip() if sig_data is not None else ""
        sig_missing_or_stale = (not sig_fs.is_file()) or (bool(sig_id_candidate) and sig_id_candidate in seen_signal_ids)
        if sig_missing_or_stale:
            post_hop_latest = _latest_handoff_compat(store, ws_key)
            if post_hop_latest is not None and str(post_hop_latest["handoff_id"]) != pre_hop_latest_id:
                try:
                    _, latest_manifest = store.load_verified_payload(post_hop_latest)
                except BatonError:
                    latest_manifest = None
                if isinstance(latest_manifest, dict):
                    reason = str(latest_manifest.get("auto_relay_reason") or "")
                    if latest_manifest.get("auto_relay_allowed") is False and reason.startswith("terminal_override:"):
                        term_state = reason.split(":", 1)[1].strip()
                        if re.match(r"^[A-Za-z0-9_.-]{1,32}$", term_state):
                            iterations[-1]["handoff_id"] = str(post_hop_latest["handoff_id"])
                            if sig_fs.is_file():
                                try:
                                    sig_fs.unlink(missing_ok=True)
                                except OSError:
                                    pass
                            stop_reason = f"terminal_{term_state}"
                            break

        # Guard 2b: Unique .handoff_ready.json signal must exist in state_dir and validate
        if not sig_fs.is_file():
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

        # Guard 3: Verify handoff exists in 'ready' (or verified terminal) state and allows auto_relay
        try:
            record = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=next_hid)
            _, manifest = store.load_verified_payload(record)
        except BatonError:
            stop_reason = "handoff_not_ready"
            break

        sig_term = str(sig_data.get("terminal_state") or "").strip()
        manifest_reason = str(manifest.get("auto_relay_reason") or "")
        manifest_term = (
            manifest_reason.split(":", 1)[1].strip()
            if manifest_reason.startswith("terminal_override:")
            else ""
        )
        term_state = manifest_term or (sig_term if manifest.get("auto_relay_allowed") is False else "")
        if manifest.get("auto_relay_allowed") is False and term_state and re.match(r"^[A-Za-z0-9_.-]{1,32}$", term_state):
            iterations[-1]["handoff_id"] = next_hid
            try:
                sig_fs.unlink(missing_ok=True)
            except OSError:
                pass
            stop_reason = f"terminal_{term_state}"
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
        try:
            sig_fs.unlink(missing_ok=True)
        except OSError:
            pass
        if cooldown_seconds > 0.0:
            elapsed = max(0.0, float(clock()) - hop_finished_at)
            if elapsed < cooldown_seconds:
                sleep_fn(cooldown_seconds - elapsed)

        pending_handoff_id = next_hid
        current_prompt = _build_continuation_prompt(
            next_hid,
            worktree=resolved_wt,
            state_dir=store.state_dir,
            python_exe=python_exe,
            baton_pyz=baton_pyz,
            run_id=active_run_id,
        )

    peak_tokens = [it["peak_context_tokens"] for it in iterations if it.get("peak_context_tokens") is not None]
    last_tokens = [it["last_context_tokens"] for it in iterations if it.get("last_context_tokens") is not None]
    tripped_it = next((it for it in iterations if it.get("watchdog_tripped")), None)
    tripped_wd = tripped_it.get("watchdog") if isinstance(tripped_it, dict) and isinstance(tripped_it.get("watchdog"), dict) else None
    is_clean_stop = stop_reason in clean_stop_reasons or stop_reason.startswith("terminal_")
    return {
        "ok": is_clean_stop,
        "dry_run": False,
        "run_id": active_run_id,
        "workspace_key": ws_key,
        "runner": runner,
        "signal_path": str(sig_path),
        "iterations": iterations,
        "total_cost_usd": round(total_cost_usd, 6),
        "seen_signal_ids": sorted(seen_signal_ids),
        "peak_context_tokens": max(peak_tokens) if peak_tokens else None,
        "last_context_tokens": last_tokens[-1] if last_tokens else None,
        "lease_lost_error": lease_lost_error,
        "watchdog": {
            "config": effective_wd.to_dict(),
            "tripped": tripped_it is not None,
            "tripped_hop": tripped_it.get("hop") if tripped_it is not None else None,
            "reason": tripped_it.get("watchdog_reason") if tripped_it is not None else None,
            "detail": tripped_wd.get("detail") if tripped_wd is not None else None,
        },
        "gate_policy": effective_policy.to_dict(),
        "stop_reason": stop_reason,
        "refused_restart": not is_clean_stop,
    }


def _parse_cmd_template(raw_json: str | None) -> list[str] | None:
    if raw_json is None:
        return None
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValidationError("INVALID_RUNNER_TEMPLATE", f"Invalid --runner-cmd-template JSON: {exc}") from exc
    if not isinstance(parsed, list) or not parsed or not all(isinstance(x, str) and x for x in parsed):
        raise ValidationError("INVALID_RUNNER_TEMPLATE", "--runner-cmd-template must be a non-empty JSON string array.")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay explicit T2 headless continuation runner")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Target worktree root")
    parser.add_argument("--state-dir", type=Path, default=None, help="Override user-local state directory")
    parser.add_argument("--runner", required=True, choices=sorted(list(RUNNER_TEMPLATES.keys()) + ["custom"]))
    parser.add_argument("--runner-cmd-template", default=None, help="Trusted JSON argv template array")
    parser.add_argument("--stdin-prompt", action="store_true", help="Pass prompt via UTF-8 stdin")
    parser.add_argument("--prompt", required=True, help="Initial prompt for the first headless invocation")
    parser.add_argument("--allow-headless-exec", action="store_true", help="Explicit opt-in for headless spawns")
    parser.add_argument("--max-batons", type=int, default=5)
    parser.add_argument("--max-cost-usd", type=float, default=5.0)
    parser.add_argument("--cooldown-seconds", type=float, default=2.0)
    parser.add_argument("--lease-ttl-seconds", type=float, default=30.0)
    parser.add_argument("--heartbeat-interval-seconds", type=float, default=10.0)
    parser.add_argument("--inject-bootstrap-prompt", action="store_true")
    parser.add_argument("--usage-log", type=Path, default=None, help="Optional JSONL telemetry log to tail")
    parser.add_argument("--dsh-sessions-dir", type=Path, default=None, help="Optional .dsh/sessions directory")
    parser.add_argument("--codex-sessions-dir", type=Path, default=None, help="Optional CODEX_HOME/sessions directory")
    parser.add_argument("--hop-timeout-seconds", type=float, default=None, help="Per-hop wall-clock timeout in seconds")
    parser.add_argument("--idle-timeout-seconds", type=float, default=None, help="No-output/telemetry idle timeout in seconds")
    parser.add_argument(
        "--watermark-early-stop",
        choices=sorted(WATCHDOG_EARLY_STOP_MODES),
        default="off",
        help="Early-stop mode when live telemetry reaches gate thresholds",
    )
    parser.add_argument("--watermark-grace-seconds", type=float, default=0.0, help="Grace window before watermark kill")
    parser.add_argument("--terminate-grace-seconds", type=float, default=1.5, help="Grace window before force-killing tree")
    parser.add_argument("--gate-profile", default=None, help="Named gate_policy profile (e.g. shared-64k, codex-272k)")
    parser.add_argument("--quality-budget", type=int, default=None, help="Override cognitive quality budget Q")
    parser.add_argument("--hard-limit", type=int, default=None, help="Override gate hard_limit")
    parser.add_argument("--soft-limit", type=int, default=None, help="Override gate soft_limit")
    parser.add_argument("--lookahead-start", type=int, default=None, help="Override gate lookahead_start")
    parser.add_argument("--context-window", type=int, default=None, help="Override model context_window")
    parser.add_argument("--output-reserve", type=int, default=None, help="Override shared output_reserve")
    parser.add_argument("--compact-limit", type=int, default=None, help="Override host compact_limit C")
    parser.add_argument("--headroom", type=int, default=None, help="Override pack headroom M")
    parser.add_argument("--window-mode", default=None, help="Override window_mode (shared or separate_input)")
    parser.add_argument("--compact-disabled", action="store_true", help="Disable host compaction ceiling C")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    try:
        tpl = _parse_cmd_template(args.runner_cmd_template)
        if args.runner == "custom" and tpl is None:
            raise ValidationError("INVALID_RUNNER_TEMPLATE", "--runner custom requires --runner-cmd-template.")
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
            lease_ttl_seconds=float(args.lease_ttl_seconds),
            heartbeat_interval_seconds=float(args.heartbeat_interval_seconds),
            runner_cmd_template=tpl,
            use_stdin=True if args.stdin_prompt else None,
            inject_bootstrap_prompt=bool(args.inject_bootstrap_prompt),
            usage_log_path=args.usage_log,
            dsh_sessions_dir=args.dsh_sessions_dir,
            codex_sessions_dir=args.codex_sessions_dir,
            hop_timeout_seconds=args.hop_timeout_seconds,
            idle_timeout_seconds=args.idle_timeout_seconds,
            watermark_early_stop=str(args.watermark_early_stop),
            watermark_grace_seconds=float(args.watermark_grace_seconds),
            terminate_grace_seconds=float(args.terminate_grace_seconds),
            gate_profile=args.gate_profile,
            gate_quality_budget=args.quality_budget,
            gate_hard_limit=args.hard_limit,
            gate_soft_limit=args.soft_limit,
            gate_lookahead_start=args.lookahead_start,
            gate_context_window=args.context_window,
            gate_output_reserve=args.output_reserve,
            gate_compact_limit=args.compact_limit,
            gate_headroom=args.headroom,
            gate_window_mode=args.window_mode,
            gate_compact_disabled=True if args.compact_disabled else None,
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
