# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Unified context gate policy resolver across CLI, native hooks, and T1 adapters."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from .constants import (
    DEFAULT_PACK_HEADROOM,
    DEFAULT_QUALITY_BUDGET,
    WINDOW_MODES,
)
from .errors import ValidationError
from .storage import default_state_dir


def _k_floor(value: int) -> int:
    return 1000 * (int(value) // 1000)


GATE_PROFILES: dict[str, dict[str, Any]] = {
    "default": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": None,
        "output_reserve": 0,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "antigravity-1m": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 1_000_000,
        "output_reserve": 32_000,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "legacy-120k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": None,
        "output_reserve": 0,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "claude-200k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 200_000,
        "output_reserve": 32_000,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "claude-1m": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 1_000_000,
        "output_reserve": 32_000,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "codex-272k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 272_000,
        "output_reserve": 32_000,
        "compact_limit": 244_800,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "codex-400k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 400_000,
        "output_reserve": 128_000,
        "compact_limit": 360_000,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "codex-1m": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 1_000_000,
        "output_reserve": 32_000,
        "compact_limit": 900_000,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "gemini-1m": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 1_048_576,
        "output_reserve": 0,
        "compact_limit": 524_288,
        "window_mode": "separate_input",
        "compact_disabled": False,
    },
    "shared-128k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 128_000,
        "output_reserve": 32_000,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
    "shared-64k": {
        "quality_budget": DEFAULT_QUALITY_BUDGET,
        "headroom": DEFAULT_PACK_HEADROOM,
        "context_window": 64_000,
        "output_reserve": 16_000,
        "compact_limit": None,
        "window_mode": "shared",
        "compact_disabled": False,
    },
}


@dataclass(frozen=True)
class GatePolicy:
    """Resolved context gate policy with physical/compaction ceilings and provenance."""

    profile: str
    quality_budget: int
    headroom: int
    context_window: int | None
    output_reserve: int
    usable_input_i: int | None
    compact_limit: int | None
    effective_compact_c: int | None
    window_mode: str
    compact_disabled: bool
    effective_ceiling_u: int | None
    lookahead_start: int
    soft_limit: int
    hard_limit: int
    requested_hard_limit: int
    requested_soft_limit: int | None
    requested_lookahead_start: int | None
    clamped: bool
    clamp_reason: str | None
    provisional: bool
    source: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_int_val(raw: Any, field: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValidationError("INVALID_GATE_POLICY", f"Field {field!r} must be an integer, got boolean.")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise ValidationError("INVALID_GATE_POLICY", f"Invalid integer for {field!r}: {raw!r}") from exc
    raise ValidationError("INVALID_GATE_POLICY", f"Invalid integer for {field!r}: {raw!r}")


def _parse_bool_val(raw: Any, field: str) -> bool | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    raise ValidationError("INVALID_GATE_POLICY", f"Invalid boolean for {field!r}: {raw!r}")


def _parse_str_val(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned or None


def _load_config_dict(
    *,
    state_dir: Path | None,
    config_path: Path | None,
    env: Mapping[str, str],
) -> dict[str, Any]:
    env_cfg = env.get("BATON_GATE_CONFIG", "").strip()
    explicit = False
    target: Path | None = None
    if env_cfg:
        target = Path(env_cfg).expanduser()
        explicit = True
    elif config_path is not None:
        target = config_path
        explicit = True
    else:
        base = state_dir if state_dir is not None else default_state_dir()
        target = base / "gate_policy.json"

    if not target.exists():
        if explicit:
            raise ValidationError("INVALID_GATE_CONFIG", f"Configured gate policy file not found: {target}")
        return {}
    if not target.is_file():
        raise ValidationError("INVALID_GATE_CONFIG", f"Gate policy path is not a file: {target}")
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError("INVALID_GATE_CONFIG", f"Failed to load gate policy config {target}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("INVALID_GATE_CONFIG", "Gate policy config JSON root must be an object.")
    return parsed


def _env_layer(env: Mapping[str, str]) -> dict[str, Any]:
    return {
        "profile": _parse_str_val(env.get("BATON_GATE_PROFILE")),
        "hard_limit": _parse_int_val(env.get("BATON_GATE_HARD_LIMIT"), "BATON_GATE_HARD_LIMIT"),
        "soft_limit": _parse_int_val(env.get("BATON_GATE_SOFT_LIMIT"), "BATON_GATE_SOFT_LIMIT"),
        "lookahead_start": _parse_int_val(env.get("BATON_GATE_LOOKAHEAD_START"), "BATON_GATE_LOOKAHEAD_START"),
        "context_window": _parse_int_val(env.get("BATON_GATE_CONTEXT_WINDOW"), "BATON_GATE_CONTEXT_WINDOW"),
        "output_reserve": _parse_int_val(env.get("BATON_GATE_OUTPUT_RESERVE"), "BATON_GATE_OUTPUT_RESERVE"),
        "compact_limit": _parse_int_val(env.get("BATON_GATE_COMPACT_LIMIT"), "BATON_GATE_COMPACT_LIMIT"),
        "headroom": _parse_int_val(env.get("BATON_GATE_HEADROOM"), "BATON_GATE_HEADROOM"),
        "window_mode": _parse_str_val(env.get("BATON_GATE_WINDOW_MODE")),
        "compact_disabled": _parse_bool_val(env.get("BATON_GATE_COMPACT_DISABLED"), "BATON_GATE_COMPACT_DISABLED"),
    }


def _mapping_layer(data: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        return {}
    raw_cw = data.get("context_window") if "context_window" in data else data.get("contextWindow")
    if isinstance(raw_cw, Mapping):
        raw_cw = raw_cw.get("context_window_size") or raw_cw.get("size")
    raw_or = data.get("output_reserve") if "output_reserve" in data else data.get("outputReserve")
    raw_cl = data.get("compact_limit") if "compact_limit" in data else data.get("compactLimit")
    raw_wm = data.get("window_mode") if "window_mode" in data else data.get("windowMode")
    raw_cd = data.get("compact_disabled") if "compact_disabled" in data else data.get("compactDisabled")
    raw_hl = data.get("hard_limit") if "hard_limit" in data else data.get("hardLimit")
    raw_sl = data.get("soft_limit") if "soft_limit" in data else data.get("softLimit")
    raw_ls = data.get("lookahead_start") if "lookahead_start" in data else data.get("lookaheadStart")
    raw_qb = data.get("quality_budget") if "quality_budget" in data else data.get("qualityBudget")
    return {
        "profile": _parse_str_val(data.get("profile") or data.get("gate_profile")),
        "quality_budget": _parse_int_val(raw_qb, "quality_budget"),
        "hard_limit": _parse_int_val(raw_hl, "hard_limit"),
        "soft_limit": _parse_int_val(raw_sl, "soft_limit"),
        "lookahead_start": _parse_int_val(raw_ls, "lookahead_start"),
        "context_window": _parse_int_val(raw_cw, "context_window"),
        "output_reserve": _parse_int_val(raw_or, "output_reserve"),
        "compact_limit": _parse_int_val(raw_cl, "compact_limit"),
        "headroom": _parse_int_val(data.get("headroom"), "headroom"),
        "window_mode": _parse_str_val(raw_wm),
        "compact_disabled": _parse_bool_val(raw_cd, "compact_disabled"),
    }


def _pick(layers: list[tuple[str, Mapping[str, Any]]], key: str, default: Any = None) -> tuple[Any, str]:
    for name, mapping in layers:
        val = mapping.get(key)
        if val is not None:
            return val, name
    return default, "default"


def resolve_gate_policy(
    *,
    profile: str | None = None,
    quality_budget: int | None = None,
    hard_limit: int | None = None,
    soft_limit: int | None = None,
    lookahead_start: int | None = None,
    context_window: int | None = None,
    output_reserve: int | None = None,
    compact_limit: int | None = None,
    headroom: int | None = None,
    window_mode: str | None = None,
    compact_disabled: bool | None = None,
    state_dir: Path | None = None,
    config_path: Path | None = None,
    session_metadata: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
    default_profile: str = "default",
) -> GatePolicy:
    """Resolve context gate thresholds across CLI > Env > Config > Session > Profile."""
    env = os.environ if environ is None else environ
    cli_qb = _parse_int_val(quality_budget, "quality_budget")
    cli_hl = _parse_int_val(hard_limit, "hard_limit")
    cli_cap = min(cli_qb, cli_hl) if (cli_qb is not None and cli_hl is not None) else (
        cli_hl if cli_hl is not None else cli_qb
    )
    cli_layer: dict[str, Any] = {
        "profile": _parse_str_val(profile),
        "quality_budget": cli_cap,
        "hard_limit": cli_cap,
        "soft_limit": _parse_int_val(soft_limit, "soft_limit"),
        "lookahead_start": _parse_int_val(lookahead_start, "lookahead_start"),
        "context_window": _parse_int_val(context_window, "context_window"),
        "output_reserve": _parse_int_val(output_reserve, "output_reserve"),
        "compact_limit": _parse_int_val(compact_limit, "compact_limit"),
        "headroom": _parse_int_val(headroom, "headroom"),
        "window_mode": _parse_str_val(window_mode),
        "compact_disabled": _parse_bool_val(compact_disabled, "compact_disabled"),
    }
    env_layer = _env_layer(env)
    cfg_layer = _mapping_layer(_load_config_dict(state_dir=state_dir, config_path=config_path, env=env))
    meta_layer = _mapping_layer(session_metadata)

    pre_layers: list[tuple[str, Mapping[str, Any]]] = [
        ("cli", cli_layer),
        ("env", env_layer),
        ("config", cfg_layer),
        ("session_metadata", meta_layer),
    ]
    resolved_profile, profile_src = _pick(pre_layers, "profile", default_profile)
    if resolved_profile not in GATE_PROFILES:
        raise ValidationError("UNKNOWN_GATE_PROFILE", f"Unknown gate profile: {resolved_profile!r}")
    prof_layer = GATE_PROFILES[resolved_profile]
    layers = [*pre_layers, ("profile", prof_layer)]

    # Pick requested working cap (hard_limit or quality_budget) per precedence tier
    req_q: int = DEFAULT_QUALITY_BUDGET
    q_src = "default"
    for src_name, mapping in layers:
        val = mapping.get("hard_limit") if mapping.get("hard_limit") is not None else mapping.get("quality_budget")
        if val is not None:
            req_q = int(val)
            q_src = src_name
            break

    eff_headroom, m_src = _pick(layers, "headroom", DEFAULT_PACK_HEADROOM)
    eff_cw, cw_src = _pick(layers, "context_window", None)
    eff_reserve, or_src = _pick(layers, "output_reserve", 0)
    eff_compact, cl_src = _pick(layers, "compact_limit", None)
    eff_wmode, wm_src = _pick(layers, "window_mode", "shared")
    eff_cdis, cd_src = _pick(layers, "compact_disabled", False)
    req_soft, soft_req_src = _pick(layers, "soft_limit", None)
    req_look, look_req_src = _pick(layers, "lookahead_start", None)

    if eff_wmode not in WINDOW_MODES:
        raise ValidationError("INVALID_GATE_POLICY", f"Unsupported window_mode: {eff_wmode!r}")
    if eff_headroom < 0:
        raise ValidationError("INVALID_GATE_POLICY", f"headroom must be >= 0, got {eff_headroom}.")
    if eff_cw is not None and eff_cw <= 0:
        raise ValidationError("INVALID_GATE_POLICY", f"context_window must be > 0, got {eff_cw}.")
    if eff_reserve < 0:
        raise ValidationError("INVALID_GATE_POLICY", f"output_reserve must be >= 0, got {eff_reserve}.")
    if eff_compact is not None and eff_compact <= 0:
        raise ValidationError("INVALID_GATE_POLICY", f"compact_limit must be > 0, got {eff_compact}.")
    if req_q < 3000:
        raise ValidationError("INVALID_GATE_THRESHOLDS", f"quality_budget/hard_limit must be >= 3000, got {req_q}.")

    usable_i: int | None = None
    if eff_cw is not None:
        usable_i = eff_cw if eff_wmode == "separate_input" else (eff_cw - eff_reserve)
    eff_c: int | None = None if eff_cdis else eff_compact
    ceilings = [v for v in (usable_i, eff_c) if v is not None]
    ceiling_u = min(ceilings) if ceilings else None

    if ceiling_u is not None and (ceiling_u <= eff_headroom or _k_floor(ceiling_u - eff_headroom - 1) < 3000):
        raise ValidationError(
            "INSUFFICIENT_HEADROOM",
            f"Effective ceiling U={ceiling_u} cannot accommodate pack headroom M={eff_headroom}.",
            {"effective_ceiling_u": ceiling_u, "headroom": eff_headroom},
        )

    phys_cap = _k_floor(ceiling_u - eff_headroom - 1) if ceiling_u is not None else None
    eff_hard = min(req_q, phys_cap) if phys_cap is not None else req_q
    clamped = phys_cap is not None and eff_hard < req_q
    clamp_reason = f"clamped_to_ceiling_u:{ceiling_u}_headroom:{eff_headroom}" if clamped else None
    hard_src = f"clamped({q_src})" if clamped else q_src

    derived_soft = _k_floor((5 * eff_hard) // 6)
    derived_look = _k_floor((5 * eff_hard) // 8)
    eff_soft = req_soft if req_soft is not None else derived_soft
    soft_src = soft_req_src if req_soft is not None else "derived"

    if req_look is not None:
        eff_look = req_look
        look_src = look_req_src
    elif req_soft is not None and req_soft <= derived_look:
        eff_look = _k_floor((3 * req_soft) // 4)
        look_src = "derived_from_soft"
    else:
        eff_look = derived_look
        look_src = "derived"

    if not (0 < eff_look < eff_soft < eff_hard):
        raise ValidationError(
            "INVALID_GATE_THRESHOLDS",
            f"Gate thresholds must satisfy 0 < lookahead_start ({eff_look}) < soft_limit ({eff_soft}) < hard_limit ({eff_hard}).",
            {"lookahead_start": eff_look, "soft_limit": eff_soft, "hard_limit": eff_hard},
        )

    provisional = eff_c is None and not bool(eff_cdis)
    return GatePolicy(
        profile=resolved_profile,
        quality_budget=req_q,
        headroom=eff_headroom,
        context_window=eff_cw,
        output_reserve=eff_reserve,
        usable_input_i=usable_i,
        compact_limit=eff_compact,
        effective_compact_c=eff_c,
        window_mode=eff_wmode,
        compact_disabled=bool(eff_cdis),
        effective_ceiling_u=ceiling_u,
        lookahead_start=eff_look,
        soft_limit=eff_soft,
        hard_limit=eff_hard,
        requested_hard_limit=req_q,
        requested_soft_limit=req_soft,
        requested_lookahead_start=req_look,
        clamped=clamped,
        clamp_reason=clamp_reason,
        provisional=provisional,
        source={
            "profile": profile_src,
            "quality_budget": q_src,
            "headroom": m_src,
            "context_window": cw_src,
            "output_reserve": or_src,
            "compact_limit": cl_src,
            "window_mode": wm_src,
            "compact_disabled": cd_src,
            "hard_limit": hard_src,
            "soft_limit": soft_src,
            "lookahead_start": look_src,
        },
    )
