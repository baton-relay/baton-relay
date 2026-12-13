# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Canonical six-section English snapshot contract, pack, verify, and atomic resume."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

from .constants import (
    CANONICAL_SECTIONS,
    DEFAULT_STALE_READY_TTL_SEC,
    MANIFEST_SCHEMA_VERSION,
    MAX_ARTIFACTS,
    MAX_DECISIONS,
    MAX_FIELD_BYTES,
    MAX_NEXT_ACTION_BYTES,
    MAX_NEXT_ACTIONS,
    MAX_OPEN_ISSUES,
    MAX_SNAPSHOT_BYTES,
    SCHEMA_VERSION,
    SIGNAL_SCHEMA_VERSION,
)
from .errors import DriftError, SupersededRevokedError, ValidationError
from .fence import fence_untrusted_data, sanitize_untrusted_text, truncate_utf8_bytes
from .focus import hash_worktree_file, read_focus_slice, verify_focus_slice
from .git_baseline import GitBaseline, capture_git_baseline, compare_git_baselines
from .lanes import extract_lane_label, format_short_ref, normalize_lane_label
from .plan import (
    load_plan,
    mark_baton_done,
    mark_next_baton_in_progress,
    resolve_auto_relay_allowed,
)
from .storage import BatonStore, atomic_write_bytes, generate_handoff_id, utc_now_iso

_PLACEHOLDER_STRINGS = frozenset(
    {
        "",
        "-",
        "...",
        "tbd",
        "todo",
        "none",
        "n/a",
        "na",
        "placeholder",
        "continue",
        "continue task",
        "continue previous task",
        "resume work",
    }
)


def _is_substantive(text: str) -> bool:
    cleaned = sanitize_untrusted_text(text, single_line=True)
    if len(cleaned) < 4:
        return False
    return cleaned.lower().strip(" .!?:;-_") not in _PLACEHOLDER_STRINGS


def _normalize_list(
    raw: Any,
    *,
    max_items: int,
    max_item_bytes: int,
    field_name: str,
) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValidationError("SCHEMA_ERROR", f"Field {field_name!r} must be a list of strings.")
    items: list[str] = []
    for entry in raw:
        if not isinstance(entry, str):
            raise ValidationError("SCHEMA_ERROR", f"Entries in {field_name!r} must be strings.")
        cleaned = sanitize_untrusted_text(entry, single_line=True)
        if not cleaned:
            continue
        trimmed, _ = truncate_utf8_bytes(cleaned, max_item_bytes)
        if trimmed:
            items.append(trimmed)
        if len(items) >= max_items:
            break
    return items


def _render_snapshot_markdown(
    *,
    handoff_id: str,
    chain_id: str,
    relay_seq: int,
    goal: str,
    checkpoint: str,
    decisions: list[str],
    artifacts: list[dict[str, Any]],
    open_issues: list[str],
    next_actions: list[str],
    provenance_lines: list[str],
) -> str:
    """Render canonical six-section English snapshot in deterministic order."""
    lines: list[str] = [
        f"# Baton Handoff Snapshot ({handoff_id})",
        "",
        f"## 1. {CANONICAL_SECTIONS[0]}",
        f"- Goal: {goal}",
        f"- Checkpoint: {checkpoint}",
        "",
        f"## 2. {CANONICAL_SECTIONS[1]}",
    ]
    if decisions:
        lines.extend(f"- {item}" for item in decisions)
    else:
        lines.append("- None recorded.")

    lines.extend(["", f"## 3. {CANONICAL_SECTIONS[2]}"])
    if artifacts:
        for art in artifacts:
            # Never truncate SHA-256 digests in snapshots
            lines.append(f"- `{art['rel_path']}` | {art['bytes']} B | sha256:{art['sha256']}")
    else:
        lines.append("- None tracked.")

    lines.extend(["", f"## 4. {CANONICAL_SECTIONS[3]}"])
    if open_issues:
        lines.extend(f"- {item}" for item in open_issues)
    else:
        lines.append("- None open.")

    lines.extend(["", f"## 5. {CANONICAL_SECTIONS[4]}"])
    for idx, act in enumerate(next_actions, start=1):
        lines.append(f"{idx}. {act}")

    lines.extend(["", f"## 6. {CANONICAL_SECTIONS[5]}"])
    lines.append(f"- schema: {SCHEMA_VERSION} | chain_id: {chain_id} | relay_seq: {relay_seq}")
    for pline in provenance_lines:
        lines.append(f"- {pline}")

    return "\n".join(lines) + "\n"


def build_canonical_snapshot(
    *,
    handoff_id: str,
    chain_id: str,
    relay_seq: int,
    goal: str,
    checkpoint: str,
    decisions: list[str],
    artifacts: list[dict[str, Any]],
    open_issues: list[str],
    next_actions: list[str],
    provenance_lines: list[str],
) -> tuple[str, dict[str, Any]]:
    """Deterministically trim and validate serialized snapshot <= 4096 UTF-8 bytes.

    Validates the final serialized artifact to prevent empty-shell bypasses
    (e.g., --input-json '{}') and guarantees next_actions[0] and full SHA-256
    digests are never silently dropped or truncated.
    """
    norm_goal, _ = truncate_utf8_bytes(sanitize_untrusted_text(goal, single_line=True), MAX_FIELD_BYTES)
    norm_ckpt, _ = truncate_utf8_bytes(sanitize_untrusted_text(checkpoint, single_line=True), MAX_FIELD_BYTES)

    valid_actions = [a for a in next_actions if _is_substantive(a)]
    if not _is_substantive(norm_goal):
        raise ValidationError("EMPTY_HANDOFF", "Snapshot goal must be substantive and non-empty.")
    if not _is_substantive(norm_ckpt):
        raise ValidationError("EMPTY_HANDOFF", "Snapshot checkpoint summary must be substantive and non-empty.")
    if not valid_actions:
        raise ValidationError(
            "EMPTY_HANDOFF",
            "Snapshot must include at least one substantive executable next action.",
        )

    cur_decisions = list(decisions)
    cur_issues = list(open_issues)
    cur_actions = list(valid_actions[:MAX_NEXT_ACTIONS])
    cur_artifacts = list(artifacts[:MAX_ARTIFACTS])
    cur_prov = list(provenance_lines)
    trimmed_fields: list[str] = []

    def _render() -> str:
        return _render_snapshot_markdown(
            handoff_id=handoff_id,
            chain_id=chain_id,
            relay_seq=relay_seq,
            goal=norm_goal,
            checkpoint=norm_ckpt,
            decisions=cur_decisions,
            artifacts=cur_artifacts,
            open_issues=cur_issues,
            next_actions=cur_actions,
            provenance_lines=cur_prov,
        )

    rendered = _render()
    # Deterministic trimming order preserving next_actions[0] and full SHA-256 digests
    while len(rendered.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        if cur_issues:
            cur_issues.pop()
            trimmed_fields.append("open_issues")
        elif cur_decisions:
            cur_decisions.pop()
            trimmed_fields.append("decisions")
        elif len(cur_actions) > 1:
            cur_actions.pop()
            trimmed_fields.append("next_actions")
        elif len(cur_prov) > 1:
            cur_prov.pop()
            trimmed_fields.append("provenance")
        elif len(norm_ckpt.encode("utf-8")) > 160:
            norm_ckpt, _ = truncate_utf8_bytes(norm_ckpt, max(120, len(norm_ckpt.encode("utf-8")) - 80))
            trimmed_fields.append("checkpoint")
        elif len(norm_goal.encode("utf-8")) > 160:
            norm_goal, _ = truncate_utf8_bytes(norm_goal, max(120, len(norm_goal.encode("utf-8")) - 80))
            trimmed_fields.append("goal")
        elif len(cur_artifacts) > 1:
            # Drop trailing artifact entry rather than ever truncating a SHA-256 digest
            cur_artifacts.pop()
            trimmed_fields.append("artifacts")
        else:
            break
        rendered = _render()

    final_bytes = len(rendered.encode("utf-8"))
    if final_bytes > MAX_SNAPSHOT_BYTES:
        raise ValidationError(
            "SNAPSHOT_TOO_LARGE",
            f"Final serialized snapshot ({final_bytes} B) exceeds {MAX_SNAPSHOT_BYTES} B hard limit.",
            {"bytes": final_bytes, "limit": MAX_SNAPSHOT_BYTES},
        )

    # Final post-serialization anti-empty-shell check
    for section in CANONICAL_SECTIONS:
        if section not in rendered:
            raise ValidationError("EMPTY_HANDOFF", f"Serialized snapshot missing canonical section: {section}")
    if not cur_actions or not _is_substantive(cur_actions[0]) or f"1. {cur_actions[0]}" not in rendered:
        raise ValidationError(
            "EMPTY_HANDOFF",
            "Final serialized snapshot lost substantive first next action.",
        )

    stats = {
        "snapshot_bytes": final_bytes,
        "trimmed_fields": sorted(set(trimmed_fields)),
        "kept_artifacts": len(cur_artifacts),
        "kept_next_actions": len(cur_actions),
    }
    return rendered, stats


def _write_t2_handoff_signal(
    state_dir: Path,
    workspace_key: str,
    *,
    run_id: str,
    handoff_id: str,
    cost_usd: float = 0.0,
    terminal_state: str | None = None,
) -> tuple[Path, str]:
    target = state_dir.resolve() / "signals" / workspace_key / ".handoff_ready.json"
    signal_id = f"sig_{secrets.token_hex(8)}"
    payload: dict[str, Any] = {
        "schema": SIGNAL_SCHEMA_VERSION,
        "signal_id": signal_id,
        "run_id": run_id,
        "workspace_key": workspace_key,
        "handoff_id": handoff_id,
        "cost_usd": float(cost_usd),
        "cancelled": False,
        "created_at": utc_now_iso(),
    }
    if terminal_state:
        payload["terminal_state"] = str(terminal_state)
    raw = (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(target, raw)
    return target, signal_id


def pack_handoff(
    store: BatonStore,
    worktree_root: Path,
    payload: dict[str, Any],
    *,
    auto_relay: bool = False,
    baton_done: str | None = None,
    awaiting_review: bool = False,
    terminal_state: str | None = None,
    emit_t2_signal: bool = False,
    t2_run_id: str | None = None,
    chain_id: str | None = None,
    relay_seq: int | None = None,
    lane_label: str | None = None,
    source_conv_id: str | None = None,
    source_slot: str | None = None,
    supersede_prev: bool = False,
    held: bool = False,
    parent_handoff_id: str | None = None,
    claim_token_hash: str | None = None,
    target_conv_id: str | None = None,
    extra_json: dict[str, Any] | str | None = None,
    ordered_snapshot_name: bool = False,
) -> dict[str, Any]:
    """Pack a verified, immutable <=4096B handoff snapshot into user-local state."""
    if not isinstance(payload, dict) or not payload:
        raise ValidationError("EMPTY_HANDOFF", "Pack input payload cannot be empty.")

    resolved_t2_run_id = str(
        t2_run_id or payload.get("t2_run_id") or os.environ.get("BATON_T2_RUN_ID") or ""
    ).strip()
    t2_signal_active = bool(emit_t2_signal or resolved_t2_run_id)
    if t2_signal_active and not resolved_t2_run_id:
        raise ValidationError(
            "MISSING_T2_RUN_ID",
            "Emitting a T2 readiness signal requires --t2-run-id or BATON_T2_RUN_ID.",
        )

    ws_key = store.ensure_worktree(worktree_root)
    git_base = capture_git_baseline(worktree_root)

    goal = str(payload.get("goal") or "")
    checkpoint = str(payload.get("checkpoint") or payload.get("summary") or "")
    decisions = _normalize_list(
        payload.get("decisions"), max_items=MAX_DECISIONS, max_item_bytes=MAX_FIELD_BYTES, field_name="decisions"
    )
    open_issues = _normalize_list(
        payload.get("open_issues"), max_items=MAX_OPEN_ISSUES, max_item_bytes=MAX_FIELD_BYTES, field_name="open_issues"
    )
    next_actions = _normalize_list(
        payload.get("next_actions"),
        max_items=MAX_NEXT_ACTIONS,
        max_item_bytes=MAX_NEXT_ACTION_BYTES,
        field_name="next_actions",
    )

    raw_artifacts = payload.get("artifacts") or []
    if not isinstance(raw_artifacts, list):
        raise ValidationError("SCHEMA_ERROR", "Field 'artifacts' must be a list of worktree-relative paths.")
    if len(raw_artifacts) > MAX_ARTIFACTS:
        raise ValidationError(
            "TOO_MANY_ARTIFACTS",
            f"Artifacts count ({len(raw_artifacts)}) exceeds hard limit ({MAX_ARTIFACTS}).",
        )

    artifacts_meta: list[dict[str, Any]] = []
    seen_rel: set[str] = set()
    for item in raw_artifacts:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError("SCHEMA_ERROR", "Each artifact entry must be a non-empty relative path.")
        canonical_rel, digest, size_bytes = hash_worktree_file(worktree_root, item)
        if canonical_rel in seen_rel:
            continue
        seen_rel.add(canonical_rel)
        artifacts_meta.append(
            {
                "rel_path": canonical_rel,
                "sha256": digest,
                "bytes": size_bytes,
                "scope": "full_file",
            }
        )

    focus_meta: dict[str, Any] | None = None
    focus_spec = payload.get("focus")
    if focus_spec:
        if not isinstance(focus_spec, str):
            raise ValidationError("SCHEMA_ERROR", "Field 'focus' must be a string spec.")
        fslice = read_focus_slice(worktree_root, focus_spec)
        focus_meta = fslice.metadata_dict()

    explicit_chain_id = str(chain_id if chain_id is not None else (payload.get("chain_id") or "")).strip()
    raw_relay_seq = relay_seq if relay_seq is not None else payload.get("relay_seq")
    explicit_source_conv = str(
        source_conv_id if source_conv_id is not None else (payload.get("source_conv_id") or "")
    ).strip() or None
    explicit_source_slot = str(
        source_slot if source_slot is not None else (payload.get("source_slot") or "")
    ).strip() or None
    explicit_parent_hid = str(
        parent_handoff_id if parent_handoff_id is not None else (payload.get("parent_handoff_id") or "")
    ).strip() or None
    explicit_tok_hash = str(
        claim_token_hash if claim_token_hash is not None else (payload.get("claim_token_hash") or "")
    ).strip() or None
    explicit_target_conv = str(
        target_conv_id if target_conv_id is not None else (payload.get("target_conv_id") or "")
    ).strip() or None
    effective_held = bool(held or payload.get("held"))
    effective_supersede_prev = bool(supersede_prev or payload.get("supersede_prev"))

    # Strict chain continuation (RC-3.1 fix): never inherit another chain blindly by workspace_key.
    lookup_conv_id = explicit_source_conv or (f"t2_run:{resolved_t2_run_id}" if resolved_t2_run_id else None)
    supersede_handoff_id: str | None = None
    prev_slot_rec = (
        store.get_source_slot_record(
            workspace_key=ws_key,
            source_conv_id=explicit_source_conv,
            source_slot=explicit_source_slot,
        )
        if explicit_source_conv and effective_supersede_prev
        else None
    )
    if prev_slot_rec is not None and str(prev_slot_rec["status"]) == "ready":
        resolved_chain_id = str(prev_slot_rec["chain_id"])
        resolved_relay_seq = int(prev_slot_rec["relay_seq"])
    elif explicit_chain_id:
        resolved_chain_id = explicit_chain_id
        prev_active = store.get_active_in_progress_handoff(
            workspace_key=ws_key,
            source_conv_id=lookup_conv_id,
            chain_id=explicit_chain_id,
        ) or store.get_active_in_progress_handoff(
            workspace_key=ws_key,
            chain_id=explicit_chain_id,
        )
        if raw_relay_seq is not None:
            resolved_relay_seq = int(raw_relay_seq)
        elif prev_active is not None:
            resolved_relay_seq = int(prev_active["relay_seq"]) + 1
        else:
            resolved_relay_seq = store.get_next_seq_for_chain(ws_key, explicit_chain_id)
        if prev_active is not None:
            supersede_handoff_id = str(prev_active["handoff_id"])
            if explicit_parent_hid is None:
                explicit_parent_hid = str(prev_active["handoff_id"])
    elif lookup_conv_id:
        prev_active = store.get_active_in_progress_handoff(
            workspace_key=ws_key,
            source_conv_id=lookup_conv_id,
        )
        if prev_active is not None:
            resolved_chain_id = str(prev_active["chain_id"])
            resolved_relay_seq = int(raw_relay_seq) if raw_relay_seq is not None else (int(prev_active["relay_seq"]) + 1)
            supersede_handoff_id = str(prev_active["handoff_id"])
            if explicit_parent_hid is None:
                explicit_parent_hid = str(prev_active["handoff_id"])
        else:
            resolved_chain_id = f"chain_{secrets.token_hex(6)}"
            resolved_relay_seq = int(raw_relay_seq) if raw_relay_seq is not None else 1
    else:
        resolved_chain_id = f"chain_{secrets.token_hex(6)}"
        resolved_relay_seq = int(raw_relay_seq) if raw_relay_seq is not None else 1

    raw_lane_label = lane_label if lane_label is not None else payload.get("lane_label")
    resolved_lane_label = normalize_lane_label(str(raw_lane_label)) if raw_lane_label else ""
    if not resolved_lane_label:
        existing_lane = store.get_lane(ws_key, chain_id=resolved_chain_id)
        if existing_lane is None or not str(existing_lane.get("lane_label") or "").strip():
            resolved_lane_label = extract_lane_label(
                task=str(payload.get("task") or ""),
                goal=goal,
                stage=str(payload.get("current_stage") or payload.get("stage") or ""),
            )

    handoff_id = generate_handoff_id()

    prov_lines = [
        f"git_head: {git_base.head_oid} | branch: {git_base.branch or 'none'} | dirty: {str(git_base.dirty).lower()}",
    ]
    if focus_meta:
        prov_lines.append(
            f"focus: {focus_meta['rel_path']} ({focus_meta['scope']}) sha256:{focus_meta['slice_sha256']}"
        )

    snapshot_md, render_stats = build_canonical_snapshot(
        handoff_id=handoff_id,
        chain_id=resolved_chain_id,
        relay_seq=resolved_relay_seq,
        goal=goal,
        checkpoint=checkpoint,
        decisions=decisions,
        artifacts=artifacts_meta,
        open_issues=open_issues,
        next_actions=next_actions,
        provenance_lines=prov_lines,
    )

    plan_chain_id = resolved_chain_id
    plan = load_plan(store, ws_key, chain_id=resolved_chain_id)
    if plan is None:
        plan_chain_id = ""
        plan = load_plan(store, ws_key, chain_id="")
    if baton_done:
        plan = mark_baton_done(
            store, ws_key, baton_done, awaiting_review=awaiting_review, chain_id=plan_chain_id
        )

    effective_terminal_state = terminal_state or ("awaiting_review" if awaiting_review else None)
    allow_relay, relay_reason = resolve_auto_relay_allowed(
        plan,
        requested_auto_relay=auto_relay,
        explicit_terminal_state=effective_terminal_state,
    )

    handoff_status = "ready"
    if effective_terminal_state == "complete":
        handoff_status = "consumed"
    elif effective_terminal_state == "cancelled":
        handoff_status = "cancelled"

    manifest = {
        "schema": MANIFEST_SCHEMA_VERSION,
        "handoff_id": handoff_id,
        "workspace_key": ws_key,
        "chain_id": resolved_chain_id,
        "relay_seq": resolved_relay_seq,
        "lane_label": resolved_lane_label,
        "created_at": utc_now_iso(),
        "git_baseline": git_base.to_dict(),
        "artifacts": artifacts_meta,
        "focus": focus_meta,
        "auto_relay_allowed": allow_relay,
        "auto_relay_reason": relay_reason,
        "render_stats": render_stats,
    }
    if effective_terminal_state:
        manifest["terminal_state"] = effective_terminal_state

    saved = store.save_handoff(
        handoff_id=handoff_id,
        workspace_key=ws_key,
        chain_id=resolved_chain_id,
        relay_seq=resolved_relay_seq,
        snapshot_markdown=snapshot_md,
        manifest=manifest,
        status=handoff_status,
        supersede_handoff_id=supersede_handoff_id,
        lane_label=resolved_lane_label,
        source_conv_id=explicit_source_conv,
        source_slot=explicit_source_slot,
        claim_token_hash=explicit_tok_hash,
        held=effective_held,
        parent_handoff_id=explicit_parent_hid,
        target_conv_id=explicit_target_conv,
        extra_json=extra_json if extra_json is not None else payload.get("extra_json"),
        supersede_prev=effective_supersede_prev,
        ordered_snapshot_name=ordered_snapshot_name,
    )
    saved["auto_relay_allowed"] = allow_relay
    saved["auto_relay_reason"] = relay_reason
    saved["git_baseline"] = git_base.to_dict()
    saved["artifacts"] = artifacts_meta
    saved["focus"] = focus_meta
    if effective_terminal_state:
        saved["terminal_state"] = effective_terminal_state
    if t2_signal_active:
        sig_path, sig_id = _write_t2_handoff_signal(
            store.state_dir,
            ws_key,
            run_id=resolved_t2_run_id,
            handoff_id=handoff_id,
            terminal_state=effective_terminal_state,
        )
        saved["t2_signal_path"] = str(sig_path)
        saved["t2_signal_id"] = sig_id
    return saved


def resume_handoff(
    store: BatonStore,
    worktree_root: Path,
    *,
    handoff_id: str | None = None,
    chain_id: str | None = None,
    ref: str | None = None,
    inspect_only: bool = False,
    claimer_id: str | None = None,
    owner_id: str | None = None,
    claim_token: str | None = None,
    allow_manual_override: bool = False,
    allow_git_worktree_drift: bool = False,
    stale_ready_ttl_sec: float | None = DEFAULT_STALE_READY_TTL_SEC,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Verify full digests and Git baseline, render fenced data, and atomically claim."""
    ws_key = store.ensure_worktree(worktree_root)
    env_t2 = str(os.environ.get("BATON_T2_RUN_ID") or "").strip()
    resolved_actor = (owner_id if owner_id is not None else claimer_id) or (
        f"t2_run:{env_t2}" if env_t2 else None
    )
    record = store.resolve_handoff_record(
        workspace_key=ws_key,
        handoff_id=handoff_id,
        chain_id=chain_id,
        ref=ref,
        owner_id=resolved_actor,
        stale_ready_ttl_sec=stale_ready_ttl_sec,
        now_ts=now_ts,
    )
    if not inspect_only and str(record.get("status")) == "revoked":
        raise SupersededRevokedError(
            f"Handoff {record['handoff_id']!r} was revoked by newer generation ({record.get('revoked_by') or 'unknown'}).",
            {
                "handoff_id": str(record["handoff_id"]),
                "status": "revoked",
                "revoked_by": str(record.get("revoked_by") or ""),
                "chain_id": str(record["chain_id"]),
                "seq": int(record["relay_seq"]),
                "generation": int(record.get("generation") or 1),
            },
        )
    snapshot_md, manifest = store.load_verified_payload(record)

    # 1. Verify all tracked artifacts with full SHA-256 (always checked before claim)
    artifact_checks: list[dict[str, Any]] = []
    for art in manifest.get("artifacts") or []:
        rel_path = str(art["rel_path"])
        expected_sha = str(art["sha256"])
        try:
            canonical_rel, actual_sha, actual_size = hash_worktree_file(worktree_root, rel_path)
        except ValidationError as exc:
            raise DriftError(
                "ARTIFACT_DRIFT",
                f"Tracked artifact missing or inaccessible: {rel_path}",
                {"rel_path": rel_path, "expected_sha256": expected_sha, "cause": exc.code},
            ) from exc

        if actual_sha != expected_sha:
            raise DriftError(
                "ARTIFACT_DRIFT",
                f"Artifact SHA-256 mismatch for {canonical_rel}; claim blocked.",
                {
                    "rel_path": canonical_rel,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                    "expected_bytes": int(art["bytes"]),
                    "actual_bytes": actual_size,
                },
            )
        artifact_checks.append(
            {"rel_path": canonical_rel, "sha256": actual_sha, "bytes": actual_size, "status": "verified"}
        )

    # 2. Verify focus slice digest if present and render with fresh random nonce fence
    fenced_focus = None
    focus_meta = manifest.get("focus")
    if focus_meta:
        verified_slice = verify_focus_slice(worktree_root, focus_meta)
        fenced_focus = verified_slice.render_fenced(ref_id=str(record["handoff_id"]))

    # 3. Verify pack-time vs resume-time Git baseline
    expected_git = GitBaseline.from_dict(manifest.get("git_baseline") or {})
    current_git = capture_git_baseline(worktree_root)
    git_drift_code, git_drift_details = compare_git_baselines(expected_git, current_git)
    if git_drift_code == "GIT_HEAD_DRIFT":
        raise DriftError(
            "GIT_HEAD_DRIFT",
            "Repository HEAD moved since handoff was packed; claim blocked.",
            git_drift_details,
        )
    if git_drift_code == "GIT_WORKTREE_DRIFT" and not allow_git_worktree_drift:
        raise DriftError(
            "GIT_WORKTREE_DRIFT",
            "Working tree state changed since handoff was packed; claim blocked.",
            git_drift_details,
        )

    # 4. Wrap snapshot text itself inside a fresh random untrusted data fence
    fenced_snapshot = fence_untrusted_data(
        snapshot_md,
        source="snapshot_text",
        ref_id=str(record["handoff_id"]),
    )

    claim_result: dict[str, Any] | None = None
    if not inspect_only:
        actor = resolved_actor or f"session_{secrets.token_hex(6)}"
        claim_result = store.claim_handoff_atomic(
            handoff_id=str(record["handoff_id"]),
            workspace_key=ws_key,
            owner_id=actor,
            claim_token=claim_token,
            allow_manual_override=allow_manual_override,
            stale_ready_ttl_sec=stale_ready_ttl_sec,
            now_ts=now_ts,
        )
        if not claim_result.get("idempotent_replay"):
            rec_chain = str(record["chain_id"])
            if load_plan(store, ws_key, chain_id=rec_chain) is not None:
                mark_next_baton_in_progress(store, ws_key, chain_id=rec_chain)
            else:
                mark_next_baton_in_progress(store, ws_key, chain_id="")

    lane_no = int(record.get("lane_no") or 0)
    relay_seq = int(record.get("relay_seq") or 0)
    generation = int(record.get("generation") or 1)
    emitted_bytes = fenced_snapshot.byte_length + (fenced_focus.byte_length if fenced_focus else 0)
    return {
        "ok": True,
        "mode": "inspect" if inspect_only else "claimed",
        "handoff_id": str(record["handoff_id"]),
        "workspace_key": ws_key,
        "chain_id": str(record["chain_id"]),
        "relay_seq": relay_seq,
        "seq": relay_seq,
        "lane_no": lane_no,
        "lane_label": str(record.get("lane_label") or ""),
        "generation": generation,
        "short_ref": format_short_ref(lane_no, relay_seq, generation, include_gen=(generation > 1)),
        "status": str(record["status"]) if inspect_only else str((claim_result or {}).get("status", "in_progress")),
        "idempotent_replay": bool((claim_result or {}).get("idempotent_replay", False)),
        "claim": claim_result,
        "snapshot_sha256": str(record["snapshot_sha256"]),
        "snapshot_bytes": int(record["snapshot_bytes"]),
        "emitted_fenced_bytes": emitted_bytes,
        "verified_artifacts": artifact_checks,
        "git_baseline": current_git.to_dict(),
        "fenced_snapshot": fenced_snapshot.rendered,
        "snapshot_nonce": fenced_snapshot.nonce,
        "fenced_focus": fenced_focus.rendered if fenced_focus else None,
        "focus_nonce": fenced_focus.nonce if fenced_focus else None,
    }
