# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Universal T1 lifecycle hook adapter for Claude Code and Gemini CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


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

from baton_core.constants import CACHE_SEMANTICS, EXIT_OK, EXIT_VALIDATION, USAGE_SCOPES
from baton_core.context_gate import UsageObservation, evaluate_context_gate
from baton_core.storage import BatonStore

LARGE_READ_BYTES_THRESHOLD = 48 * 1024
LARGE_READ_LINES_THRESHOLD = 500
_READ_TOOL_NAMES = frozenset({"read", "read_file", "view", "view_file", "cat", "grep", "search"})


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def normalize_usage_event(host: str, event: dict[str, Any]) -> dict[str, Any]:
    """Normalize host telemetry into a strict context occupancy reading.

    Distinguishes context_exact, context_estimated, and unknown without
    ever guessing cumulative totals as single-turn context occupancy.
    """
    host_norm = (host or "unknown").strip().lower() or "unknown"
    usage = event.get("usage") if isinstance(event.get("usage"), dict) else event

    raw_scope = str(event.get("usage_scope") or usage.get("usage_scope") or "unknown").strip()
    usage_scope = raw_scope if raw_scope in USAGE_SCOPES else "unknown"

    raw_cache = str(event.get("cache_semantics") or usage.get("cache_semantics") or "").strip()
    if raw_cache not in CACHE_SEMANTICS:
        if host_norm == "claude" and ("cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage):
            raw_cache = "excluded_from_input"
        else:
            raw_cache = "unknown"

    est_tokens = _to_int(event.get("estimated_tokens") or usage.get("estimated_tokens"))
    if est_tokens is None and event.get("confidence") == "context_estimated":
        est_tokens = _to_int(event.get("value") or usage.get("context_tokens"))
    if est_tokens is not None and est_tokens >= 0:
        est_scope = usage_scope if usage_scope != "unknown" else "single_turn"
        if est_scope == "single_turn":
            return {
                "value": est_tokens,
                "unit": "tokens",
                "source": str(event.get("source") or f"{host_norm}_estimated"),
                "confidence": "context_estimated",
                "cache_semantics": raw_cache,
                "usage_scope": est_scope,
            }

    char_count = _to_int(event.get("char_count") or event.get("transcript_bytes"))
    if char_count is not None and char_count > 0:
        return {
            "value": max(1, char_count // 4),
            "unit": "tokens",
            "source": str(event.get("source") or f"{host_norm}_char_estimate"),
            "confidence": "context_estimated",
            "cache_semantics": "unknown",
            "usage_scope": "single_turn",
        }

    inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("prompt_tokens"))
    cached = _to_int(
        usage.get("cached_tokens")
        if "cached_tokens" in usage
        else usage.get("cache_read_input_tokens")
    )
    out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("completion_tokens"))

    if inp is not None and usage_scope == "single_turn" and raw_cache in ("included_in_input", "excluded_from_input"):
        obs = UsageObservation(
            input_tokens=inp,
            cached_tokens=cached,
            output_tokens=out,
            cache_semantics=raw_cache,
            usage_scope=usage_scope,
            confidence="context_estimated" if event.get("estimated") else "context_exact",
            source=str(event.get("source") or f"{host_norm}_usage"),
        )
        eff = obs.effective_context_tokens()
        if eff is not None:
            return {
                "value": eff,
                "unit": "tokens",
                "source": obs.source,
                "confidence": obs.confidence,
                "cache_semantics": raw_cache,
                "usage_scope": usage_scope,
            }

    return {
        "value": None,
        "unit": "unknown",
        "source": str(event.get("source") or f"{host_norm}_unknown"),
        "confidence": "unknown",
        "cache_semantics": raw_cache,
        "usage_scope": usage_scope,
    }


def _build_read_advisory(payload: dict[str, Any], worktree: Path | None) -> str | None:
    tool_name = str(payload.get("tool_name") or payload.get("toolName") or "").strip().lower()
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else (
        payload.get("toolInput") if isinstance(payload.get("toolInput"), dict) else {}
    )
    if tool_name and tool_name not in _READ_TOOL_NAMES and "read" not in tool_name and "view" not in tool_name:
        return None

    limit_val = _to_int(tool_input.get("limit") or tool_input.get("line_count") or payload.get("limit"))
    start_line = _to_int(tool_input.get("StartLine") or tool_input.get("start_line") or tool_input.get("offset"))
    end_line = _to_int(tool_input.get("EndLine") or tool_input.get("end_line"))
    span = (end_line - start_line + 1) if (start_line is not None and end_line is not None and end_line >= start_line) else None
    effective_lines = span if span is not None else limit_val
    if effective_lines is not None and effective_lines > LARGE_READ_LINES_THRESHOLD:
        return (
            f"Large read advisory: requested {effective_lines} lines (> {LARGE_READ_LINES_THRESHOLD}); "
            "prefer narrow line slices or baton resume --focus to preserve context window."
        )

    explicit_bytes = _to_int(tool_input.get("byte_size") or tool_input.get("bytes") or payload.get("byte_size"))
    if explicit_bytes is not None and explicit_bytes > LARGE_READ_BYTES_THRESHOLD:
        return (
            f"Large read advisory: payload size {explicit_bytes} B (> {LARGE_READ_BYTES_THRESHOLD} B); "
            "consider slicing before full ingestion."
        )

    raw_path = str(tool_input.get("file_path") or tool_input.get("path") or payload.get("file_path") or "").strip()
    if raw_path and worktree is not None and effective_lines is None:
        try:
            wt_root = worktree.resolve()
            cand = Path(raw_path)
            target = cand.resolve() if cand.is_absolute() else (wt_root / cand).resolve()
            target.relative_to(wt_root)
            if target.is_file():
                size = target.stat().st_size
                if size > LARGE_READ_BYTES_THRESHOLD:
                    return (
                        f"Large read advisory: {target.name} is {size} B (> {LARGE_READ_BYTES_THRESHOLD} B); "
                        "pass explicit line range or use baton --focus."
                    )
        except (OSError, ValueError):
            pass
    return None


def _evaluate_usage_advisory(host: str, payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    norm = normalize_usage_event(host, payload)
    observations: list[UsageObservation] = []
    if norm["value"] is not None and norm["usage_scope"] == "single_turn":
        observations.append(
            UsageObservation(
                input_tokens=int(norm["value"]),
                cached_tokens=0,
                output_tokens=None,
                cache_semantics="included_in_input",
                usage_scope="single_turn",
                confidence=norm["confidence"],
                source=norm["source"],
            )
        )
    gate = evaluate_context_gate(observations, event=payload).to_dict()
    warn: str | None = None
    action = gate.get("action")
    if action in ("soft_warn", "soft_handoff", "hard_stop"):
        warn = (
            f"Context gate advisory ({action}, confidence={norm['confidence']}, "
            f"tokens={gate.get('effective_tokens')}): pack a baton snapshot before context exhaustion."
        )
    return norm, gate, warn


def handle_claude_hook(
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Handle Claude Code T1 hooks (PreToolUse, Stop) without blocking or hard-killing."""
    _ = store  # Reserved for read-only inspection; T1 never acquires T2 automation locks.
    norm, gate, usage_warn = _evaluate_usage_advisory("claude", payload)

    if event_name == "PreToolUse":
        warnings = [w for w in (_build_read_advisory(payload, worktree), usage_warn) if w]
        hook_out: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
        }
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        return {
            "continue": True,
            "hookSpecificOutput": hook_out,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    if event_name == "Stop":
        if bool(payload.get("stop_hook_active")):
            return {
                "continue": True,
                "stop_hook_active": True,
                "action": "noop",
                "blocked": False,
                "reason": "stop_hook_active_loop_guard",
            }
        warnings = [usage_warn] if usage_warn else []
        out: dict[str, Any] = {
            "continue": True,
            "stop_hook_active": False,
            "action": "allow",
            "blocked": False,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }
        if warnings:
            out["systemMessage"] = warnings[0]
        return out

    return {
        "continue": True,
        "action": "noop",
        "blocked": False,
        "reason": f"unsupported_event:{event_name}",
    }


def handle_gemini_hook(
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Handle Gemini CLI T1 hooks (BeforeTool, AfterAgent) distinguishing model response vs exit."""
    _ = store
    norm, gate, usage_warn = _evaluate_usage_advisory("gemini", payload)

    if event_name == "BeforeTool":
        warnings = [w for w in (_build_read_advisory(payload, worktree), usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": "BeforeTool"}
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        return {
            "decision": "allow",
            "hookSpecificOutput": hook_out,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    if event_name == "AfterAgent":
        warnings = [usage_warn] if usage_warn else []
        return {
            "decision": "allow",
            "hook_event": "AfterAgent",
            "lifecycle_boundary": "final_model_response",
            "is_process_exit": False,
            "auto_relay_triggered": False,
            "stop_hook_active": bool(payload.get("stop_hook_active")),
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    return {
        "decision": "allow",
        "action": "noop",
        "reason": f"unsupported_event:{event_name}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay universal T1 lifecycle hook adapter")
    parser.add_argument("--host", required=True, choices=["claude", "gemini"])
    parser.add_argument("--event", required=True, help="Hook event name")
    parser.add_argument("--worktree", type=Path, default=None, help="Optional target worktree path")
    parser.add_argument("--state-dir", type=Path, default=None, help="Optional user-local state dir")
    args = parser.parse_args(argv)

    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        payload: dict[str, Any] = {}
    else:
        try:
            parsed = json.loads(raw_stdin)
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"[ERROR:INVALID_JSON] Failed to parse hook stdin JSON: {exc}\n")
            return EXIT_VALIDATION
        if not isinstance(parsed, dict):
            sys.stderr.write("[ERROR:SCHEMA_ERROR] Hook stdin JSON root must be an object.\n")
            return EXIT_VALIDATION
        payload = parsed

    store = BatonStore(state_dir=args.state_dir) if args.state_dir is not None else None
    worktree = args.worktree.resolve() if args.worktree is not None else None

    if args.host == "claude":
        result = handle_claude_hook(args.event, payload, store, worktree)
    else:
        result = handle_gemini_hook(args.event, payload, store, worktree)

    sys.stdout.write(json.dumps(result, ensure_ascii=True) + "\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
