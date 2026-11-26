# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Universal T1 lifecycle hook adapter for Claude Code and Gemini CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Mapping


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

from baton_core.constants import (
    CACHE_SEMANTICS,
    EXIT_OK,
    EXIT_VALIDATION,
    MAX_GATE_LINE_BYTES,
    MAX_GATE_TAIL_BYTES,
    USAGE_SCOPES,
)
from baton_core.context_gate import (
    UsageObservation,
    evaluate_context_gate,
    extract_event_metadata,
    extract_usage_mapping,
    read_claude_transcript_observations,
)
from baton_core.gate_policy import resolve_gate_policy
from baton_core.storage import BatonStore, default_state_dir, utc_now_iso

LARGE_READ_BYTES_THRESHOLD = 48 * 1024
LARGE_READ_LINES_THRESHOLD = 500
_READ_TOOL_NAMES = frozenset({"read", "read_file", "view", "view_file", "cat", "grep", "search"})
_CACHE_KEYS = ("cached_tokens", "cache_read_input_tokens", "cache_creation_tokens", "cache_creation_input_tokens")


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def _extract_observation(host: str, event: Mapping[str, Any]) -> tuple[UsageObservation | None, dict[str, Any]]:
    """Parse exact single-turn usage before estimated_tokens; demote byte counts."""
    host_norm = (host or "unknown").strip().lower() or "unknown"
    usage, envelope = extract_usage_mapping(event)

    raw_scope = str(event.get("usage_scope") or usage.get("usage_scope") or "").strip()
    if raw_scope not in USAGE_SCOPES:
        raw_scope = "single_turn" if (host_norm == "claude" and envelope in ("context_window", "message_usage")) else "unknown"

    raw_cache = str(event.get("cache_semantics") or usage.get("cache_semantics") or "").strip()
    if raw_cache not in CACHE_SEMANTICS:
        if host_norm == "claude" and (any(k in usage for k in _CACHE_KEYS) or envelope in ("context_window", "message_usage")):
            raw_cache = "excluded_from_input"
        else:
            raw_cache = "unknown"

    step_idx, parent_id, _ = extract_event_metadata(event)
    msg = event.get("message") if isinstance(event.get("message"), Mapping) else {}
    raw_model = msg.get("model") or event.get("model") or usage.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    raw_req = event.get("requestId") or event.get("request_id") or msg.get("id") or event.get("uuid")
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None

    char_count = _to_int(event.get("char_count") or event.get("transcript_bytes"))
    inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("prompt_tokens"))
    cached = _to_int(usage.get("cached_tokens") if "cached_tokens" in usage else usage.get("cache_read_input_tokens"))
    cache_create = _to_int(
        usage.get("cache_creation_tokens")
        if "cache_creation_tokens" in usage
        else usage.get("cache_creation_input_tokens")
    )
    out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("completion_tokens"))
    if (
        host_norm == "claude"
        and envelope in ("message_usage", "context_window")
        and cached is None
        and cache_create is None
    ):
        cached = 0

    if inp is not None and raw_scope == "single_turn" and raw_cache in ("included_in_input", "excluded_from_input"):
        obs = UsageObservation(
            input_tokens=inp,
            cached_tokens=cached,
            output_tokens=out,
            cache_semantics=raw_cache,
            usage_scope=raw_scope,
            confidence="context_estimated" if event.get("estimated") else "context_exact",
            source=str(event.get("source") or f"{host_norm}_usage"),
            step_idx=step_idx,
            parent_conversation_id=parent_id,
            cache_creation_tokens=cache_create,
            request_id=req_id,
            model=model,
        )
        eff = obs.effective_context_tokens()
        if eff is not None:
            norm: dict[str, Any] = {
                "value": eff,
                "unit": "tokens",
                "source": obs.source,
                "confidence": obs.confidence,
                "cache_semantics": raw_cache,
                "usage_scope": raw_scope,
            }
            if char_count is not None and char_count >= 0:
                norm["advisory_read_bytes"] = char_count
            return obs, norm

    est_tokens = _to_int(event.get("estimated_tokens") or usage.get("estimated_tokens"))
    if est_tokens is None and event.get("confidence") == "context_estimated":
        est_tokens = _to_int(event.get("value") or usage.get("context_tokens"))
    if est_tokens is not None and est_tokens >= 0:
        est_scope = raw_scope if raw_scope != "unknown" else "single_turn"
        if est_scope == "single_turn":
            obs = UsageObservation(
                input_tokens=est_tokens,
                cached_tokens=0,
                output_tokens=out,
                cache_semantics="included_in_input",
                usage_scope="single_turn",
                confidence="context_estimated",
                source=str(event.get("source") or f"{host_norm}_estimated"),
                step_idx=step_idx,
                parent_conversation_id=parent_id,
                request_id=req_id,
                model=model,
            )
            norm = {
                "value": est_tokens,
                "unit": "tokens",
                "source": obs.source,
                "confidence": "context_estimated",
                "cache_semantics": raw_cache,
                "usage_scope": "single_turn",
            }
            if char_count is not None and char_count >= 0:
                norm["advisory_read_bytes"] = char_count
            return obs, norm

    unknown_norm: dict[str, Any] = {
        "value": None,
        "unit": "unknown",
        "source": str(event.get("source") or (f"{host_norm}_advisory_bytes" if char_count is not None else f"{host_norm}_unknown")),
        "confidence": "unknown",
        "cache_semantics": raw_cache,
        "usage_scope": raw_scope,
    }
    if char_count is not None and char_count >= 0:
        unknown_norm["advisory_read_bytes"] = char_count
    return None, unknown_norm


def normalize_usage_event(host: str, event: dict[str, Any]) -> dict[str, Any]:
    """Normalize host telemetry into a strict context occupancy reading."""
    _, norm = _extract_observation(host, event)
    return norm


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


def _state_dir_for_hook(store: BatonStore | None) -> Path:
    return store.state_dir if store is not None else default_state_dir()


def _safe_session_hash(payload: Mapping[str, Any], default_key: str) -> str:
    raw = (
        payload.get("session_id")
        or payload.get("sessionId")
        or payload.get("conversationId")
        or payload.get("conversation_id")
        or default_key
    )
    key = str(raw).strip() or default_key
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _resolve_hook_policy(payload: Mapping[str, Any], store: BatonStore | None):
    session_meta = payload.get("session_metadata") if isinstance(payload.get("session_metadata"), Mapping) else payload
    return resolve_gate_policy(
        state_dir=_state_dir_for_hook(store),
        session_metadata=session_meta,
    )


def _format_gate_warning(action: str, norm: Mapping[str, Any], gate: Mapping[str, Any]) -> str | None:
    if action in ("soft_warn", "soft_handoff", "hard_stop"):
        return (
            f"Context gate advisory ({action}, confidence={norm['confidence']}, "
            f"tokens={gate.get('effective_tokens')}): pack a baton snapshot before context exhaustion."
        )
    return None


def _norm_from_obs(obs: UsageObservation) -> dict[str, Any]:
    eff = obs.effective_context_tokens()
    return {
        "value": eff,
        "unit": "tokens" if eff is not None else "unknown",
        "source": obs.source,
        "confidence": obs.confidence if eff is not None else "unknown",
        "cache_semantics": obs.cache_semantics,
        "usage_scope": obs.usage_scope,
    }


def _evaluate_usage_advisory(
    host: str,
    payload: dict[str, Any],
    *,
    store: BatonStore | None = None,
    extra_observations: list[UsageObservation] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    policy = _resolve_hook_policy(payload, store)
    cur_obs, norm = _extract_observation(host, payload)
    observations: list[UsageObservation] = list(extra_observations or [])
    raw_series = payload.get("observations")
    if not observations and isinstance(raw_series, list):
        for item in raw_series:
            if isinstance(item, Mapping):
                parsed_obs, _ = _extract_observation(host, item)
                if parsed_obs is not None:
                    observations.append(parsed_obs)
    if cur_obs is not None:
        if not observations or not cur_obs.request_id or cur_obs.request_id != observations[-1].request_id:
            observations.append(cur_obs)
    if observations and norm.get("value") is None and "advisory_read_bytes" not in norm:
        norm = _norm_from_obs(observations[-1])
    observations = observations[-8:]

    gate = evaluate_context_gate(
        observations,
        event=payload,
        soft_limit=policy.soft_limit,
        hard_limit=policy.hard_limit,
        lookahead_start=policy.lookahead_start,
    ).to_dict()
    gate["policy"] = policy.to_dict()
    warn = _format_gate_warning(str(gate.get("action") or ""), norm, gate)
    return norm, gate, warn


def _gemini_usage_log_path(store: BatonStore | None, payload: Mapping[str, Any]) -> Path:
    base = _state_dir_for_hook(store) / "gemini"
    return base / f"usage_{_safe_session_hash(payload, '_default_gemini')}.jsonl"


def _extract_gemini_after_model(payload: Mapping[str, Any]) -> tuple[UsageObservation | None, dict[str, Any] | None]:
    llm_resp = (
        payload.get("llm_response")
        if isinstance(payload.get("llm_response"), Mapping)
        else payload.get("llmResponse")
        if isinstance(payload.get("llmResponse"), Mapping)
        else {}
    )
    um = (
        llm_resp.get("usageMetadata")
        if isinstance(llm_resp.get("usageMetadata"), Mapping)
        else llm_resp.get("usage_metadata")
        if isinstance(llm_resp.get("usage_metadata"), Mapping)
        else payload.get("usageMetadata")
        if isinstance(payload.get("usageMetadata"), Mapping)
        else payload.get("usage_metadata")
        if isinstance(payload.get("usage_metadata"), Mapping)
        else {}
    )
    prompt_toks = _to_int(um.get("promptTokenCount") if "promptTokenCount" in um else um.get("prompt_token_count"))
    if prompt_toks is None or prompt_toks < 0:
        return None, None
    out_toks = _to_int(um.get("candidatesTokenCount") if "candidatesTokenCount" in um else um.get("candidates_token_count"))
    step_idx, parent_id, _ = extract_event_metadata(payload)
    raw_req = (
        payload.get("requestId")
        or payload.get("request_id")
        or llm_resp.get("responseId")
        or llm_resp.get("response_id")
        or payload.get("turn_id")
        or payload.get("turnId")
    )
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None
    raw_model = llm_resp.get("modelVersion") or llm_resp.get("model") or payload.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    obs = UsageObservation(
        input_tokens=prompt_toks,
        cached_tokens=0,
        output_tokens=out_toks,
        cache_semantics="included_in_input",
        usage_scope="single_turn",
        confidence="context_exact",
        source="gemini_after_model",
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        request_id=req_id,
        model=model,
    )
    return obs, _norm_from_obs(obs)


def _read_gemini_observations(log_path: Path, *, max_points: int = 8) -> list[UsageObservation]:
    if not log_path.is_file():
        return []
    size = log_path.stat().st_size
    if size <= 0:
        return []
    start_offset = max(0, size - MAX_GATE_TAIL_BYTES)
    with log_path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
            fh.readline(MAX_GATE_LINE_BYTES)
        raw_tail = fh.read(MAX_GATE_TAIL_BYTES)

    dedup: dict[str, UsageObservation] = {}
    anon = 0
    for raw_line in raw_tail.splitlines():
        if not raw_line or len(raw_line) > MAX_GATE_LINE_BYTES:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        inp = _to_int(obj.get("input_tokens"))
        if inp is None:
            continue
        req_id = str(obj.get("request_id")).strip() if obj.get("request_id") else None
        obs = UsageObservation(
            input_tokens=inp,
            cached_tokens=0,
            output_tokens=_to_int(obj.get("output_tokens")),
            cache_semantics="included_in_input",
            usage_scope="single_turn",
            confidence="context_exact",
            source=str(obj.get("source") or "gemini_after_model"),
            step_idx=_to_int(obj.get("stepIdx")),
            request_id=req_id,
            model=str(obj.get("model")).strip() if obj.get("model") else None,
        )
        if req_id:
            dedup.pop(req_id, None)
            dedup[req_id] = obs
        else:
            anon += 1
            dedup[f"__g_{anon}"] = obs
    return list(dedup.values())[-max_points:]


def handle_claude_hook(
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Handle Claude Code T1 hooks (PreToolUse, Stop) without blocking or hard-killing."""
    transcript_obs: list[UsageObservation] = []
    raw_tp = payload.get("transcript_path") or payload.get("transcriptPath")
    if isinstance(raw_tp, str) and raw_tp.strip():
        sid = payload.get("session_id") or payload.get("sessionId")
        transcript_obs = read_claude_transcript_observations(
            Path(raw_tp.strip()),
            session_id=str(sid).strip() if isinstance(sid, str) and sid.strip() else None,
            max_points=8,
        )

    norm, gate, usage_warn = _evaluate_usage_advisory(
        "claude", payload, store=store, extra_observations=transcript_obs
    )

    if event_name == "PreToolUse":
        warnings = [w for w in (_build_read_advisory(payload, worktree), usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": "PreToolUse"}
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
    """Handle Gemini CLI T1 hooks (BeforeTool, AfterModel, AfterTool, BeforeAgent, AfterAgent)."""
    log_path = _gemini_usage_log_path(store, payload)
    _, _, is_sub = extract_event_metadata(payload)

    if event_name == "AfterModel":
        obs, obs_norm = _extract_gemini_after_model(payload)
        stored = _read_gemini_observations(log_path)
        persisted = False
        if obs is not None and not is_sub:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "recorded_at": utc_now_iso(),
                "stepIdx": obs.step_idx,
                "request_id": obs.request_id,
                "model": obs.model,
                "input_tokens": obs.input_tokens,
                "output_tokens": obs.output_tokens,
                "source": obs.source,
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=True) + "\n")
            persisted = True
            if not stored or not obs.request_id or obs.request_id != stored[-1].request_id:
                stored.append(obs)
            else:
                stored[-1] = obs
            stored = stored[-8:]
        policy = _resolve_hook_policy(payload, store)
        gate = evaluate_context_gate(
            stored,
            event=payload,
            soft_limit=policy.soft_limit,
            hard_limit=policy.hard_limit,
            lookahead_start=policy.lookahead_start,
        ).to_dict()
        gate["policy"] = policy.to_dict()
        norm = obs_norm if obs_norm is not None else (
            _norm_from_obs(stored[-1]) if stored else _extract_observation("gemini", payload)[1]
        )
        warn = _format_gate_warning(str(gate.get("action") or ""), norm, gate)
        return {
            "decision": "allow",
            "hook_event": "AfterModel",
            "persisted": persisted,
            "usage": norm,
            "advisory": {"warnings": [warn] if warn else [], "gate": gate},
        }

    stored_obs = _read_gemini_observations(log_path)
    norm, gate, usage_warn = _evaluate_usage_advisory(
        "gemini", payload, store=store, extra_observations=stored_obs
    )

    if event_name in ("BeforeTool", "AfterTool", "BeforeAgent"):
        read_adv = _build_read_advisory(payload, worktree) if event_name in ("BeforeTool", "AfterTool") else None
        warnings = [w for w in (read_adv, usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": event_name}
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        resp: dict[str, Any] = {
            "decision": "allow",
            "hookSpecificOutput": hook_out,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }
        if event_name in ("AfterTool", "BeforeAgent"):
            resp["model_visible_injection"] = True
        return resp

    if event_name == "AfterAgent":
        warnings = [usage_warn] if usage_warn else []
        return {
            "decision": "allow",
            "hook_event": "AfterAgent",
            "lifecycle_boundary": "final_model_response",
            "is_process_exit": False,
            "auto_relay_triggered": False,
            "model_visible_injection": False,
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
