# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Official Antigravity lifecycle hook handlers for Baton Relay."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import urllib.parse
import urllib.request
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
        repo_root / "dist" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts",
        repo_root,
    ):
        if cand.exists() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))


_ensure_core_path()

from baton_core.constants import (  # noqa: E402
    CACHE_SEMANTICS,
    MAX_GATE_LINE_BYTES,
    MAX_GATE_TAIL_BYTES,
    TERMINAL_BATON_STATES,
    USAGE_SCOPES,
)
from baton_core.context_gate import (  # noqa: E402
    UsageObservation,
    evaluate_context_gate,
    extract_event_metadata,
    extract_usage_mapping,
    read_tail_jsonl_observations,
)
from baton_core.errors import BatonError  # noqa: E402
from baton_core.gate_policy import resolve_gate_policy  # noqa: E402
from baton_core.plan import load_plan  # noqa: E402
from baton_core.storage import BatonStore, utc_now_iso  # noqa: E402

from .rpc_client import (  # noqa: E402
    AntigravityDispatcher,
    claim_gate_warning,
    claim_hook_delivery,
    get_hook_delivery,
    lookup_dispatch_intent_by_tag,
)

LARGE_READ_BYTES_THRESHOLD = 48 * 1024
LARGE_READ_LINES_THRESHOLD = 500
MAX_STOP_DISPATCH_TIMEOUT = 2.0

_READ_TOOL_NAMES = frozenset({"read", "read_file", "view", "view_file", "cat", "grep", "search"})
_SAFE_HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,64}$")
_SAFE_CONV_FALLBACK = "_default_conversation"


def _to_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def _resolve_store(store: BatonStore | None) -> BatonStore:
    return store if store is not None else BatonStore()


def _conversation_id(payload: Mapping[str, Any]) -> str:
    conv = payload.get("conversation") if isinstance(payload.get("conversation"), Mapping) else {}
    raw = (
        payload.get("conversationId")
        or payload.get("conversation_id")
        or conv.get("conversationId")
        or conv.get("id")
        or ""
    )
    return str(raw).strip()


def _safe_conv_hash(conversation_id: str) -> str:
    key = conversation_id.strip() or _SAFE_CONV_FALLBACK
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _resolve_worktree(payload: Mapping[str, Any]) -> Path | None:
    candidates = (
        payload.get("worktree"),
        payload.get("worktree_root"),
        payload.get("worktreeRoot"),
        payload.get("workspacePath"),
        payload.get("workspaceRoot"),
        payload.get("workspace"),
        payload.get("cwd"),
    )
    for raw in candidates:
        if not isinstance(raw, str) or not raw.strip():
            continue
        cleaned = raw.strip()
        if cleaned.lower().startswith("file://"):
            parsed = urllib.parse.urlsplit(cleaned)
            cleaned = urllib.request.url2pathname(parsed.path)
        p = Path(cleaned)
        if p.is_dir():
            return p.resolve()
    cwd = Path.cwd()
    return cwd.resolve() if cwd.is_dir() else None


def _extract_payload_tags(payload: Mapping[str, Any]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), Mapping) else {}
    conv = payload.get("conversation") if isinstance(payload.get("conversation"), Mapping) else {}
    conv_meta = conv.get("metadata") if isinstance(conv.get("metadata"), Mapping) else {}
    for container in (payload.get("tags"), meta.get("tags"), conv.get("tags"), conv_meta.get("tags")):
        if isinstance(container, (list, tuple)):
            for entry in container:
                if isinstance(entry, str):
                    cleaned = entry.strip()
                    if cleaned and cleaned not in seen:
                        seen.add(cleaned)
                        tags.append(cleaned)
    return tags


def _flatten_prompt_text(raw_prompt: Any) -> str:
    if isinstance(raw_prompt, str):
        return raw_prompt
    if isinstance(raw_prompt, (list, tuple)):
        parts: list[str] = []
        for item in raw_prompt:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping):
                txt = item.get("text") or item.get("content") or ""
                if isinstance(txt, str):
                    parts.append(txt)
        return " ".join(parts)
    if isinstance(raw_prompt, Mapping):
        txt = raw_prompt.get("text") or raw_prompt.get("content") or ""
        return str(txt) if isinstance(txt, str) else ""
    return ""


def handle_session_start(
    payload: dict[str, Any],
    store: BatonStore | None = None,
) -> dict[str, Any]:
    """Inject fixed resume pointer once only when tagged by a verified unclaimed dispatch intent."""
    if not isinstance(payload, Mapping):
        return {}
    tags = _extract_payload_tags(payload)
    if not tags:
        return {}

    resolved_store = _resolve_store(store)
    matched: dict[str, Any] | None = None
    for tag in tags:
        row = lookup_dispatch_intent_by_tag(resolved_store, tag)
        if row is not None:
            matched = row
            break
    if matched is None:
        return {}

    handoff_id = str(matched.get("handoff_id") or "").strip()
    if not _SAFE_HANDOFF_ID_RE.match(handoff_id):
        return {}
    if str(matched.get("handoff_status") or "") != "ready":
        return {}

    conv_id = _conversation_id(payload)
    initial_prompt_sent = payload.get("initialPromptSent") is True
    prompt_text = _flatten_prompt_text(payload.get("prompt"))
    has_resume_in_prompt = (
        f"Use baton-relay to resume handoff {handoff_id}." in prompt_text
        or ("baton-relay" in prompt_text.lower() and handoff_id in prompt_text)
    )
    if initial_prompt_sent or has_resume_in_prompt:
        claim_hook_delivery(
            resolved_store,
            handoff_id,
            channel="initial_prompt",
            conversation_id=conv_id,
        )
        return {}

    existing = get_hook_delivery(resolved_store, handoff_id)
    if existing is not None:
        return {}

    claimed = claim_hook_delivery(
        resolved_store,
        handoff_id,
        channel="session_start",
        conversation_id=conv_id,
    )
    if not claimed:
        return {}

    instruction = f"Use baton-relay to resume handoff {handoff_id}."
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": instruction,
        },
        "additionalContext": instruction,
    }


def _build_read_advisory(payload: Mapping[str, Any], worktree: Path | None) -> str | None:
    tool_name = str(
        payload.get("tool_name") or payload.get("toolName") or payload.get("tool") or ""
    ).strip().lower()
    if not tool_name:
        return None
    if tool_name not in _READ_TOOL_NAMES and "read" not in tool_name and "view" not in tool_name:
        return None

    raw_input = (
        payload.get("tool_input")
        if isinstance(payload.get("tool_input"), Mapping)
        else payload.get("toolInput")
        if isinstance(payload.get("toolInput"), Mapping)
        else payload.get("input")
        if isinstance(payload.get("input"), Mapping)
        else {}
    )

    limit_val = _to_int(
        raw_input.get("limit") or raw_input.get("line_count") or raw_input.get("lineCount") or payload.get("limit")
    )
    start_line = _to_int(
        raw_input.get("StartLine")
        or raw_input.get("start_line")
        or raw_input.get("startLine")
        or raw_input.get("offset")
    )
    end_line = _to_int(raw_input.get("EndLine") or raw_input.get("end_line") or raw_input.get("endLine"))
    span = (
        (end_line - start_line + 1)
        if (start_line is not None and end_line is not None and end_line >= start_line)
        else None
    )
    effective_lines = span if span is not None else limit_val
    if effective_lines is not None and effective_lines > LARGE_READ_LINES_THRESHOLD:
        return (
            f"Large read advisory: requested {effective_lines} lines (> {LARGE_READ_LINES_THRESHOLD}); "
            "prefer narrow line slices or baton resume --focus to protect context budget."
        )

    explicit_bytes = _to_int(
        raw_input.get("byte_size")
        or raw_input.get("bytes")
        or raw_input.get("byteCount")
        or payload.get("byte_size")
    )
    if explicit_bytes is not None and explicit_bytes > LARGE_READ_BYTES_THRESHOLD:
        return (
            f"Large read advisory: requested {explicit_bytes} B (> {LARGE_READ_BYTES_THRESHOLD} B); "
            "consider slicing before full ingestion."
        )

    raw_path = str(
        raw_input.get("file_path")
        or raw_input.get("path")
        or raw_input.get("TargetFile")
        or raw_input.get("AbsolutePath")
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


def handle_pre_tool_use(
    payload: dict[str, Any],
    store: BatonStore | None = None,
) -> dict[str, Any]:
    """Emit non-blocking read-size advisory for oversized reads; always allow."""
    _ = store
    if not isinstance(payload, Mapping):
        return {"decision": "allow"}
    worktree = _resolve_worktree(payload)
    advisory = _build_read_advisory(payload, worktree)
    if not advisory:
        return {"decision": "allow"}
    return {
        "decision": "allow",
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": advisory,
        },
        "advisory": advisory,
    }


def _observation_from_mapping(
    entry: Mapping[str, Any],
    *,
    default_cache: str = "unknown",
    default_scope: str = "unknown",
) -> UsageObservation | None:
    usage, envelope = extract_usage_mapping(entry)
    raw_cache = str(
        entry.get("cache_semantics")
        or entry.get("cacheSemantics")
        or usage.get("cache_semantics")
        or usage.get("cacheSemantics")
        or default_cache
    ).strip()
    cache_sem = raw_cache if raw_cache in CACHE_SEMANTICS else "unknown"

    raw_scope = str(
        entry.get("usage_scope")
        or entry.get("usageScope")
        or usage.get("usage_scope")
        or usage.get("usageScope")
        or ("single_turn" if envelope in ("message_usage", "context_window") else default_scope)
    ).strip()
    usage_scope = raw_scope if raw_scope in USAGE_SCOPES else "unknown"

    step_idx, parent_id, _ = extract_event_metadata(dict(entry))
    out = _to_int(usage.get("output_tokens") if "output_tokens" in usage else usage.get("completion_tokens"))
    msg = entry.get("message") if isinstance(entry.get("message"), Mapping) else {}
    raw_model = msg.get("model") or entry.get("model") or usage.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    raw_req = entry.get("requestId") or entry.get("request_id") or msg.get("id") or entry.get("uuid")
    req_id = str(raw_req).strip() if isinstance(raw_req, str) and raw_req.strip() else None

    inp = _to_int(usage.get("input_tokens") if "input_tokens" in usage else usage.get("prompt_tokens"))
    if inp is not None:
        cached = _to_int(
            usage.get("cached_tokens") if "cached_tokens" in usage else usage.get("cache_read_input_tokens")
        )
        cache_create = _to_int(
            usage.get("cache_creation_tokens")
            if "cache_creation_tokens" in usage
            else usage.get("cache_creation_input_tokens")
        )
        conf = "context_exact" if (usage_scope == "single_turn" and cache_sem != "unknown") else "unknown"
        if conf == "context_exact" or usage_scope == "cumulative" or (
            usage_scope == "single_turn" and cache_sem == "unknown"
        ):
            return UsageObservation(
                input_tokens=inp,
                cached_tokens=cached,
                output_tokens=out,
                cache_semantics=cache_sem,
                usage_scope=usage_scope,
                confidence=conf,
                source=str(entry.get("source") or "antigravity_usage"),
                step_idx=step_idx,
                parent_conversation_id=parent_id,
                cache_creation_tokens=cache_create,
                request_id=req_id,
                model=model,
            )

    est = _to_int(entry.get("estimated_tokens") or usage.get("estimated_tokens"))
    if est is not None and est >= 0 and usage_scope in ("single_turn", "unknown"):
        return UsageObservation(
            input_tokens=est,
            cached_tokens=0,
            output_tokens=out,
            cache_semantics="included_in_input",
            usage_scope="single_turn",
            confidence="context_estimated",
            source=str(entry.get("source") or "antigravity_estimated"),
            step_idx=step_idx,
            parent_conversation_id=parent_id,
            request_id=req_id,
            model=model,
        )
    return None


def _telemetry_dir(store: BatonStore) -> Path:
    path = store.state_dir / "antigravity"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _usage_log_path(store: BatonStore, conv_id: str) -> Path:
    return _telemetry_dir(store) / f"usage_{_safe_conv_hash(conv_id)}.jsonl"


def _progress_path(store: BatonStore, conv_id: str) -> Path:
    return _telemetry_dir(store) / f"progress_{_safe_conv_hash(conv_id)}.json"


def _read_stored_telemetry(log_path: Path, *, max_points: int = 8) -> list[UsageObservation]:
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

    out: list[UsageObservation] = []
    for raw_line in raw_tail.splitlines():
        if not raw_line or len(raw_line) > MAX_GATE_LINE_BYTES:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(obj, Mapping):
            obs = _observation_from_mapping(obj)
            if obs is not None:
                out.append(obs)
    return out[-max_points:]


def _collect_observations(payload: Mapping[str, Any], store: BatonStore, conv_id: str) -> list[UsageObservation]:
    default_cache = str(payload.get("cache_semantics") or payload.get("cacheSemantics") or "unknown").strip()
    default_scope = str(payload.get("usage_scope") or payload.get("usageScope") or "unknown").strip()
    if default_cache not in CACHE_SEMANTICS:
        default_cache = "unknown"
    if default_scope not in USAGE_SCOPES:
        default_scope = "unknown"

    raw_series = payload.get("observations") or payload.get("usageHistory") or payload.get("history")
    if isinstance(raw_series, list):
        parsed: list[UsageObservation] = []
        for item in raw_series:
            if isinstance(item, Mapping):
                obs = _observation_from_mapping(item, default_cache=default_cache, default_scope=default_scope)
                if obs is not None:
                    parsed.append(obs)
        return parsed

    raw_log = payload.get("log_file") or payload.get("usage_log_path") or payload.get("tail_log_path")
    if isinstance(raw_log, str) and raw_log.strip():
        return read_tail_jsonl_observations(
            Path(raw_log.strip()),
            cache_semantics=default_cache,
            usage_scope=default_scope,
            source="antigravity_tail_log",
        )

    observations = _read_stored_telemetry(_usage_log_path(store, conv_id))
    cur_obs = _observation_from_mapping(payload, default_cache=default_cache, default_scope=default_scope)
    if cur_obs is not None:
        observations.append(cur_obs)
    return observations


def handle_pre_invocation(
    payload: dict[str, Any],
    store: BatonStore | None = None,
) -> dict[str, Any]:
    """Evaluate context gate lookahead and inject a one-time soft warning for top-level sessions."""
    default_resp: dict[str, Any] = {"injectSteps": [], "terminationBehavior": ""}
    if not isinstance(payload, Mapping):
        return default_resp

    _, _, is_subagent = extract_event_metadata(dict(payload))
    if is_subagent or payload.get("nesting_depth") not in (None, 0):
        return default_resp

    resolved_store = _resolve_store(store)
    conv_id = _conversation_id(payload)
    observations = _collect_observations(payload, resolved_store, conv_id)
    session_meta = payload.get("session_metadata") if isinstance(payload.get("session_metadata"), Mapping) else payload
    policy = resolve_gate_policy(
        state_dir=resolved_store.state_dir,
        session_metadata=session_meta,
        default_profile="antigravity-1m",
    )
    gate = evaluate_context_gate(
        observations,
        event=dict(payload),
        soft_limit=policy.soft_limit,
        hard_limit=policy.hard_limit,
        lookahead_start=policy.lookahead_start,
    )

    if gate.action not in ("soft_warn", "soft_handoff", "hard_stop"):
        return default_resp

    dedup_conv = conv_id or _SAFE_CONV_FALLBACK
    if not claim_gate_warning(resolved_store, dedup_conv, gate.action, step_idx=gate.step_idx):
        return default_resp

    horizon_note = f"{gate.horizon_steps:.2f}" if gate.horizon_steps is not None else "n/a"
    msg = (
        f"[Baton Relay] Context pressure ({gate.action}, effective_tokens={gate.effective_tokens}, "
        f"horizon_steps={horizon_note}): finish the current atomic task and pack a verified "
        "baton snapshot before context exhaustion."
    )
    return {"injectSteps": [{"text": msg}], "terminationBehavior": ""}


def handle_post_invocation(
    payload: dict[str, Any],
    store: BatonStore | None = None,
) -> dict[str, Any]:
    """Persist non-blocking usage telemetry and stage progress into user-local state_dir."""
    default_resp: dict[str, Any] = {"injectSteps": [], "terminationBehavior": ""}
    if not isinstance(payload, Mapping):
        return default_resp

    resolved_store = _resolve_store(store)
    conv_id = _conversation_id(payload)
    step_idx, parent_id, is_subagent = extract_event_metadata(dict(payload))

    obs = _observation_from_mapping(payload)
    if obs is not None and not is_subagent:
        log_path = _usage_log_path(resolved_store, conv_id)
        record = {
            "recorded_at": utc_now_iso(),
            "conversationId": conv_id,
            "stepIdx": step_idx,
            "input_tokens": obs.input_tokens,
            "cached_tokens": obs.cached_tokens,
            "output_tokens": obs.output_tokens,
            "estimated_tokens": _to_int(payload.get("estimated_tokens")),
            "cache_semantics": obs.cache_semantics,
            "usage_scope": obs.usage_scope,
            "confidence": obs.confidence,
        }
        try:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        except OSError as exc:
            sys.stderr.write(f"[baton-relay] PostInvocation telemetry write skipped: {exc}\n")

    progress_path = _progress_path(resolved_store, conv_id)
    progress = {
        "updated_at": utc_now_iso(),
        "conversationId": conv_id,
        "parentConversationId": parent_id,
        "is_subagent": is_subagent,
        "stepIdx": step_idx,
        "stage": str(payload.get("stage") or payload.get("status") or "observed"),
    }
    try:
        raw = (json.dumps(progress, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
        tmp = progress_path.parent / f".{progress_path.name}.{secrets.token_hex(6)}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as fh:
                fh.write(raw)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(progress_path))
    except OSError as exc:
        sys.stderr.write(f"[baton-relay] PostInvocation progress write skipped: {exc}\n")

    return default_resp


def handle_stop(
    payload: dict[str, Any],
    store: BatonStore | None = None,
    dispatcher: AntigravityDispatcher | None = None,
) -> dict[str, Any]:
    """Guard Stop hook strictly; always returns {'decision': 'allow'} without stalling."""
    allow_resp: dict[str, Any] = {"decision": "allow"}
    if not isinstance(payload, Mapping):
        return allow_resp

    # 1. Top-level session only (never dispatch from subagents)
    _, _, is_subagent = extract_event_metadata(dict(payload))
    if is_subagent or payload.get("nesting_depth") not in (None, 0):
        return allow_resp

    # 2. Termination reason must be NO_TOOL_CALL
    term_reason = payload.get("terminationReason") if "terminationReason" in payload else payload.get("termination_reason")
    if term_reason != "NO_TOOL_CALL":
        return allow_resp

    # 3. Conversation must be fullyIdle and not already continuing
    fully_idle = payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle")
    if fully_idle is not True:
        return allow_resp

    cont_active = payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active")
    if cont_active is not False:
        return allow_resp

    # 5. Explicit continuation intent and non-terminal state
    auto_relay_intent = payload.get("autoRelayEnabled") if "autoRelayEnabled" in payload else payload.get("auto_relay")
    if auto_relay_intent is not True:
        return allow_resp
    if payload.get("cancelled") is True or payload.get("awaitingReview") is True or payload.get("awaiting_review") is True or payload.get("complete") is True:
        return allow_resp
    explicit_term = str(payload.get("terminalState") or payload.get("terminal_state") or "").strip().lower()
    if explicit_term in TERMINAL_BATON_STATES:
        return allow_resp

    # 6. Reentrant dispatch permission and bounded short-timeout transport availability
    reentrant_raw = payload.get("reentrantDispatchAllowed") if "reentrantDispatchAllowed" in payload else payload.get("reentrant_dispatch_allowed")
    if reentrant_raw is False:
        return allow_resp
    has_env_rpc = bool(
        os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        and os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    )
    if reentrant_raw is not True and dispatcher is None and not has_env_rpc:
        return allow_resp
    if dispatcher is None and not has_env_rpc:
        return allow_resp

    worktree = _resolve_worktree(payload)
    if worktree is None:
        return allow_resp

    resolved_store = _resolve_store(store)
    try:
        ws_key = resolved_store.ensure_worktree(worktree)
        plan = load_plan(resolved_store, ws_key)
        if plan is not None and str(plan.get("lifecycle_state", "active")) in TERMINAL_BATON_STATES:
            return allow_resp

        explicit_hid = payload.get("handoffId") or payload.get("handoff_id")
        record = resolved_store.resolve_handoff_record(
            workspace_key=ws_key,
            handoff_id=str(explicit_hid).strip() if explicit_hid else None,
        )
        if str(record.get("status")) != "ready":
            return allow_resp
        _, manifest = resolved_store.load_verified_payload(record)
        if manifest.get("auto_relay_allowed") is not True:
            return allow_resp

        raw_timeout = payload.get("dispatchTimeoutSeconds")
        bounded_timeout = MAX_STOP_DISPATCH_TIMEOUT
        if isinstance(raw_timeout, (int, float)) and not isinstance(raw_timeout, bool):
            bounded_timeout = min(MAX_STOP_DISPATCH_TIMEOUT, max(0.05, float(raw_timeout)))

        active_dispatcher = dispatcher or AntigravityDispatcher(resolved_store, timeout_seconds=bounded_timeout)
        active_dispatcher.dispatch_handoff(
            worktree,
            str(record["handoff_id"]),
            model=payload.get("model") or payload.get("targetModel"),
            source_conversation_id=_conversation_id(payload) or None,
            project_id=payload.get("projectId"),
            environment_id=payload.get("environmentId"),
            timeout_seconds=bounded_timeout,
        )
    except (BatonError, OSError, ValueError) as exc:
        sys.stderr.write(f"[baton-relay] Stop dispatch skipped cleanly: {exc}\n")
    return allow_resp


def handle_hook_event(
    event_name: str,
    payload: dict[str, Any],
    *,
    store: BatonStore | None = None,
    dispatcher: AntigravityDispatcher | None = None,
) -> dict[str, Any]:
    """Dispatch official Antigravity hook event to its strict handler."""
    if event_name == "SessionStart":
        return handle_session_start(payload, store=store)
    if event_name == "PreToolUse":
        return handle_pre_tool_use(payload, store=store)
    if event_name == "PreInvocation":
        return handle_pre_invocation(payload, store=store)
    if event_name == "PostInvocation":
        return handle_post_invocation(payload, store=store)
    if event_name == "Stop":
        return handle_stop(payload, store=store, dispatcher=dispatcher)
    return {}
