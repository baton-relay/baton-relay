# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Strategic baton plan management with composite (workspace_key, chain_id) isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .constants import PLAN_SCHEMA_VERSION, TERMINAL_BATON_STATES
from .errors import ValidationError
from .storage import BatonStore, atomic_write_bytes, to_win_long_path, utc_now_iso


def _plan_path(store: BatonStore, workspace_key: str, chain_id: str = "") -> Path:
    cid = str(chain_id or "").strip()
    if cid:
        safe_cid = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in cid)
        return store.state_dir / "plans" / f"{workspace_key}__{safe_cid}.plan.json"
    return store.state_dir / "plans" / f"{workspace_key}.plan.json"


def _write_plan_view(path: Path, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True).encode("utf-8")
    atomic_write_bytes(path, raw)


def _normalize_baton_entry(item: dict[str, Any], idx: int) -> dict[str, Any]:
    bid = str(item.get("id") or f"B{idx}").strip()
    title = str(item.get("title") or "").strip()
    exit_gate = str(item.get("exit_gate") or "").strip()
    if not bid or not title or not exit_gate:
        raise ValidationError("INVALID_PLAN", f"Baton #{idx} must define id, title, and exit_gate.")
    status = str(item.get("status") or "pending").strip()
    return {
        "id": bid,
        "title": title,
        "exit_gate": exit_gate,
        "target_tokens": int(item.get("target_tokens") or 70000),
        "status": status,
    }


def save_plan(
    store: BatonStore,
    workspace_key: str,
    plan: dict[str, Any],
    *,
    chain_id: str = "",
) -> dict[str, Any]:
    """Persist plan transactionally in SQLite keyed by (workspace_key, chain_id) and update preview JSON."""
    cid = str(chain_id or "").strip()
    saved = store.save_plan(workspace_key, plan, chain_id=cid)
    _write_plan_view(_plan_path(store, workspace_key, cid), saved)
    return saved


def load_plan(
    store: BatonStore,
    workspace_key: str,
    *,
    chain_id: str = "",
) -> dict[str, Any] | None:
    """Load plan from SQLite by (workspace_key, chain_id), migrating legacy JSON view if present."""
    cid = str(chain_id or "").strip()
    plan = store.load_plan(workspace_key, chain_id=cid)
    if plan is not None:
        return plan
    legacy_path = Path(to_win_long_path(_plan_path(store, workspace_key, cid)))
    if legacy_path.exists():
        loaded = json.loads(legacy_path.read_text(encoding="utf-8"))
        return store.save_plan(workspace_key, loaded, chain_id=cid)
    return None


def init_plan(
    store: BatonStore,
    workspace_key: str,
    *,
    goal: str,
    batons: list[dict[str, Any]],
    overwrite: bool = False,
    chain_id: str = "",
) -> dict[str, Any]:
    """Initialize a structured baton plan keyed by (workspace_key, chain_id)."""
    if not goal.strip():
        raise ValidationError("INVALID_PLAN", "Plan goal must be non-empty.")
    if not batons:
        raise ValidationError("INVALID_PLAN", "Plan must include at least one baton stage.")

    cid = str(chain_id or "").strip()
    existing = load_plan(store, workspace_key, chain_id=cid)
    if existing is not None and not overwrite:
        raise ValidationError("PLAN_EXISTS", "A baton plan already exists; pass overwrite=True to replace.")

    normalized_batons: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(batons, start=1):
        entry = _normalize_baton_entry(item, idx)
        entry["status"] = "pending"
        if entry["id"] in seen_ids:
            raise ValidationError("INVALID_PLAN", f"Duplicate baton id: {entry['id']!r}")
        seen_ids.add(entry["id"])
        normalized_batons.append(entry)

    now_iso = utc_now_iso()
    plan = {
        "schema": PLAN_SCHEMA_VERSION,
        "workspace_key": workspace_key,
        "chain_id": cid,
        "goal": goal.strip(),
        "lifecycle_state": "active",
        "batons": normalized_batons,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    return save_plan(store, workspace_key, plan, chain_id=cid)


def insert_baton(
    store: BatonStore,
    workspace_key: str,
    baton: dict[str, Any],
    *,
    after_baton_id: str | None = None,
    index: int | None = None,
    chain_id: str = "",
) -> dict[str, Any]:
    """Insert a new baton stage into an existing (workspace_key, chain_id) plan."""
    cid = str(chain_id or "").strip()
    plan = load_plan(store, workspace_key, chain_id=cid)
    if plan is None:
        raise ValidationError("PLAN_NOT_FOUND", "No baton plan initialized for this worktree/chain.")

    batons = list(plan.get("batons") or [])
    entry = _normalize_baton_entry(baton, len(batons) + 1)
    if any(b["id"] == entry["id"] for b in batons):
        raise ValidationError("INVALID_PLAN", f"Duplicate baton id: {entry['id']!r}")

    if after_baton_id is not None:
        pos = next((i + 1 for i, b in enumerate(batons) if b["id"] == after_baton_id), None)
        if pos is None:
            raise ValidationError("BATON_NOT_FOUND", f"Baton id {after_baton_id!r} not found in plan.")
        batons.insert(pos, entry)
    elif index is not None:
        pos = max(0, min(int(index), len(batons)))
        batons.insert(pos, entry)
    else:
        batons.append(entry)

    plan["batons"] = batons
    if plan.get("lifecycle_state") == "complete":
        plan["lifecycle_state"] = "active"
    plan["updated_at"] = utc_now_iso()
    return save_plan(store, workspace_key, plan, chain_id=cid)


def mark_baton_done(
    store: BatonStore,
    workspace_key: str,
    baton_id: str,
    *,
    awaiting_review: bool = False,
    chain_id: str = "",
) -> dict[str, Any]:
    """Mark a baton done. Never pre-marks the next baton as in_progress before claim."""
    cid = str(chain_id or "").strip()
    plan = load_plan(store, workspace_key, chain_id=cid)
    if plan is None:
        raise ValidationError("PLAN_NOT_FOUND", "No baton plan initialized for this worktree.")

    matched = False
    for baton in plan["batons"]:
        if baton["id"] == baton_id:
            baton["status"] = "done"
            matched = True
            break
    if not matched:
        raise ValidationError("BATON_NOT_FOUND", f"Baton id {baton_id!r} not found in plan.")

    remaining = [b for b in plan["batons"] if b["status"] != "done"]
    if not remaining:
        plan["lifecycle_state"] = "complete"
    elif awaiting_review:
        plan["lifecycle_state"] = "awaiting_review"
    else:
        # Next baton stays 'ready' (NOT 'in_progress') until target claim completes.
        remaining[0]["status"] = "ready"
        plan["lifecycle_state"] = "active"

    plan["updated_at"] = utc_now_iso()
    return save_plan(store, workspace_key, plan, chain_id=cid)


def mark_next_baton_in_progress(
    store: BatonStore,
    workspace_key: str,
    *,
    chain_id: str = "",
) -> dict[str, Any] | None:
    """Transition the first ready/pending baton to in_progress ONLY after target claim succeeds."""
    cid = str(chain_id or "").strip()
    plan = load_plan(store, workspace_key, chain_id=cid)
    if plan is None:
        return None
    for baton in plan["batons"]:
        if baton["status"] in ("ready", "pending"):
            baton["status"] = "in_progress"
            plan["updated_at"] = utc_now_iso()
            return save_plan(store, workspace_key, plan, chain_id=cid)
    return plan


def set_plan_lifecycle_state(
    store: BatonStore,
    workspace_key: str,
    state: str,
    *,
    chain_id: str = "",
) -> dict[str, Any]:
    if state not in ("active", *TERMINAL_BATON_STATES):
        raise ValidationError("INVALID_PLAN_STATE", f"Unsupported plan lifecycle state: {state!r}")
    cid = str(chain_id or "").strip()
    plan = load_plan(store, workspace_key, chain_id=cid)
    if plan is None:
        raise ValidationError("PLAN_NOT_FOUND", "No baton plan initialized for this worktree.")
    plan["lifecycle_state"] = state
    plan["updated_at"] = utc_now_iso()
    return save_plan(store, workspace_key, plan, chain_id=cid)


def resolve_auto_relay_allowed(
    plan: dict[str, Any] | None,
    *,
    requested_auto_relay: bool,
    explicit_terminal_state: str | None = None,
) -> tuple[bool, str]:
    """Terminal states ALWAYS override explicit --auto-relay flags."""
    if explicit_terminal_state in TERMINAL_BATON_STATES:
        return False, f"terminal_override:{explicit_terminal_state}"
    if plan is not None:
        state = str(plan.get("lifecycle_state", "active"))
        if state in TERMINAL_BATON_STATES:
            return False, f"plan_terminal_override:{state}"
        all_done = bool(plan.get("batons")) and all(b.get("status") == "done" for b in plan["batons"])
        if all_done:
            return False, "plan_all_batons_done"
    if not requested_auto_relay:
        return False, "auto_relay_disabled"
    return True, "auto_relay_allowed"
