# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Universal T1 lifecycle hook adapter for Claude Code, Gemini CLI, Codex CLI, and dsh."""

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
        repo_root / "scripts",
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
import baton_core.context_gate as _cg_mod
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
_CACHE_ALIAS = {"inclusive": "included_in_input", "exclusive": "excluded_from_input"}


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def _normalize_cache_semantics(raw: Any) -> str:
    val = str(raw or "").strip()
    val = _CACHE_ALIAS.get(val, val)
    return val if val in CACHE_SEMANTICS else "unknown"


def _tail_jsonl_dicts(log_path: Path) -> list[dict[str, Any]]:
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
    rows: list[dict[str, Any]] = []
    for raw_line in raw_tail.splitlines():
        if not raw_line or len(raw_line) > MAX_GATE_LINE_BYTES:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def extract_codex_usage_observation(event: Mapping[str, Any]) -> UsageObservation | None:
    """Extract single-turn Codex usage; never add cached_input_tokens or use total_token_usage."""
    core_fn = getattr(_cg_mod, "extract_codex_usage_observation", None)
    if core_fn is not None:
        return core_fn(event)

    raw_scope = str(event.get("usage_scope") or "").strip()
    if raw_scope == "cumulative":
        return None

    # Locate single-turn usage mapping from app-server, rollout, or cumulative turn.completed
    usage: Mapping[str, Any] | None = None
    source = "codex_usage"
    usage_scope = "single_turn"
    confidence = "context_estimated" if event.get("estimated") else "context_exact"
    params = event.get("params") if isinstance(event.get("params"), Mapping) else {}
    tok_usage = (
        params.get("tokenUsage")
        if isinstance(params.get("tokenUsage"), Mapping)
        else params.get("token_usage")
        if isinstance(params.get("token_usage"), Mapping)
        else event.get("tokenUsage")
        if isinstance(event.get("tokenUsage"), Mapping)
        else event.get("token_usage")
        if isinstance(event.get("token_usage"), Mapping)
        else None
    )
    if tok_usage is not None or event.get("method") == "thread/tokenUsage/updated":
        if isinstance(tok_usage, Mapping) and isinstance(tok_usage.get("last"), Mapping):
            usage = tok_usage["last"]
            source = "codex_app_server"
        elif isinstance(tok_usage, Mapping) and isinstance(tok_usage.get("last_token_usage"), Mapping):
            usage = tok_usage["last_token_usage"]
            source = "codex_app_server"
        else:
            return None
    elif event.get("type") == "event_msg" or isinstance(event.get("payload"), Mapping):
        payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        if payload.get("type") not in (None, "token_count"):
            return None
        info = payload.get("info") if isinstance(payload.get("info"), Mapping) else {}
        if isinstance(info.get("last_token_usage"), Mapping):
            usage = info["last_token_usage"]
            source = "codex_rollout"
        else:
            return None
    elif isinstance(event.get("info"), Mapping):
        info = event["info"]
        if isinstance(info.get("last_token_usage"), Mapping):
            usage = info["last_token_usage"]
            source = "codex_rollout"
        else:
            return None
    elif isinstance(event.get("last_token_usage"), Mapping):
        usage = event["last_token_usage"]
        source = "codex_rollout"
    elif isinstance(event.get("usage"), Mapping):
        usage = event["usage"]
        if event.get("type") == "turn.completed":
            source = "codex_exec_billing"
            usage_scope = "cumulative"
            confidence = "billing_cumulative"
        else:
            source = "codex_usage"
    elif any(k in event for k in ("input_tokens", "inputTokens")):
        usage = event

    if usage is None:
        return None
    if str(usage.get("usage_scope") or "").strip() == "cumulative":
        return None

    inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("inputTokens"))
    if inp is None or inp < 0:
        return None
    cached = _to_int(
        usage.get("cached_input_tokens")
        if "cached_input_tokens" in usage
        else usage.get("cachedInputTokens")
        if "cachedInputTokens" in usage
        else usage.get("cached_tokens")
    )
    out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("outputTokens"))
    step_idx, parent_id, _ = extract_event_metadata(event)
    raw_req = (
        event.get("requestId")
        or event.get("request_id")
        or event.get("turn_id")
        or params.get("turnId")
        or event.get("id")
    )
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None
    raw_model = event.get("model") or params.get("model") or usage.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    return UsageObservation(
        input_tokens=inp,
        cached_tokens=cached if cached is not None else 0,
        output_tokens=out,
        cache_semantics="included_in_input",
        usage_scope=usage_scope,
        confidence=confidence,
        source=str(event.get("source") or source),
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        request_id=req_id,
        model=model,
    )


def extract_dsh_usage_observation(event: Mapping[str, Any]) -> UsageObservation | None:
    """Extract single-turn dsh camelCase usage with exclusive cache semantics."""
    core_fn = getattr(_cg_mod, "extract_dsh_usage_observation", None)
    if core_fn is not None:
        return core_fn(event)

    raw_scope = str(event.get("usage_scope") or "").strip()
    if raw_scope == "cumulative" or event.get("type") == "assistant/chunk":
        return None

    data_obj = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    if isinstance(data_obj.get("usage"), Mapping):
        usage: Mapping[str, Any] = data_obj["usage"]
    elif isinstance(event.get("usage"), Mapping):
        usage = event["usage"]
    elif any(k in data_obj for k in ("inputTokens", "input_tokens")):
        usage = data_obj
    elif any(k in event for k in ("inputTokens", "input_tokens")):
        usage = event
    else:
        return None

    if str(usage.get("usage_scope") or "").strip() == "cumulative":
        return None

    inp = _to_int(usage.get("inputTokens") if "inputTokens" in usage else usage.get("input_tokens"))
    if inp is None or inp < 0:
        return None
    cache_read = _to_int(
        usage.get("cacheReadTokens")
        if "cacheReadTokens" in usage
        else usage.get("cache_read_tokens")
        if "cache_read_tokens" in usage
        else usage.get("cache_read_input_tokens")
    )
    cache_write = _to_int(
        usage.get("cacheWriteTokens")
        if "cacheWriteTokens" in usage
        else usage.get("cache_write_tokens")
        if "cache_write_tokens" in usage
        else usage.get("cache_creation_input_tokens")
    )
    out = _to_int(usage.get("outputTokens") if "outputTokens" in usage else usage.get("output_tokens"))
    _ = _to_int(usage.get("reasoningTokens") if "reasoningTokens" in usage else usage.get("reasoning_tokens"))
    if cache_read is None and cache_write is None:
        cache_read = 0
        cache_write = 0
    else:
        cache_read = 0 if cache_read is None else cache_read
        cache_write = 0 if cache_write is None else cache_write

    step_idx, parent_id, _ = extract_event_metadata(event)
    raw_req = (
        event.get("requestId")
        or event.get("request_id")
        or event.get("messageId")
        or data_obj.get("messageId")
        or event.get("id")
        or data_obj.get("id")
    )
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None
    raw_model = data_obj.get("model") or event.get("model") or usage.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    return UsageObservation(
        input_tokens=inp,
        cached_tokens=cache_read,
        output_tokens=out,
        cache_semantics="excluded_from_input",
        usage_scope="single_turn",
        confidence="context_estimated" if event.get("estimated") else "context_exact",
        source=str(event.get("source") or "dsh_usage"),
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        cache_creation_tokens=cache_write,
        request_id=req_id,
        model=model,
    )


def _call_core_reader(core_fn: Any, log_path: Path, session_id: str | None, max_points: int) -> list[UsageObservation]:
    import inspect

    kwargs: dict[str, Any] = {}
    try:
        params = inspect.signature(core_fn).parameters
        if "session_id" in params:
            kwargs["session_id"] = session_id
        if "max_points" in params:
            kwargs["max_points"] = max_points
    except (TypeError, ValueError):
        pass
    return list(core_fn(log_path, **kwargs))


def read_codex_rollout_observations(
    log_path: Path,
    session_id: str | None = None,
    *,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of Codex rollout JSONL records using single-turn last_token_usage."""
    core_fn = getattr(_cg_mod, "read_codex_rollout_observations", None)
    if core_fn is not None:
        return _call_core_reader(core_fn, log_path, session_id, max_points)

    records = _tail_jsonl_dicts(log_path)
    if not records:
        return []
    target_sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None
    epoch = 0
    last_epoch = -1
    dedup: dict[str, UsageObservation] = {}
    anon = 0
    for obj in records:
        raw_sid = obj.get("sessionId") or obj.get("session_id") or obj.get("threadId") or obj.get("thread_id")
        if target_sid and isinstance(raw_sid, str) and raw_sid.strip() and raw_sid.strip() != target_sid:
            continue
        payload = obj.get("payload") if isinstance(obj.get("payload"), Mapping) else {}
        if obj.get("type") in ("compacted", "compact_boundary", "thread/compacted") or payload.get("type") == "compacted":
            epoch += 1
            continue
        _, _, is_sub = extract_event_metadata(obj)
        if is_sub:
            continue
        obs = extract_codex_usage_observation(obj)
        if obs is None:
            continue
        obs = UsageObservation(
            input_tokens=obs.input_tokens,
            cached_tokens=obs.cached_tokens,
            output_tokens=obs.output_tokens,
            cache_semantics=obs.cache_semantics,
            usage_scope=obs.usage_scope,
            confidence=obs.confidence,
            source=obs.source,
            step_idx=obs.step_idx,
            parent_conversation_id=obs.parent_conversation_id,
            cache_creation_tokens=obs.cache_creation_tokens,
            request_id=obs.request_id,
            model=obs.model,
            compaction_epoch=epoch,
        )
        if obs.request_id:
            dedup.pop(obs.request_id, None)
            dedup[obs.request_id] = obs
        else:
            anon += 1
            dedup[f"__cx_{anon}"] = obs
        last_epoch = epoch
    if last_epoch < epoch:
        return []
    return list(dedup.values())[-max_points:]


def read_dsh_session_observations(
    log_path: Path,
    session_id: str | None = None,
    *,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of dsh session JSONL records with exclusive camelCase buckets."""
    core_fn = getattr(_cg_mod, "read_dsh_session_observations", None)
    if core_fn is not None:
        return _call_core_reader(core_fn, log_path, session_id, max_points)

    records = _tail_jsonl_dicts(log_path)
    if not records:
        return []
    target_sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None
    epoch = 0
    last_epoch = -1
    dedup: dict[str, UsageObservation] = {}
    anon = 0
    for obj in records:
        raw_sid = obj.get("sessionId") or obj.get("session_id")
        if target_sid and isinstance(raw_sid, str) and raw_sid.strip() and raw_sid.strip() != target_sid:
            continue
        if obj.get("type") in ("compact_boundary", "compaction/end") or obj.get("subtype") == "compact_boundary" or bool(obj.get("isCompactSummary")):
            epoch += 1
            continue
        _, _, is_sub = extract_event_metadata(obj)
        if is_sub:
            continue
        obs = extract_dsh_usage_observation(obj)
        if obs is None:
            continue
        obs = UsageObservation(
            input_tokens=obs.input_tokens,
            cached_tokens=obs.cached_tokens,
            output_tokens=obs.output_tokens,
            cache_semantics=obs.cache_semantics,
            usage_scope=obs.usage_scope,
            confidence=obs.confidence,
            source=obs.source,
            step_idx=obs.step_idx,
            parent_conversation_id=obs.parent_conversation_id,
            cache_creation_tokens=obs.cache_creation_tokens,
            request_id=obs.request_id,
            model=obs.model,
            compaction_epoch=epoch,
        )
        if obs.request_id:
            dedup.pop(obs.request_id, None)
            dedup[obs.request_id] = obs
        else:
            anon += 1
            dedup[f"__dsh_{anon}"] = obs
        last_epoch = epoch
    if last_epoch < epoch:
        return []
    return list(dedup.values())[-max_points:]


def _extract_observation(host: str, event: Mapping[str, Any]) -> tuple[UsageObservation | None, dict[str, Any]]:
    """Parse exact single-turn usage before estimated_tokens; demote byte counts."""
    host_norm = (host or "unknown").strip().lower() or "unknown"
    char_count = _to_int(event.get("char_count") or event.get("transcript_bytes"))

    if host_norm == "codex":
        obs = extract_codex_usage_observation(event)
        if obs is not None and obs.effective_context_tokens() is not None:
            norm = _norm_from_obs(obs)
            if char_count is not None and char_count >= 0:
                norm["advisory_read_bytes"] = char_count
            return obs, norm
        if obs is not None and (obs.confidence == "billing_cumulative" or obs.usage_scope == "cumulative"):
            billing_norm: dict[str, Any] = {
                "value": None,
                "unit": "unknown",
                "source": obs.source,
                "confidence": obs.confidence,
                "cache_semantics": "included_in_input",
                "usage_scope": "cumulative",
                "billing_input_tokens": obs.input_tokens,
                "billing_cached_input_tokens": int(obs.cached_tokens or 0),
                "billing_output_tokens": int(obs.output_tokens or 0),
            }
            if char_count is not None and char_count >= 0:
                billing_norm["advisory_read_bytes"] = char_count
            return None, billing_norm
        raw_scope = str(event.get("usage_scope") or "").strip()
        has_total_only = (
            (
                isinstance(event.get("payload"), Mapping)
                and isinstance(event["payload"].get("info"), Mapping)
                and "total_token_usage" in event["payload"]["info"]
            )
            or (isinstance(event.get("info"), Mapping) and "total_token_usage" in event["info"])
            or (isinstance(event.get("tokenUsage"), Mapping) and "total" in event["tokenUsage"])
            or (
                isinstance(event.get("params"), Mapping)
                and isinstance(event["params"].get("tokenUsage"), Mapping)
                and "total" in event["params"]["tokenUsage"]
            )
        )
        if raw_scope == "cumulative" or has_total_only:
            unk: dict[str, Any] = {
                "value": None,
                "unit": "unknown",
                "source": str(event.get("source") or "codex_cumulative_ignored"),
                "confidence": "unknown",
                "cache_semantics": "included_in_input",
                "usage_scope": "cumulative",
            }
            if char_count is not None and char_count >= 0:
                unk["advisory_read_bytes"] = char_count
            return None, unk

    if host_norm == "dsh":
        obs = extract_dsh_usage_observation(event)
        if obs is not None and obs.effective_context_tokens() is not None:
            norm = _norm_from_obs(obs)
            if char_count is not None and char_count >= 0:
                norm["advisory_read_bytes"] = char_count
            return obs, norm

    usage, envelope = extract_usage_mapping(event)

    raw_scope = str(event.get("usage_scope") or usage.get("usage_scope") or "").strip()
    if raw_scope not in USAGE_SCOPES:
        raw_scope = "single_turn" if (host_norm == "claude" and envelope in ("context_window", "message_usage")) else "unknown"

    raw_cache = _normalize_cache_semantics(event.get("cache_semantics") or usage.get("cache_semantics"))
    if raw_cache == "unknown":
        if host_norm == "claude" and (any(k in usage for k in _CACHE_KEYS) or envelope in ("context_window", "message_usage")):
            raw_cache = "excluded_from_input"
        elif host_norm == "codex":
            raw_cache = "included_in_input"
        elif host_norm == "dsh":
            raw_cache = "excluded_from_input"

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

    raw_path = str(
        tool_input.get("file_path")
        or tool_input.get("path")
        or tool_input.get("absolute_path")
        or payload.get("file_path")
        or ""
    ).strip()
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


def _resolve_worktree_fallback(payload: Mapping[str, Any], worktree: Path | None) -> Path | None:
    if worktree is not None:
        return worktree
    candidates = (
        payload.get("cwd"),
        os.environ.get("GEMINI_PROJECT_DIR"),
        os.environ.get("GEMINI_CWD"),
        os.environ.get("CLAUDE_PROJECT_DIR"),
    )
    for raw in candidates:
        if isinstance(raw, str) and raw.strip():
            try:
                return Path(raw.strip()).expanduser().resolve()
            except OSError:
                return Path(raw.strip()).expanduser()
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


def _gemini_response_stream_open(payload: Mapping[str, Any]) -> bool:
    llm_resp = (
        payload.get("llm_response")
        if isinstance(payload.get("llm_response"), Mapping)
        else payload.get("llmResponse")
        if isinstance(payload.get("llmResponse"), Mapping)
        else {}
    )
    cands = llm_resp.get("candidates")
    if not isinstance(cands, list) or not cands:
        return False
    for item in cands:
        if isinstance(item, Mapping):
            fin = item.get("finishReason") or item.get("finish_reason")
            if isinstance(fin, str) and fin.strip():
                return False
    return True


def _is_synthetic_gemini_req(req_id: str | None) -> bool:
    return bool(req_id and req_id.startswith("gemini_req:"))


def _synthetic_gemini_request_id(llm_req: Mapping[str, Any]) -> str | None:
    if not llm_req:
        return None
    try:
        canonical = json.dumps(llm_req, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"gemini_req:{digest}"


def _extract_gemini_after_model(payload: Mapping[str, Any]) -> tuple[UsageObservation | None, dict[str, Any] | None]:
    llm_req = (
        payload.get("llm_request")
        if isinstance(payload.get("llm_request"), Mapping)
        else payload.get("llmRequest")
        if isinstance(payload.get("llmRequest"), Mapping)
        else {}
    )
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
    cached_raw = _to_int(
        um.get("cachedContentTokenCount")
        if "cachedContentTokenCount" in um
        else um.get("cached_content_token_count")
        if "cached_content_token_count" in um
        else um.get("cachedTokenCount")
        if "cachedTokenCount" in um
        else um.get("cached_tokens")
    )
    cached_toks = max(0, cached_raw) if cached_raw is not None else 0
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
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else _synthetic_gemini_request_id(llm_req)
    raw_model = (
        llm_resp.get("modelVersion")
        or llm_resp.get("model")
        or llm_req.get("model")
        or payload.get("model")
    )
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    obs = UsageObservation(
        input_tokens=prompt_toks,
        cached_tokens=cached_toks,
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


def _read_gemini_observation_records(log_path: Path) -> tuple[list[UsageObservation], dict[str, Any] | None]:
    if not log_path.is_file():
        return [], None
    size = log_path.stat().st_size
    if size <= 0:
        return [], None
    start_offset = max(0, size - MAX_GATE_TAIL_BYTES)
    with log_path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
            fh.readline(MAX_GATE_LINE_BYTES)
        raw_tail = fh.read(MAX_GATE_TAIL_BYTES)

    dedup: dict[str, UsageObservation] = {}
    anon = 0
    open_anon_key: str | None = None
    open_synth_key: str | None = None
    last_record: dict[str, Any] | None = None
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
        cached_raw = _to_int(obj.get("cached_tokens"))
        cached_toks = max(0, cached_raw) if cached_raw is not None else 0
        req_id = str(obj.get("request_id")).strip() if obj.get("request_id") else None
        stream_open = bool(obj.get("stream_open", False))
        obs = UsageObservation(
            input_tokens=inp,
            cached_tokens=cached_toks,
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
            open_anon_key = None
            if _is_synthetic_gemini_req(req_id):
                base = req_id.split("#t", 1)[0]
                if open_synth_key is not None and open_synth_key.split("#t", 1)[0] == base:
                    key = open_synth_key
                elif req_id in dedup:
                    anon += 1
                    key = f"{base}#t{len(dedup) + anon}"
                else:
                    key = req_id
                dedup.pop(key, None)
                dedup[key] = obs
                open_synth_key = key if stream_open else None
            else:
                open_synth_key = None
                dedup.pop(req_id, None)
                dedup[req_id] = obs
        else:
            open_synth_key = None
            if open_anon_key is not None:
                key = open_anon_key
                dedup.pop(key, None)
                dedup[key] = obs
            else:
                anon += 1
                key = f"__g_{anon}"
                dedup[key] = obs
            open_anon_key = key if stream_open else None
        last_record = obj
    return list(dedup.values()), last_record


def _read_gemini_observations(log_path: Path, *, max_points: int = 8) -> list[UsageObservation]:
    obs_list, _ = _read_gemini_observation_records(log_path)
    return obs_list[-max_points:]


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
    effective_wt = _resolve_worktree_fallback(payload, worktree)
    _, _, is_sub = extract_event_metadata(payload)

    if event_name == "AfterModel":
        obs, obs_norm = _extract_gemini_after_model(payload)
        stream_open = _gemini_response_stream_open(payload)
        stored_all, last_rec = _read_gemini_observation_records(log_path)
        stored = stored_all[-8:]
        persisted = False
        deduped = False
        if obs is not None and not is_sub:
            effective_req_id = obs.request_id
            same_as_last = False
            if last_rec is not None:
                last_req = str(last_rec.get("request_id")).strip() if last_rec.get("request_id") else None
                last_open = bool(last_rec.get("stream_open", False))
                if _is_synthetic_gemini_req(obs.request_id):
                    last_base = last_req.split("#t", 1)[0] if last_req else None
                    same_base = last_base == obs.request_id
                    if same_base and last_open:
                        effective_req_id = last_req
                        same_turn = True
                    elif same_base and not last_open:
                        same_metrics = (
                            _to_int(last_rec.get("input_tokens")) == obs.input_tokens
                            and (_to_int(last_rec.get("cached_tokens")) or 0) == int(obs.cached_tokens or 0)
                            and _to_int(last_rec.get("output_tokens")) == obs.output_tokens
                            and (str(last_rec.get("model")).strip() if last_rec.get("model") else None) == obs.model
                        )
                        if same_metrics and not stream_open:
                            effective_req_id = last_req
                            same_turn = True
                        else:
                            effective_req_id = f"{obs.request_id}#t{len(stored_all) + 1}"
                            same_turn = False
                    else:
                        if any(o.request_id == effective_req_id for o in stored_all):
                            effective_req_id = f"{obs.request_id}#t{len(stored_all) + 1}"
                        same_turn = False
                else:
                    same_turn = (
                        (obs.request_id is not None and last_req == obs.request_id)
                        or (obs.request_id is None and last_req is None and last_open)
                    )
                if same_turn:
                    same_as_last = (
                        _to_int(last_rec.get("input_tokens")) == obs.input_tokens
                        and (_to_int(last_rec.get("cached_tokens")) or 0) == int(obs.cached_tokens or 0)
                        and _to_int(last_rec.get("output_tokens")) == obs.output_tokens
                        and (str(last_rec.get("model")).strip() if last_rec.get("model") else None) == obs.model
                        and last_open == stream_open
                    )
            if effective_req_id != obs.request_id:
                obs = UsageObservation(
                    input_tokens=obs.input_tokens,
                    cached_tokens=obs.cached_tokens,
                    output_tokens=obs.output_tokens,
                    cache_semantics=obs.cache_semantics,
                    usage_scope=obs.usage_scope,
                    confidence=obs.confidence,
                    source=obs.source,
                    step_idx=obs.step_idx,
                    parent_conversation_id=obs.parent_conversation_id,
                    cache_creation_tokens=obs.cache_creation_tokens,
                    request_id=effective_req_id,
                    model=obs.model,
                )
            if same_as_last:
                deduped = True
            else:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                rec = {
                    "recorded_at": utc_now_iso(),
                    "stepIdx": obs.step_idx,
                    "request_id": obs.request_id,
                    "model": obs.model,
                    "input_tokens": obs.input_tokens,
                    "cached_tokens": int(obs.cached_tokens or 0),
                    "output_tokens": obs.output_tokens,
                    "stream_open": stream_open,
                    "source": obs.source,
                }
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=True) + "\n")
                persisted = True
                if stored:
                    last_open = bool(last_rec.get("stream_open", False)) if last_rec is not None else False
                    fold_prev = (
                        (obs.request_id is not None and stored[-1].request_id == obs.request_id)
                        or (obs.request_id is None and stored[-1].request_id is None and last_open)
                    )
                    if fold_prev:
                        stored[-1] = obs
                    else:
                        stored.append(obs)
                else:
                    stored.append(obs)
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
        resp: dict[str, Any] = {
            "decision": "allow",
            "hook_event": "AfterModel",
            "persisted": persisted,
            "stream_open": stream_open,
            "usage": norm,
            "advisory": {"warnings": [warn] if warn else [], "gate": gate},
        }
        if deduped:
            resp["deduped"] = True
        return resp

    stored_obs = _read_gemini_observations(log_path)
    norm, gate, usage_warn = _evaluate_usage_advisory(
        "gemini", payload, store=store, extra_observations=stored_obs
    )

    if event_name in ("BeforeTool", "AfterTool", "BeforeAgent"):
        read_adv = _build_read_advisory(payload, effective_wt) if event_name in ("BeforeTool", "AfterTool") else None
        warnings = [w for w in (read_adv, usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": event_name}
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        resp = {
            "decision": "allow",
            "hookSpecificOutput": hook_out,
            "model_visible_injection": event_name in ("AfterTool", "BeforeAgent"),
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }
        return resp

    if event_name == "AfterAgent":
        stop_active = bool(payload.get("stop_hook_active"))
        if stop_active:
            return {
                "decision": "allow",
                "action": "noop",
                "reason": "stop_hook_active",
                "hook_event": "AfterAgent",
                "lifecycle_boundary": "final_model_response",
                "is_process_exit": False,
                "auto_relay_triggered": False,
                "model_visible_injection": False,
                "stop_hook_active": True,
                "usage": norm,
                "advisory": {"warnings": [], "gate": gate},
            }
        warnings = [usage_warn] if usage_warn else []
        return {
            "decision": "allow",
            "hook_event": "AfterAgent",
            "lifecycle_boundary": "final_model_response",
            "is_process_exit": False,
            "auto_relay_triggered": False,
            "model_visible_injection": False,
            "stop_hook_active": False,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    return {
        "decision": "allow",
        "action": "noop",
        "reason": f"unsupported_event:{event_name}",
    }


def _resolve_codex_log_path(payload: Mapping[str, Any]) -> Path | None:
    raw = payload.get("rollout_path") or payload.get("rolloutPath") or payload.get("transcript_path") or payload.get("transcriptPath")
    if isinstance(raw, str) and raw.strip():
        return Path(raw.strip())
    return None


def _resolve_dsh_log_path(payload: Mapping[str, Any], worktree: Path | None) -> Path | None:
    raw = payload.get("session_log_path") or payload.get("sessionLogPath") or payload.get("transcript_path") or payload.get("transcriptPath")
    if isinstance(raw, str) and raw.strip():
        return Path(raw.strip())
    sess_dir_raw = payload.get("dsh_sessions_dir") or payload.get("sessions_dir")
    sess_dir = Path(str(sess_dir_raw).strip()) if isinstance(sess_dir_raw, str) and str(sess_dir_raw).strip() else None
    if sess_dir is None and worktree is not None and (worktree / ".dsh" / "sessions").is_dir():
        sess_dir = worktree / ".dsh" / "sessions"
    if sess_dir is None or not sess_dir.is_dir():
        return None
    sid = payload.get("session_id") or payload.get("sessionId")
    if isinstance(sid, str) and sid.strip():
        cand = sess_dir / f"{sid.strip()}.jsonl"
        if cand.is_file():
            return cand
    candidates = sorted(sess_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def handle_codex_hook(
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Handle Codex CLI T1 hook events without blocking or double-counting cache."""
    rollout_obs: list[UsageObservation] = []
    log_path = _resolve_codex_log_path(payload)
    if log_path is not None:
        sid = payload.get("session_id") or payload.get("sessionId") or payload.get("thread_id") or payload.get("threadId")
        rollout_obs = read_codex_rollout_observations(
            log_path,
            session_id=str(sid).strip() if isinstance(sid, str) and sid.strip() else None,
            max_points=8,
        )

    norm, gate, usage_warn = _evaluate_usage_advisory(
        "codex", payload, store=store, extra_observations=rollout_obs
    )

    if event_name in ("PreToolUse", "BeforeTool", "PostToolUse", "AfterTool", "BeforeAgent"):
        read_adv = _build_read_advisory(payload, worktree) if event_name in ("PreToolUse", "BeforeTool", "PostToolUse", "AfterTool") else None
        warnings = [w for w in (read_adv, usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": event_name}
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        return {
            "continue": True,
            "decision": "allow",
            "hook_event": event_name,
            "hookSpecificOutput": hook_out,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    if event_name in ("Stop", "AfterAgent"):
        if bool(payload.get("stop_hook_active")):
            return {
                "continue": True,
                "decision": "allow",
                "stop_hook_active": True,
                "action": "noop",
                "blocked": False,
                "reason": "stop_hook_active_loop_guard",
            }
        warnings = [usage_warn] if usage_warn else []
        out: dict[str, Any] = {
            "continue": True,
            "decision": "allow",
            "stop_hook_active": False,
            "action": "allow",
            "blocked": False,
            "hook_event": event_name,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }
        if warnings:
            out["systemMessage"] = warnings[0]
        return out

    warnings = [usage_warn] if usage_warn else []
    return {
        "continue": True,
        "decision": "allow",
        "hook_event": event_name,
        "action": "allow",
        "blocked": False,
        "usage": norm,
        "advisory": {"warnings": warnings, "gate": gate},
    }


def handle_dsh_hook(
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Handle dsh CLI T1 hook events with exclusive camelCase cache semantics."""
    sess_obs: list[UsageObservation] = []
    log_path = _resolve_dsh_log_path(payload, worktree)
    if log_path is not None:
        sid = payload.get("session_id") or payload.get("sessionId")
        sess_obs = read_dsh_session_observations(
            log_path,
            session_id=str(sid).strip() if isinstance(sid, str) and sid.strip() else None,
            max_points=8,
        )

    norm, gate, usage_warn = _evaluate_usage_advisory(
        "dsh", payload, store=store, extra_observations=sess_obs
    )

    if event_name in ("PreToolUse", "BeforeTool", "PostToolUse", "AfterTool", "BeforeAgent"):
        read_adv = _build_read_advisory(payload, worktree) if event_name in ("PreToolUse", "BeforeTool", "PostToolUse", "AfterTool") else None
        warnings = [w for w in (read_adv, usage_warn) if w]
        hook_out: dict[str, Any] = {"hookEventName": event_name}
        if warnings:
            hook_out["additionalContext"] = " | ".join(warnings)
        return {
            "continue": True,
            "decision": "allow",
            "hook_event": event_name,
            "hookSpecificOutput": hook_out,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }

    if event_name in ("Stop", "AfterAgent"):
        if bool(payload.get("stop_hook_active")):
            return {
                "continue": True,
                "decision": "allow",
                "stop_hook_active": True,
                "action": "noop",
                "blocked": False,
                "reason": "stop_hook_active_loop_guard",
            }
        warnings = [usage_warn] if usage_warn else []
        out: dict[str, Any] = {
            "continue": True,
            "decision": "allow",
            "stop_hook_active": False,
            "action": "allow",
            "blocked": False,
            "hook_event": event_name,
            "usage": norm,
            "advisory": {"warnings": warnings, "gate": gate},
        }
        if warnings:
            out["systemMessage"] = warnings[0]
        return out

    warnings = [usage_warn] if usage_warn else []
    return {
        "continue": True,
        "decision": "allow",
        "hook_event": event_name,
        "action": "allow",
        "blocked": False,
        "usage": norm,
        "advisory": {"warnings": warnings, "gate": gate},
    }


def handle_hook(
    host: str,
    event_name: str,
    payload: dict[str, Any],
    store: BatonStore | None = None,
    worktree: Path | None = None,
) -> dict[str, Any]:
    """Dispatch a T1 hook event to the matching host handler."""
    host_norm = (host or "").strip().lower()
    if host_norm == "claude":
        return handle_claude_hook(event_name, payload, store, worktree)
    if host_norm == "gemini":
        return handle_gemini_hook(event_name, payload, store, worktree)
    if host_norm == "codex":
        return handle_codex_hook(event_name, payload, store, worktree)
    if host_norm == "dsh":
        return handle_dsh_hook(event_name, payload, store, worktree)
    raise ValueError(f"Unsupported hook host: {host!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baton Relay universal T1 lifecycle hook adapter")
    parser.add_argument("--host", required=True, choices=["claude", "gemini", "codex", "dsh"])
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
    worktree = args.worktree.resolve() if args.worktree is not None else _resolve_worktree_fallback(payload, None)

    result = handle_hook(args.host, args.event, payload, store, worktree)

    sys.stdout.write(json.dumps(result, ensure_ascii=True) + "\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
