# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Context horizon lookahead gate with explicit cache/scope semantics and bounded tail reading."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .constants import (
    CACHE_SEMANTICS,
    CONTEXT_HORIZON_ALERT_STEPS,
    CONTEXT_RESET_DROP_THRESHOLD,
    DEFAULT_HARD_LIMIT,
    DEFAULT_LOOKAHEAD_START,
    DEFAULT_SOFT_LIMIT,
    MAX_GATE_LINE_BYTES,
    MAX_GATE_TAIL_BYTES,
    USAGE_CONFIDENCE,
    USAGE_SCOPES,
)
from .errors import ValidationError


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


@dataclass(frozen=True)
class UsageObservation:
    """Normalized usage reading emitted by a host adapter."""

    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None
    cache_semantics: str = "unknown"
    usage_scope: str = "unknown"
    confidence: str = "unknown"
    source: str = "unknown"
    step_idx: int | None = None
    parent_conversation_id: str | None = None
    cache_creation_tokens: int | None = None
    request_id: str | None = None
    model: str | None = None
    compaction_epoch: int = 0
    model_context_window: int | None = None

    def effective_context_tokens(self) -> int | None:
        """Compute effective context occupancy without double-counting cached tokens.

        Returns None (unknown) rather than fabricating 0 whenever semantics or
        measurements are incomplete or cumulative-only.
        """
        if self.cache_semantics not in CACHE_SEMANTICS:
            raise ValidationError("INVALID_CACHE_SEMANTICS", f"Unknown cache_semantics: {self.cache_semantics!r}")
        if self.usage_scope not in USAGE_SCOPES:
            raise ValidationError("INVALID_USAGE_SCOPE", f"Unknown usage_scope: {self.usage_scope!r}")
        if self.confidence not in USAGE_CONFIDENCE:
            raise ValidationError("INVALID_CONFIDENCE", f"Unknown confidence: {self.confidence!r}")

        if self.confidence == "billing_cumulative" or self.input_tokens is None or self.usage_scope != "single_turn":
            return None
        if self.cache_semantics in ("included_in_input", "inclusive"):
            return max(0, int(self.input_tokens))
        if self.cache_semantics in ("excluded_from_input", "exclusive"):
            if self.cached_tokens is None and self.cache_creation_tokens is None:
                return None
            return max(
                0,
                int(self.input_tokens)
                + int(self.cached_tokens or 0)
                + int(self.cache_creation_tokens or 0),
            )
        # cache_semantics == "unknown" -> do not guess
        return None


@dataclass(frozen=True)
class GateEvaluation:
    """Result of evaluating context window pressure and lookahead horizon."""

    action: str  # "ok", "soft_warn", "soft_handoff", "hard_stop", "skip_subagent", "unknown"
    confidence: str
    effective_tokens: int | None
    horizon_steps: float | None
    avg_growth_per_step: float | None
    window_reset: bool
    is_subagent: bool
    step_idx: int | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_event_metadata(event: Mapping[str, Any]) -> tuple[int | None, str | None, bool]:
    """Align official stepIdx and top-level parentConversationId metadata."""
    step_raw = event.get("stepIdx")
    if step_raw is None:
        step_raw = event.get("step_index")
    if step_raw is None:
        step_raw = event.get("stepIndex")
    step_idx = int(step_raw) if isinstance(step_raw, (int, float)) and not isinstance(step_raw, bool) else None

    parent = (
        event.get("parentConversationId")
        or event.get("parent_conversation_id")
        or event.get("parent_tool_use_id")
        or event.get("parentToolUseId")
        or event.get("parent")
    )
    parent_str = (str(parent).strip() or None) if parent else None

    nesting = event.get("nesting_depth")
    is_subagent = (
        bool(parent_str)
        or bool(event.get("isSidechain"))
        or bool(event.get("is_sidechain"))
        or (isinstance(nesting, int) and not isinstance(nesting, bool) and nesting >= 1)
    )
    return step_idx, parent_str, is_subagent


def extract_usage_mapping(obj: Mapping[str, Any]) -> tuple[Mapping[str, Any], str]:
    """Resolve nested usage envelopes (context_window.current_usage, message.usage, usage)."""
    cw = obj.get("context_window")
    if isinstance(cw, Mapping) and isinstance(cw.get("current_usage"), Mapping):
        return cw["current_usage"], "context_window"
    msg = obj.get("message")
    if isinstance(msg, Mapping) and isinstance(msg.get("usage"), Mapping):
        return msg["usage"], "message_usage"
    if isinstance(obj.get("usage"), Mapping):
        return obj["usage"], "usage"
    return obj, "top_level"


def _read_tail_raw_records(
    log_path: Path,
    *,
    max_tail_bytes: int = MAX_GATE_TAIL_BYTES,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
) -> list[dict[str, Any]]:
    if not log_path.exists() or not log_path.is_file():
        return []
    file_size = log_path.stat().st_size
    if file_size <= 0:
        return []

    start_offset = max(0, file_size - max_tail_bytes)
    with log_path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
            fh.readline(max_line_bytes)
        raw_tail = fh.read(max_tail_bytes)

    records: list[dict[str, Any]] = []
    for raw_line in raw_tail.splitlines():
        if not raw_line or len(raw_line) > max_line_bytes:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _extract_model_and_req_id(obj: Mapping[str, Any], usage: Mapping[str, Any]) -> tuple[str | None, str | None]:
    msg = obj.get("message") if isinstance(obj.get("message"), Mapping) else {}
    raw_model = msg.get("model") or obj.get("model") or usage.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    raw_req = obj.get("requestId") or obj.get("request_id") or msg.get("id") or obj.get("uuid")
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None
    return model, req_id


def read_tail_jsonl_observations(
    log_path: Path,
    *,
    cache_semantics: str,
    usage_scope: str,
    source: str = "tail_jsonl",
    max_tail_bytes: int = MAX_GATE_TAIL_BYTES,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of JSONL usage records. Missing/corrupt data yields empty list (unknown)."""
    records = _read_tail_raw_records(
        log_path, max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes
    )
    observations: list[UsageObservation] = []
    for obj in records:
        usage, _ = extract_usage_mapping(obj)
        inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("prompt_tokens"))
        if inp is None:
            continue
        cached = _to_int(
            usage.get("cached_tokens") if "cached_tokens" in usage else usage.get("cache_read_input_tokens")
        )
        cache_create = _to_int(
            usage.get("cache_creation_tokens")
            if "cache_creation_tokens" in usage
            else usage.get("cache_creation_input_tokens")
        )
        out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("completion_tokens"))
        step_idx, parent_id, _ = extract_event_metadata(obj)
        model, req_id = _extract_model_and_req_id(obj, usage)
        conf = "context_exact" if (usage_scope == "single_turn" and cache_semantics != "unknown") else "unknown"
        observations.append(
            UsageObservation(
                input_tokens=inp,
                cached_tokens=cached,
                output_tokens=out,
                cache_semantics=cache_semantics,
                usage_scope=usage_scope,
                confidence=conf,
                source=source,
                step_idx=step_idx,
                parent_conversation_id=parent_id,
                cache_creation_tokens=cache_create,
                request_id=req_id,
                model=model,
            )
        )
    return observations[-max_points:]


def read_claude_transcript_observations(
    log_path: Path,
    session_id: str | None = None,
    *,
    max_tail_bytes: int = MAX_GATE_TAIL_BYTES,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of Claude transcript JSONL with dedup, sidechain skip, and compact resets."""
    records = _read_tail_raw_records(
        log_path, max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes
    )
    if not records:
        return []

    target_sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None
    compaction_epoch = 0
    last_usage_epoch = -1
    dedup: dict[str, UsageObservation] = {}
    anon_seq = 0

    for obj in records:
        raw_sid = obj.get("sessionId") or obj.get("session_id")
        if target_sid and isinstance(raw_sid, str) and raw_sid.strip() and raw_sid.strip() != target_sid:
            continue

        if (
            obj.get("type") == "compact_boundary"
            or obj.get("subtype") == "compact_boundary"
            or bool(obj.get("isCompactSummary"))
        ):
            compaction_epoch += 1
            continue

        step_idx, parent_id, is_sub = extract_event_metadata(obj)
        if is_sub:
            continue

        usage, envelope = extract_usage_mapping(obj)
        inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("prompt_tokens"))
        if inp is None:
            continue

        has_cached = "cached_tokens" in usage or "cache_read_input_tokens" in usage
        has_create = "cache_creation_tokens" in usage or "cache_creation_input_tokens" in usage
        cached = _to_int(
            usage.get("cached_tokens") if "cached_tokens" in usage else usage.get("cache_read_input_tokens")
        )
        cache_create = _to_int(
            usage.get("cache_creation_tokens")
            if "cache_creation_tokens" in usage
            else usage.get("cache_creation_input_tokens")
        )
        if not has_cached and not has_create and envelope == "message_usage":
            cached = 0

        out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("completion_tokens"))
        model, req_id = _extract_model_and_req_id(obj, usage)
        raw_scope = str(obj.get("usage_scope") or usage.get("usage_scope") or "single_turn").strip()
        usage_scope = raw_scope if raw_scope in USAGE_SCOPES else "single_turn"
        raw_cache = str(obj.get("cache_semantics") or usage.get("cache_semantics") or "excluded_from_input").strip()
        cache_sem = raw_cache if raw_cache in CACHE_SEMANTICS else "excluded_from_input"

        conf = "context_exact" if (usage_scope == "single_turn" and cache_sem != "unknown") else "unknown"
        obs = UsageObservation(
            input_tokens=inp,
            cached_tokens=cached,
            output_tokens=out,
            cache_semantics=cache_sem,
            usage_scope=usage_scope,
            confidence=conf,
            source="claude_transcript",
            step_idx=step_idx,
            parent_conversation_id=parent_id,
            cache_creation_tokens=cache_create,
            request_id=req_id,
            model=model,
            compaction_epoch=compaction_epoch,
        )
        if req_id:
            dedup.pop(req_id, None)
            dedup[req_id] = obs
        else:
            anon_seq += 1
            dedup[f"__anon_{anon_seq}"] = obs
        last_usage_epoch = compaction_epoch

    if last_usage_epoch < compaction_epoch:
        return []
    return list(dedup.values())[-max_points:]


def extract_claude_stream_observation(event: Mapping[str, Any]) -> UsageObservation | None:
    """Extract single-turn Claude stream-json assistant usage, excluding subagents and result summaries."""
    if str(event.get("type") or "").strip() != "assistant":
        return None
    if str(event.get("usage_scope") or "").strip() == "cumulative":
        return None

    step_idx, parent_id, is_sub = extract_event_metadata(event)
    if is_sub:
        return None

    msg = event.get("message")
    usage: Mapping[str, Any] | None = None
    if isinstance(msg, Mapping):
        if isinstance(msg.get("usage"), Mapping):
            usage = msg["usage"]
    elif msg is None and isinstance(event.get("usage"), Mapping):
        usage = event["usage"]
    if usage is None or str(usage.get("usage_scope") or "").strip() == "cumulative":
        return None

    inp = _to_int(usage.get("input_tokens"))
    if inp is None or inp < 0:
        return None

    has_cached = "cache_read_input_tokens" in usage or "cached_tokens" in usage
    has_create = "cache_creation_input_tokens" in usage or "cache_creation_tokens" in usage
    cached = _to_int(
        usage.get("cache_read_input_tokens") if "cache_read_input_tokens" in usage else usage.get("cached_tokens")
    )
    cache_create = _to_int(
        usage.get("cache_creation_input_tokens")
        if "cache_creation_input_tokens" in usage
        else usage.get("cache_creation_tokens")
    )
    if not has_cached and not has_create:
        cached = 0

    out = _to_int(usage.get("output_tokens"))
    model, req_id = _extract_model_and_req_id(event, usage)
    return UsageObservation(
        input_tokens=inp,
        cached_tokens=cached,
        output_tokens=out,
        cache_semantics="excluded_from_input",
        usage_scope="single_turn",
        confidence="context_exact",
        source="claude_stream_json",
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        cache_creation_tokens=cache_create,
        request_id=req_id,
        model=model,
    )


def extract_claude_result_billing(event: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract cumulative cost and inclusive billing token totals from Claude stream-json result event."""
    if str(event.get("type") or "").strip() != "result":
        return None

    cost_usd: float | None = None
    raw_cost = event.get("total_cost_usd")
    if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool) and float(raw_cost) >= 0.0:
        cost_usd = float(raw_cost)
    elif isinstance(event.get("modelUsage"), Mapping) and event["modelUsage"]:
        total = 0.0
        found_cost = False
        for item in event["modelUsage"].values():
            if not isinstance(item, Mapping):
                continue
            item_cost = item.get("costUSD")
            if isinstance(item_cost, (int, float)) and not isinstance(item_cost, bool) and float(item_cost) >= 0.0:
                total += float(item_cost)
                found_cost = True
        if found_cost:
            cost_usd = total

    billing_input_tokens: int | None = None
    billing_cached_input_tokens: int | None = None
    billing_cache_creation_tokens: int | None = None
    billing_uncached_input_tokens: int | None = None
    billing_output_tokens: int | None = None

    u = event.get("usage")
    if isinstance(u, Mapping):
        raw_inp = _to_int(u.get("input_tokens"))
        if raw_inp is not None and raw_inp >= 0:
            cache_read = _to_int(
                u.get("cache_read_input_tokens") if "cache_read_input_tokens" in u else u.get("cached_tokens")
            )
            cache_create = _to_int(
                u.get("cache_creation_input_tokens")
                if "cache_creation_input_tokens" in u
                else u.get("cache_creation_tokens")
            )
            out = _to_int(u.get("output_tokens"))
            cr_val = int(cache_read or 0)
            cc_val = int(cache_create or 0)
            billing_uncached_input_tokens = raw_inp
            billing_cached_input_tokens = cr_val
            billing_cache_creation_tokens = cc_val
            billing_input_tokens = raw_inp + cc_val + cr_val
            billing_output_tokens = int(out or 0)

    if cost_usd is None and billing_input_tokens is None:
        return None

    return {
        "cost_usd": cost_usd,
        "billing_input_tokens": billing_input_tokens,
        "billing_cached_input_tokens": billing_cached_input_tokens,
        "billing_output_tokens": billing_output_tokens,
        "billing_cache_creation_tokens": billing_cache_creation_tokens,
        "billing_uncached_input_tokens": billing_uncached_input_tokens,
    }


def extract_codex_usage_observation(event: Mapping[str, Any]) -> UsageObservation | None:
    """Extract Codex usage; rollout/app-server are single_turn, turn.completed is billing_cumulative."""
    if str(event.get("usage_scope") or "").strip() == "cumulative":
        return None
    u_map: Mapping[str, Any] | None = None
    source = "codex"
    usage_scope = "single_turn"
    confidence = "context_exact"
    model_ctx_window: int | None = None
    ev_type = str(event.get("type") or "").strip()
    method = str(event.get("method") or "").strip()
    payload_map = event.get("payload") if isinstance(event.get("payload"), Mapping) else None

    if payload_map is not None and (ev_type == "event_msg" or (not ev_type and payload_map.get("type") == "token_count")):
        if payload_map.get("type") not in (None, "token_count"):
            return None
        info = payload_map.get("info")
        if isinstance(info, Mapping) and isinstance(info.get("last_token_usage"), Mapping):
            u_map = info["last_token_usage"]
            model_ctx_window = _to_int(info.get("model_context_window"))
            source = "codex_rollout"
        else:
            return None
    elif isinstance(event.get("info"), Mapping):
        info = event["info"]
        if isinstance(info.get("last_token_usage"), Mapping):
            u_map = info["last_token_usage"]
            model_ctx_window = _to_int(info.get("model_context_window"))
            source = "codex_rollout"
        else:
            return None
    elif isinstance(event.get("last_token_usage"), Mapping):
        u_map = event["last_token_usage"]
        source = "codex_rollout"
    else:
        params = event.get("params") if isinstance(event.get("params"), Mapping) else event
        tu = params.get("tokenUsage") if isinstance(params.get("tokenUsage"), Mapping) else params.get("token_usage")
        if isinstance(tu, Mapping):
            if isinstance(tu.get("last"), Mapping):
                u_map = tu["last"]
                source = "codex_app_server"
            elif isinstance(tu.get("last_token_usage"), Mapping):
                u_map = tu["last_token_usage"]
                source = "codex_app_server"
            else:
                return None
        elif method == "thread/tokenUsage/updated" and isinstance(params.get("last"), Mapping):
            u_map = params["last"]
            source = "codex_app_server"
        elif ev_type == "turn.completed" and isinstance(event.get("usage"), Mapping):
            cand = event["usage"]
            if isinstance(cand.get("total"), Mapping) and "input_tokens" not in cand and "inputTokens" not in cand:
                return None
            u_map = cand
            source = "codex_exec_billing"
            usage_scope = "cumulative"
            confidence = "billing_cumulative"
        else:
            cand = event.get("usage") if isinstance(event.get("usage"), Mapping) else event
            if any(k in event for k in ("total_token_usage", "total")) or any(
                k in cand
                for k in (
                    "total_token_usage",
                    "total",
                    "cacheReadTokens",
                    "cacheWriteTokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                )
            ):
                return None
            if (
                "cached_input_tokens" in cand
                or "cachedInputTokens" in cand
                or str(event.get("host") or event.get("source") or "").startswith("codex")
            ):
                u_map = cand
            else:
                return None

    if str(u_map.get("usage_scope") or "").strip() == "cumulative":
        return None
    inp = _to_int(u_map.get("input_tokens") if "input_tokens" in u_map else u_map.get("inputTokens"))
    if inp is None or inp < 0:
        return None
    cached = _to_int(
        u_map.get("cached_input_tokens")
        if "cached_input_tokens" in u_map
        else (
            u_map.get("cachedInputTokens")
            if "cachedInputTokens" in u_map
            else (u_map.get("cached_tokens") if "cached_tokens" in u_map else u_map.get("cachedTokens"))
        )
    )
    cache_write = _to_int(
        u_map.get("cache_write_input_tokens")
        if "cache_write_input_tokens" in u_map
        else u_map.get("cacheWriteInputTokens")
    )
    out = _to_int(u_map.get("output_tokens") if "output_tokens" in u_map else u_map.get("outputTokens"))
    step_idx, parent_id, _ = extract_event_metadata(event)
    model, req_id = _extract_model_and_req_id(event, u_map)
    return UsageObservation(
        input_tokens=inp,
        cached_tokens=cached,
        output_tokens=out,
        cache_semantics="inclusive",
        usage_scope=usage_scope,
        confidence=confidence,
        source=source,
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        cache_creation_tokens=cache_write,
        request_id=req_id,
        model=model,
        model_context_window=model_ctx_window,
    )


def extract_dsh_usage_observation(event: Mapping[str, Any]) -> UsageObservation | None:
    """Extract single-turn dsh camelCase usage with exclusive cache semantics."""
    ev_type = str(event.get("type") or "").strip()
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    if ev_type == "assistant/chunk" or (ev_type == "status" and data.get("phase") == "step_end"):
        return None
    if str(event.get("usage_scope") or data.get("usage_scope") or "").strip() == "cumulative":
        return None
    if (
        "last_token_usage" in event
        or isinstance(event.get("info"), Mapping)
        or event.get("method") == "thread/tokenUsage/updated"
    ):
        return None
    tu_top = event.get("tokenUsage") if isinstance(event.get("tokenUsage"), Mapping) else None
    if tu_top and isinstance(tu_top.get("last"), Mapping):
        return None

    u_map: Mapping[str, Any] | None = None
    data_msg = data.get("message") if isinstance(data.get("message"), Mapping) else {}
    top_msg = event.get("message") if isinstance(event.get("message"), Mapping) else {}
    payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}

    for cand in (
        data_msg.get("usage"),
        data.get("usage"),
        data.get("tokenUsage"),
        data.get("token_usage"),
        top_msg.get("usage"),
        event.get("usage"),
        event.get("tokenUsage"),
        event.get("token_usage"),
        payload.get("usage"),
        payload.get("tokenUsage"),
        data if "inputTokens" in data else None,
        event if "inputTokens" in event else None,
    ):
        if isinstance(cand, Mapping) and "inputTokens" in cand:
            u_map = cand
            break

    if u_map is None:
        return None
    if "cachedInputTokens" in u_map or "cached_input_tokens" in u_map:
        return None
    if str(u_map.get("usage_scope") or "").strip() == "cumulative":
        return None

    inp = _to_int(u_map.get("inputTokens"))
    if inp is None or inp < 0:
        return None
    has_read = "cacheReadTokens" in u_map
    has_write = "cacheWriteTokens" in u_map
    cached = _to_int(u_map.get("cacheReadTokens"))
    cache_write = _to_int(u_map.get("cacheWriteTokens"))
    if not has_read and not has_write:
        cached = 0
        cache_write = 0
    out = _to_int(u_map.get("outputTokens"))
    if out is None:
        out = _to_int(u_map.get("reasoningTokens"))
    step_idx, parent_id, _ = extract_event_metadata(event)
    if step_idx is None:
        step_idx = _to_int(data.get("step") if data else event.get("step"))
    model, req_id = _extract_model_and_req_id(event, u_map)
    if model is None:
        raw_model = data_msg.get("model") or data.get("model")
        model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    if req_id is None:
        raw_req = data.get("requestId") or data_msg.get("id") or data.get("id")
        req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None
    return UsageObservation(
        input_tokens=inp,
        cached_tokens=cached,
        output_tokens=out,
        cache_semantics="exclusive",
        usage_scope="single_turn",
        confidence="context_exact",
        source="dsh_session",
        step_idx=step_idx,
        parent_conversation_id=parent_id,
        cache_creation_tokens=cache_write,
        request_id=req_id,
        model=model,
    )


def _coerce_codex_records(
    source: Path | str | Iterable[Mapping[str, Any]],
    *,
    max_tail_bytes: int,
    max_line_bytes: int,
) -> list[Mapping[str, Any]]:
    if isinstance(source, (Path, str)):
        return _read_tail_raw_records(
            Path(source), max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes
        )
    return [obj for obj in source if isinstance(obj, Mapping)]


def extract_codex_billing_from_event(event: Mapping[str, Any]) -> dict[str, int] | None:
    """Extract cumulative billing token totals from Codex turn.completed or rollout total_token_usage."""
    u_map: Mapping[str, Any] | None = None
    ev_type = str(event.get("type") or "").strip()
    if ev_type == "turn.completed" and isinstance(event.get("usage"), Mapping):
        u_map = event["usage"]
    else:
        payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        info = payload.get("info") if isinstance(payload.get("info"), Mapping) else (
            event.get("info") if isinstance(event.get("info"), Mapping) else {}
        )
        if isinstance(info.get("total_token_usage"), Mapping):
            u_map = info["total_token_usage"]
    if not isinstance(u_map, Mapping):
        return None
    inp = _to_int(u_map.get("input_tokens") if "input_tokens" in u_map else u_map.get("inputTokens"))
    if inp is None or inp < 0:
        return None
    cached = _to_int(
        u_map.get("cached_input_tokens")
        if "cached_input_tokens" in u_map
        else u_map.get("cachedInputTokens")
    )
    out = _to_int(u_map.get("output_tokens") if "output_tokens" in u_map else u_map.get("outputTokens"))
    return {
        "billing_input_tokens": inp,
        "billing_cached_input_tokens": int(cached or 0),
        "billing_output_tokens": int(out or 0),
    }


def extract_codex_rollout_billing(
    source: Path | str | Iterable[Mapping[str, Any]],
    *,
    max_tail_bytes: int = 2 * 1024 * 1024,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
) -> dict[str, int] | None:
    """Return cumulative billing summary from the latest rollout total_token_usage entry."""
    records = _coerce_codex_records(source, max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes)
    latest: dict[str, int] | None = None
    for obj in records:
        parsed = extract_codex_billing_from_event(obj)
        if parsed is not None:
            latest = parsed
    return latest


def extract_codex_rollout_observations(
    source: Path | str | Iterable[Mapping[str, Any]],
    *,
    max_tail_bytes: int = 2 * 1024 * 1024,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
    max_points: int | None = None,
) -> list[UsageObservation]:
    """Extract deduplicated single-turn context observations from Codex rollout JSONL."""
    records = _coerce_codex_records(source, max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes)
    if not records:
        return []
    compaction_epoch = 0
    last_usage_epoch = -1
    current_model: str | None = None
    dedup: dict[str, UsageObservation] = {}
    anon_seq = 0
    seen_total_keys: set[tuple[Any, ...]] = set()
    prev_last_key: tuple[Any, ...] | None = None

    for obj in records:
        ev_type = str(obj.get("type") or "").strip()
        payload = obj.get("payload") if isinstance(obj.get("payload"), Mapping) else {}
        p_type = str(payload.get("type") or "").strip()
        if (
            ev_type in ("compacted", "context_compacted")
            or p_type in ("compacted", "context_compacted")
            or obj.get("method") == "thread/compacted"
        ):
            compaction_epoch += 1
            prev_last_key = None
            continue
        if ev_type in ("turn_context", "session_meta") and isinstance(payload.get("model"), str):
            current_model = payload["model"].strip() or current_model
        _, _, is_sub = extract_event_metadata(obj)
        if is_sub:
            continue
        obs = extract_codex_usage_observation(obj)
        if obs is None or obs.usage_scope != "single_turn":
            continue

        info = payload.get("info") if isinstance(payload.get("info"), Mapping) else (
            obj.get("info") if isinstance(obj.get("info"), Mapping) else {}
        )
        total_u = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), Mapping) else None
        if isinstance(total_u, Mapping) and any(
            k in total_u for k in ("input_tokens", "inputTokens", "total_tokens")
        ):
            tot_key = (
                "total",
                compaction_epoch,
                _to_int(total_u.get("input_tokens") if "input_tokens" in total_u else total_u.get("inputTokens")),
                _to_int(
                    total_u.get("cached_input_tokens")
                    if "cached_input_tokens" in total_u
                    else total_u.get("cachedInputTokens")
                ),
                _to_int(total_u.get("output_tokens") if "output_tokens" in total_u else total_u.get("outputTokens")),
                _to_int(total_u.get("reasoning_output_tokens")),
                obs.input_tokens,
                obs.cached_tokens,
                obs.output_tokens,
            )
            if tot_key in seen_total_keys:
                continue
            seen_total_keys.add(tot_key)
        else:
            last_key = (
                "last",
                compaction_epoch,
                obs.step_idx,
                obs.request_id,
                obs.input_tokens,
                obs.cached_tokens,
                obs.output_tokens,
            )
            if last_key == prev_last_key:
                continue
            prev_last_key = last_key

        resolved_model = obs.model or current_model
        if resolved_model != obs.model or compaction_epoch != obs.compaction_epoch:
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
                model=resolved_model,
                compaction_epoch=compaction_epoch,
                model_context_window=obs.model_context_window,
            )
        if obs.request_id:
            dedup.pop(obs.request_id, None)
            dedup[obs.request_id] = obs
        else:
            anon_seq += 1
            dedup[f"__anon_{anon_seq}"] = obs
        last_usage_epoch = compaction_epoch

    if last_usage_epoch < compaction_epoch:
        return []
    values = list(dedup.values())
    return values[-max_points:] if max_points is not None else values


def read_codex_rollout_observations(
    log_path: Path | str,
    *,
    max_tail_bytes: int = MAX_GATE_TAIL_BYTES,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of Codex rollout / app-server JSONL with compaction resets."""
    return extract_codex_rollout_observations(
        Path(log_path),
        max_tail_bytes=max_tail_bytes,
        max_line_bytes=max_line_bytes,
        max_points=max_points,
    )


def read_dsh_session_observations(
    log_path: Path | str,
    *,
    max_tail_bytes: int = MAX_GATE_TAIL_BYTES,
    max_line_bytes: int = MAX_GATE_LINE_BYTES,
    max_points: int = 8,
) -> list[UsageObservation]:
    """Bounded tail-read of dsh session JSONL using exclusive camelCase cache sums."""
    records = _read_tail_raw_records(
        Path(log_path), max_tail_bytes=max_tail_bytes, max_line_bytes=max_line_bytes
    )
    if not records:
        return []
    compaction_epoch = 0
    last_usage_epoch = -1
    current_model: str | None = None
    dedup: dict[str, UsageObservation] = {}
    anon_seq = 0
    for obj in records:
        ev_type = str(obj.get("type") or "").strip()
        data = obj.get("data") if isinstance(obj.get("data"), Mapping) else {}
        if ev_type in ("compaction/end", "compaction", "compact_boundary"):
            compaction_epoch += 1
            continue
        if ev_type == "request/context" and isinstance(data.get("model"), str):
            current_model = data["model"].strip() or current_model
        _, _, is_sub = extract_event_metadata(obj)
        if is_sub:
            continue
        obs = extract_dsh_usage_observation(obj)
        if obs is None:
            continue
        resolved_model = obs.model or current_model
        if resolved_model != obs.model or compaction_epoch != obs.compaction_epoch:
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
                model=resolved_model,
                compaction_epoch=compaction_epoch,
            )
        if obs.request_id:
            dedup.pop(obs.request_id, None)
            dedup[obs.request_id] = obs
        else:
            anon_seq += 1
            dedup[f"__anon_{anon_seq}"] = obs
        last_usage_epoch = compaction_epoch
    if last_usage_epoch < compaction_epoch:
        return []
    return list(dedup.values())[-max_points:]


def evaluate_context_gate(
    observations: list[UsageObservation],
    *,
    event: dict[str, Any] | None = None,
    soft_limit: int = DEFAULT_SOFT_LIMIT,
    hard_limit: int = DEFAULT_HARD_LIMIT,
    lookahead_start: int = DEFAULT_LOOKAHEAD_START,
    horizon_steps_threshold: float = CONTEXT_HORIZON_ALERT_STEPS,
) -> GateEvaluation:
    """Evaluate context pressure using unrounded horizon H and >=10,000 drop / epoch / model reset."""
    step_idx: int | None = None
    is_subagent = False
    if event:
        step_idx, _, is_subagent = extract_event_metadata(event)
    elif observations:
        last = observations[-1]
        step_idx = last.step_idx
        is_subagent = bool(last.parent_conversation_id)

    if is_subagent:
        return GateEvaluation(
            action="skip_subagent",
            confidence="unknown",
            effective_tokens=None,
            horizon_steps=None,
            avg_growth_per_step=None,
            window_reset=False,
            is_subagent=True,
            step_idx=step_idx,
            reason="subagent_exempt_from_top_level_gate",
        )

    valid_obs: list[tuple[UsageObservation, int]] = []
    for obs in observations:
        eff = obs.effective_context_tokens()
        if eff is not None:
            valid_obs.append((obs, eff))

    if not valid_obs:
        return GateEvaluation(
            action="unknown",
            confidence="unknown",
            effective_tokens=None,
            horizon_steps=None,
            avg_growth_per_step=None,
            window_reset=False,
            is_subagent=False,
            step_idx=step_idx,
            reason="no_verified_single_turn_usage",
        )

    # Detect window reset on >=10,000 token drop, compaction epoch advance, or model change
    window_reset = False
    reset_idx = 0
    for i in range(1, len(valid_obs)):
        prev_obs, prev_val = valid_obs[i - 1]
        cur_obs, cur_val = valid_obs[i]
        model_changed = bool(prev_obs.model and cur_obs.model and prev_obs.model != cur_obs.model)
        epoch_changed = cur_obs.compaction_epoch != prev_obs.compaction_epoch
        if (prev_val - cur_val) >= CONTEXT_RESET_DROP_THRESHOLD or epoch_changed or model_changed:
            window_reset = True
            reset_idx = i

    active_pairs = valid_obs[reset_idx:]
    active_series = [val for _, val in active_pairs]
    current_tokens = active_series[-1]
    confidence = active_pairs[-1][0].confidence

    if current_tokens >= hard_limit:
        if confidence == "context_estimated":
            return GateEvaluation(
                action="soft_handoff",
                confidence=confidence,
                effective_tokens=current_tokens,
                horizon_steps=0.0,
                avg_growth_per_step=None,
                window_reset=window_reset,
                is_subagent=False,
                step_idx=step_idx,
                reason="estimated_usage_capped_at_soft_handoff",
            )
        return GateEvaluation(
            action="hard_stop",
            confidence=confidence,
            effective_tokens=current_tokens,
            horizon_steps=0.0,
            avg_growth_per_step=None,
            window_reset=window_reset,
            is_subagent=False,
            step_idx=step_idx,
            reason="hard_limit_reached",
        )

    if current_tokens >= soft_limit:
        return GateEvaluation(
            action="soft_handoff",
            confidence=confidence,
            effective_tokens=current_tokens,
            horizon_steps=0.0,
            avg_growth_per_step=None,
            window_reset=window_reset,
            is_subagent=False,
            step_idx=step_idx,
            reason="soft_limit_reached",
        )

    avg_growth: float | None = None
    horizon: float | None = None
    if len(active_pairs) >= 2:
        monotonic_steps = True
        for i in range(1, len(active_pairs)):
            p_step = active_pairs[i - 1][0].step_idx
            c_step = active_pairs[i][0].step_idx
            if p_step is not None and c_step is not None and c_step <= p_step:
                monotonic_steps = False
                break
        if monotonic_steps:
            deltas = [
                active_series[i] - active_series[i - 1]
                for i in range(1, len(active_series))
                if active_series[i] > active_series[i - 1]
            ]
            if deltas:
                avg_growth = sum(deltas) / float(len(deltas))
                if avg_growth > 0.0:
                    # Gate on UNROUNDED floating-point horizon H!
                    horizon = (soft_limit - current_tokens) / avg_growth

    if current_tokens >= lookahead_start and horizon is not None and horizon <= horizon_steps_threshold:
        return GateEvaluation(
            action="soft_warn",
            confidence=confidence,
            effective_tokens=current_tokens,
            horizon_steps=horizon,
            avg_growth_per_step=avg_growth,
            window_reset=window_reset,
            is_subagent=False,
            step_idx=step_idx,
            reason="lookahead_horizon_breached",
        )

    return GateEvaluation(
        action="ok",
        confidence=confidence,
        effective_tokens=current_tokens,
        horizon_steps=horizon,
        avg_growth_per_step=avg_growth,
        window_reset=window_reset,
        is_subagent=False,
        step_idx=step_idx,
        reason="within_budget",
    )
