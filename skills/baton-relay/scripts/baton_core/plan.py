# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Strategic baton plan management with strict terminal-state precedence."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

from .constants import PLAN_SCHEMA_VERSION, TERMINAL_BATON_STATES
from .errors import ValidationError
from .storage import BatonStore, utc_now_iso


def _plan_path(store: BatonStore, workspace_key: str) -> Path:
    return store.state_dir / "plans" / f"{workspace_key}.plan.json"


def _write_plan_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True).encode("utf-8")
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        os.close(fd)
    os.replace(str(tmp), str(path))


def init_plan(
    store: BatonStore,
    workspace_key: str,
    *,
    goal: str,
    batons: list[dict[str, Any]],
    overwrite: bool = False,
) -> dict[str, Any]:
    """Initialize a structured baton plan inside the user-local state directory."""
    if not goal.strip():
        raise ValidationError("INVALID_PLAN", "Plan goal must be non-empty.")
    if not batons:
        raise ValidationError("INVALID_PLAN", "Plan must include at least one baton stage.")

    path = _plan_path(store, workspace_key)
    if path.exists() and not overwrite:
        raise ValidationError("PLAN_EXISTS", "A baton plan already exists; pass overwrite=True to replace.")

    normalized_batons: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(batons, start=1):
        bid = str(item.get("id") or f"B{idx}").strip()
        title = str(item.get("title") or "").strip()
        exit_gate = str(item.get("exit_gate") or "").strip()
        if not bid or not title or not exit_gate:
            raise ValidationError("INVALID_PLAN", f"Baton #{idx} must define id, title, and exit_gate.")
        if bid in seen_ids:
            raise ValidationError("INVALID_PLAN", f"Duplicate baton id: {bid!r}")
        seen_ids.add(bid)
        normalized_batons.append(
            {
                "id": bid,
                "title": title,
                "exit_gate": exit_gate,
                "target_tokens": int(item.get("target_tokens") or 70000),
                "status": "pending",
            }
        )

    plan = {
        "schema": PLAN_SCHEMA_VERSION,
        "workspace_key": workspace_key,
        "goal": goal.strip(),
        "lifecycle_state": "active",
        "batons": normalized_batons,
        "created_at": utc_now_iso(),
        "updated_at": utc_now_iso(),
    }
    _write_plan_atomic(path, plan)
    return plan


def load_plan(store: BatonStore, workspace_key: str) -> dict[str, Any] | None:
    path = _plan_path(store, workspace_key)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def mark_baton_done(
    store: BatonStore,
    workspace_key: str,
    baton_id: str,
    *,
    awaiting_review: bool = False,
) -> dict[str, Any]:
    """Mark a baton done. Never pre-marks the next baton as in_progress before claim."""
    plan = load_plan(store, workspace_key)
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
    _write_plan_atomic(_plan_path(store, workspace_key), plan)
    return plan


def mark_next_baton_in_progress(store: BatonStore, workspace_key: str) -> dict[str, Any] | None:
    """Transition the first ready/pending baton to in_progress ONLY after target claim succeeds."""
    plan = load_plan(store, workspace_key)
    if plan is None:
        return None
    for baton in plan["batons"]:
        if baton["status"] in ("ready", "pending"):
            baton["status"] = "in_progress"
            plan["updated_at"] = utc_now_iso()
            _write_plan_atomic(_plan_path(store, workspace_key), plan)
            return plan
    return plan


def set_plan_lifecycle_state(store: BatonStore, workspace_key: str, state: str) -> dict[str, Any]:
    if state not in ("active", *TERMINAL_BATON_STATES):
        raise ValidationError("INVALID_PLAN_STATE", f"Unsupported plan lifecycle state: {state!r}")
    plan = load_plan(store, workspace_key)
    if plan is None:
        raise ValidationError("PLAN_NOT_FOUND", "No baton plan initialized for this worktree.")
    plan["lifecycle_state"] = state
    plan["updated_at"] = utc_now_iso()
    _write_plan_atomic(_plan_path(store, workspace_key), plan)
    return plan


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
