# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Command-line interface for Baton Relay core."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .constants import DEFAULT_STALE_READY_TTL_SEC, EXIT_ERROR, EXIT_OK, TERMINAL_BATON_STATES, VERSION
from .context_gate import UsageObservation, evaluate_context_gate, read_tail_jsonl_observations
from .demo import run_offline_demo
from .errors import BatonError, ValidationError
from .gate_policy import resolve_gate_policy
from .plan import init_plan, insert_baton, load_plan, mark_baton_done, set_plan_lifecycle_state
from .snapshot import pack_handoff, resume_handoff
from .storage import BatonStore, default_state_dir, to_win_long_path, validate_external_state_dir


def _load_json_input(raw_arg: str) -> dict[str, Any]:
    text = raw_arg
    stripped = raw_arg.lstrip()
    if stripped and not stripped.startswith(("{", "[")):
        try:
            fs_path = Path(to_win_long_path(raw_arg))
            if fs_path.exists() and fs_path.is_file():
                text = fs_path.read_text(encoding="utf-8")
        except OSError:
            text = raw_arg
    else:
        try:
            path = Path(raw_arg)
            if path.exists() and path.is_file():
                text = path.read_text(encoding="utf-8")
        except OSError:
            text = raw_arg
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError("INVALID_JSON", f"Failed to parse JSON input: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError("SCHEMA_ERROR", "JSON input root must be an object.")
    return data


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, indent=2) + "\n")
        return
    if payload.get("demo") == "fixed_head_artifact_drift_guard":
        sys.stdout.write(
            f"[OK] Baton Relay offline tamper demo passed in {payload['elapsed_ms']} ms\n"
            f"  1. Packed immutable snapshot {payload['handoff_id']} "
            f"({payload['snapshot_bytes']}/{payload['snapshot_limit_bytes']} B)\n"
            f"     artifact: {payload['artifact_rel_path']} sha256:{payload['artifact_sha256']}\n"
            f"  2. Fixed-HEAD artifact tamper blocked with {payload['tamper_check']['detected_code']} "
            f"(status remained unclaimed)\n"
            f"  3. Exact restore verified, fenced focus emitted ({payload['recovery_check']['emitted_fenced_bytes']} B), "
            f"atomic single-claim succeeded, duplicate claim blocked\n"
        )
        return
    if payload.get("view") == "lane_status":
        lanes = payload.get("lanes") or []
        if not lanes:
            sys.stdout.write("No lanes recorded for this worktree.\n")
            return
        for lane in lanes:
            latest = lane.get("latest")
            lbl = lane.get("lane_label") or "-"
            if latest:
                sys.stdout.write(
                    f"{latest['short_ref']} [{lbl}] status={latest['status']} "
                    f"mode={latest['mode']} age={latest['age']} id={latest['handoff_id']}\n"
                )
            else:
                sys.stdout.write(f"{lane['lane_ref']} [{lbl}] status={lane['status']} (empty)\n")
        return
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, indent=2) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="baton", description="Baton Relay deterministic session handoff CLI")
    parser.add_argument("--state-dir", type=Path, default=None, help="Override user-local state directory")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Target worktree root path")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("version", help="Show version")
    sub.add_parser("demo", help="Run zero-dependency 60s fixed-HEAD tamper detection demo in a temp directory")

    p_plan = sub.add_parser("plan", help="Manage strategic baton plan")
    plan_sub = p_plan.add_subparsers(dest="plan_cmd", required=True)
    p_pinit = plan_sub.add_parser("init", help="Initialize baton plan from JSON")
    p_pinit.add_argument("--input-json", required=True, help="JSON string or file path")
    p_pinit.add_argument("--overwrite", action="store_true")
    p_pinit.add_argument("--chain-id", default="")
    p_pshow = plan_sub.add_parser("show", help="Show current baton plan")
    p_pshow.add_argument("--chain-id", default="")
    p_pdone = plan_sub.add_parser("done", help="Mark a baton id completed")
    p_pdone.add_argument("--baton-id", required=True)
    p_pdone.add_argument("--awaiting-review", action="store_true")
    p_pdone.add_argument("--chain-id", default="")
    p_pinsert = plan_sub.add_parser("insert", help="Insert a baton stage into an existing plan")
    p_pinsert.add_argument("--input-json", required=True, help="JSON baton object")
    p_pinsert.add_argument("--after", default=None)
    p_pinsert.add_argument("--chain-id", default="")
    p_pstate = plan_sub.add_parser("set-state", help="Set plan lifecycle state")
    p_pstate.add_argument("--state", required=True, choices=["active", "complete", "awaiting_review", "cancelled"])
    p_pstate.add_argument("--chain-id", default="")

    p_pack = sub.add_parser("pack", aliases=["snapshot"], help="Pack an immutable <=4096B handoff snapshot")
    p_pack.add_argument("--input-json", required=True, help="JSON string or file path with snapshot fields")
    p_pack.add_argument("--auto-relay", action="store_true")
    p_pack.add_argument("--baton-done", default=None)
    p_pack.add_argument("--awaiting-review", action="store_true")
    p_pack.add_argument("--terminal-state", default=None, choices=sorted(TERMINAL_BATON_STATES))
    p_pack.add_argument("--emit-t2-signal", action="store_true")
    p_pack.add_argument("--t2-run-id", default=None)
    p_pack.add_argument("--chain-id", default=None)
    p_pack.add_argument("--relay-seq", type=int, default=None)
    p_pack.add_argument("--lane-label", default=None, help="Short lane label (<=12 chars)")
    p_pack.add_argument("--source-conv-id", default=None, help="Source conversation identifier")
    p_pack.add_argument("--source-slot", default=None, help="Source pack slot identifier")
    p_pack.add_argument("--supersede-prev", action="store_true", help="Replace unclaimed handoff in same source slot")
    p_pack.add_argument("--held", action="store_true", help="Exempt ready handoff from stale folding")
    p_pack.add_argument("--parent-handoff-id", default=None, help="Explicit parent handoff ID")
    p_pack.add_argument("--claim-token-hash", default=None, help="SHA-256 hex digest of one-time claim token")

    p_resume = sub.add_parser("resume", help="Verify digests/Git baseline and atomically claim handoff")
    p_resume.add_argument("--id", dest="handoff_id", default=None, help="Explicit handoff ID")
    p_resume.add_argument("--chain-id", default=None, help="Explicit chain ID")
    p_resume.add_argument("--ref", default=None, help="Short ref (L<n>#<s>, L<n>, or lane_label)")
    p_resume.add_argument("--inspect", action="store_true", help="Verify and render without claiming")
    p_resume.add_argument("--claimer-id", default=None, help="Session claimer identifier")
    p_resume.add_argument("--owner-id", default=None, help="Session owner identifier")
    p_resume.add_argument("--claim-token", default=None, help="One-time claim token secret")
    p_resume.add_argument("--allow-manual-override", action="store_true")
    p_resume.add_argument("--stale-ttl-sec", type=float, default=DEFAULT_STALE_READY_TTL_SEC)
    p_resume.add_argument("--allow-worktree-drift", action="store_true")

    for cmd_name in ("status", "list"):
        p_st = sub.add_parser(cmd_name, help="Show lanes and handoffs grouped by lane number")
        p_st.add_argument("--stale-ttl-sec", type=float, default=DEFAULT_STALE_READY_TTL_SEC)

    p_gate = sub.add_parser("gate", help="Evaluate context horizon gate from a JSONL usage log")
    p_gate.add_argument("--log-file", type=Path, required=True)
    p_gate.add_argument(
        "--cache-semantics",
        required=True,
        choices=["included_in_input", "excluded_from_input", "inclusive", "exclusive", "unknown"],
    )
    p_gate.add_argument("--usage-scope", required=True, choices=["single_turn", "cumulative", "unknown"])
    p_gate.add_argument("--profile", default=None)
    p_gate.add_argument("--soft-limit", type=int, default=None)
    p_gate.add_argument("--hard-limit", type=int, default=None)
    p_gate.add_argument("--lookahead-start", type=int, default=None)
    p_gate.add_argument("--context-window", type=int, default=None)
    p_gate.add_argument("--output-reserve", type=int, default=None)
    p_gate.add_argument("--compact-limit", type=int, default=None)
    p_gate.add_argument("--headroom", type=int, default=None)
    p_gate.add_argument("--window-mode", default=None, choices=["shared", "separate_input"])
    p_gate.add_argument("--compact-disabled", action="store_true", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(args.as_json)

    try:
        if args.command == "version":
            _emit({"ok": True, "version": VERSION}, as_json=True)
            return EXIT_OK

        if args.command == "demo":
            result = run_offline_demo()
            _emit(result, as_json=as_json)
            return EXIT_OK

        if args.command == "gate":
            policy = resolve_gate_policy(
                profile=args.profile,
                hard_limit=args.hard_limit,
                soft_limit=args.soft_limit,
                lookahead_start=args.lookahead_start,
                context_window=args.context_window,
                output_reserve=args.output_reserve,
                compact_limit=args.compact_limit,
                headroom=args.headroom,
                window_mode=args.window_mode,
                compact_disabled=args.compact_disabled,
                state_dir=args.state_dir,
            )
            obs: list[UsageObservation] = read_tail_jsonl_observations(
                args.log_file,
                cache_semantics=args.cache_semantics,
                usage_scope=args.usage_scope,
            )
            ev = evaluate_context_gate(
                obs,
                soft_limit=policy.soft_limit,
                hard_limit=policy.hard_limit,
                lookahead_start=policy.lookahead_start,
            )
            _emit({"ok": True, "gate": ev.to_dict(), "policy": policy.to_dict()}, as_json=True)
            return EXIT_OK

        worktree = args.worktree.resolve()
        effective_state_dir = args.state_dir if args.state_dir is not None else default_state_dir()
        validate_external_state_dir(effective_state_dir, worktree)
        store = BatonStore(state_dir=effective_state_dir, worktree_root=worktree)

        if args.command == "plan":
            ws_key = store.ensure_worktree(worktree)
            p_cid = str(getattr(args, "chain_id", "") or "")
            if args.plan_cmd == "init":
                data = _load_json_input(args.input_json)
                plan = init_plan(
                    store,
                    ws_key,
                    goal=str(data.get("goal") or ""),
                    batons=list(data.get("batons") or []),
                    overwrite=bool(args.overwrite),
                    chain_id=p_cid,
                )
                _emit({"ok": True, "plan": plan}, as_json=True)
            elif args.plan_cmd == "show":
                _emit({"ok": True, "plan": load_plan(store, ws_key, chain_id=p_cid)}, as_json=True)
            elif args.plan_cmd == "done":
                plan = mark_baton_done(
                    store, ws_key, args.baton_id, awaiting_review=bool(args.awaiting_review), chain_id=p_cid
                )
                _emit({"ok": True, "plan": plan}, as_json=True)
            elif args.plan_cmd == "insert":
                data = _load_json_input(args.input_json)
                plan = insert_baton(store, ws_key, data, after_baton_id=args.after, chain_id=p_cid)
                _emit({"ok": True, "plan": plan}, as_json=True)
            elif args.plan_cmd == "set-state":
                plan = set_plan_lifecycle_state(store, ws_key, args.state, chain_id=p_cid)
                _emit({"ok": True, "plan": plan}, as_json=True)
            return EXIT_OK

        if args.command in ("pack", "snapshot"):
            data = _load_json_input(args.input_json)
            res = pack_handoff(
                store,
                worktree,
                data,
                auto_relay=bool(args.auto_relay),
                baton_done=args.baton_done,
                awaiting_review=bool(args.awaiting_review),
                terminal_state=args.terminal_state,
                emit_t2_signal=bool(args.emit_t2_signal),
                t2_run_id=args.t2_run_id,
                chain_id=args.chain_id,
                relay_seq=args.relay_seq,
                lane_label=args.lane_label,
                source_conv_id=args.source_conv_id,
                source_slot=args.source_slot,
                supersede_prev=bool(args.supersede_prev),
                held=bool(args.held),
                parent_handoff_id=args.parent_handoff_id,
                claim_token_hash=args.claim_token_hash,
            )
            _emit({"ok": True, **res}, as_json=True)
            return EXIT_OK

        if args.command == "resume":
            res = resume_handoff(
                store,
                worktree,
                handoff_id=args.handoff_id,
                chain_id=args.chain_id,
                ref=args.ref,
                inspect_only=bool(args.inspect),
                claimer_id=args.claimer_id,
                owner_id=args.owner_id,
                claim_token=args.claim_token,
                allow_manual_override=bool(args.allow_manual_override),
                allow_git_worktree_drift=bool(args.allow_worktree_drift),
                stale_ready_ttl_sec=args.stale_ttl_sec,
            )
            _emit(res, as_json=True)
            return EXIT_OK

        if args.command in ("status", "list"):
            ws_key = store.ensure_worktree(worktree)
            grouped = store.get_workspace_status_grouped(ws_key, stale_ready_ttl_sec=args.stale_ttl_sec)
            _emit({"ok": True, "view": "lane_status", **grouped}, as_json=as_json)
            return EXIT_OK

        raise ValidationError("UNKNOWN_COMMAND", f"Unknown command: {args.command!r}")

    except BatonError as exc:
        err_payload = {"ok": False, "error": exc.to_dict()}
        if as_json:
            sys.stdout.write(json.dumps(err_payload, ensure_ascii=True, indent=2) + "\n")
        else:
            sys.stderr.write(f"[ERROR:{exc.code}] {exc.message}\n")
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - defensive boundary
        err_payload = {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}}
        if as_json:
            sys.stdout.write(json.dumps(err_payload, ensure_ascii=True, indent=2) + "\n")
        else:
            sys.stderr.write(f"[ERROR:INTERNAL_ERROR] {exc}\n")
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
