# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Context horizon lookahead gate with explicit cache/scope semantics and bounded tail reading."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .constants import (
    CACHE_SEMANTICS,
    CONTEXT_HORIZON_ALERT_STEPS,
    CONTEXT_RESET_DROP_THRESHOLD,
    MAX_GATE_LINE_BYTES,
    MAX_GATE_TAIL_BYTES,
    USAGE_CONFIDENCE,
    USAGE_SCOPES,
)
from .errors import ValidationError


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

        if self.input_tokens is None or self.usage_scope != "single_turn":
            return None
        if self.cache_semantics == "included_in_input":
            return max(0, int(self.input_tokens))
        if self.cache_semantics == "excluded_from_input":
            if self.cached_tokens is None:
                return None
            return max(0, int(self.input_tokens) + int(self.cached_tokens))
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


def extract_event_metadata(event: dict[str, Any]) -> tuple[int | None, str | None, bool]:
    """Align official stepIdx and top-level parentConversationId metadata."""
    step_raw = event.get("stepIdx")
    if step_raw is None:
        step_raw = event.get("step_index")
    if step_raw is None:
        step_raw = event.get("stepIndex")
    step_idx = int(step_raw) if isinstance(step_raw, (int, float)) and not isinstance(step_raw, bool) else None

    parent = event.get("parentConversationId") or event.get("parent_conversation_id") or event.get("parent")
    parent_str = str(parent).strip() if parent else None

    nesting = event.get("nesting_depth")
    is_subagent = bool(parent_str) or (isinstance(nesting, int) and nesting >= 1)
    return step_idx, parent_str, is_subagent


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
    if not log_path.exists() or not log_path.is_file():
        return []

    file_size = log_path.stat().st_size
    if file_size <= 0:
        return []

    start_offset = max(0, file_size - max_tail_bytes)
    with log_path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
            # Discard partial first line after seeking into the middle of the file
            fh.readline(max_line_bytes)
        raw_tail = fh.read(max_tail_bytes)

    observations: list[UsageObservation] = []
    for raw_line in raw_tail.splitlines():
        if not raw_line or len(raw_line) > max_line_bytes:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue

        usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else obj
        inp = usage.get("input_tokens")
        if inp is None:
            inp = usage.get("prompt_tokens")
        cached = usage.get("cached_tokens")
        if cached is None:
            cached = usage.get("cache_read_input_tokens")
        out = usage.get("output_tokens")
        if out is None:
            out = usage.get("completion_tokens")

        if inp is None:
            continue

        step_idx, parent_id, _ = extract_event_metadata(obj)
        conf = "context_exact" if (usage_scope == "single_turn" and cache_semantics != "unknown") else "unknown"
        observations.append(
            UsageObservation(
                input_tokens=int(inp),
                cached_tokens=int(cached) if cached is not None else None,
                output_tokens=int(out) if out is not None else None,
                cache_semantics=cache_semantics,
                usage_scope=usage_scope,
                confidence=conf,
                source=source,
                step_idx=step_idx,
                parent_conversation_id=parent_id,
            )
        )

    return observations[-max_points:]


def evaluate_context_gate(
    observations: list[UsageObservation],
    *,
    event: dict[str, Any] | None = None,
    soft_limit: int = 100_000,
    hard_limit: int = 120_000,
    lookahead_start: int = 75_000,
    horizon_steps_threshold: float = CONTEXT_HORIZON_ALERT_STEPS,
) -> GateEvaluation:
    """Evaluate context pressure using unrounded horizon H and >=10,000 drop reset."""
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

    effective_series: list[tuple[int, str]] = []
    for obs in observations:
        eff = obs.effective_context_tokens()
        if eff is not None:
            effective_series.append((eff, obs.confidence))

    if not effective_series:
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

    # Detect window reset when drop >= CONTEXT_RESET_DROP_THRESHOLD (inclusive!)
    window_reset = False
    reset_idx = 0
    for i in range(1, len(effective_series)):
        prev_val = effective_series[i - 1][0]
        cur_val = effective_series[i][0]
        if (prev_val - cur_val) >= CONTEXT_RESET_DROP_THRESHOLD:
            window_reset = True
            reset_idx = i

    active_series = [val for val, _ in effective_series[reset_idx:]]
    current_tokens = active_series[-1]
    confidence = effective_series[-1][1]

    if current_tokens >= hard_limit:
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
    if len(active_series) >= 2:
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
