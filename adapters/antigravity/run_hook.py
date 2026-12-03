# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Thin cross-platform hook CLI entrypoint for the Antigravity adapter."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8")
            except OSError:
                pass


def resolve_plugin_paths(script_file: Path | None = None) -> Path:
    """Ensure baton_core and adapters.antigravity are importable in both source and bundle layouts."""
    here = (script_file or Path(__file__)).resolve()
    plugin_root = here.parents[2]
    candidates = (
        plugin_root / "skills" / "baton-relay" / "scripts" / "baton.pyz",
        plugin_root / "src",
        plugin_root / "skills" / "baton-relay" / "scripts",
        plugin_root,
    )
    for entry in reversed(candidates):
        if entry.exists():
            entry_str = str(entry)
            if entry_str not in sys.path:
                sys.path.insert(0, entry_str)
    return plugin_root


def _safe_default_response(event_name: str) -> dict[str, Any]:
    if event_name in ("PreToolUse", "Stop"):
        return {"decision": "allow"}
    if event_name in ("PreInvocation", "PostInvocation"):
        return {"injectSteps": [], "terminationBehavior": ""}
    return {}


def _run_reconcile(handoff_id: str, *, state_dir: str | None = None, timeout_seconds: float = 2.0) -> int:
    from adapters.antigravity.rpc_client import AntigravityDispatcher
    from baton_core.errors import BatonError
    from baton_core.storage import BatonStore

    store = BatonStore(state_dir=Path(state_dir)) if state_dir else BatonStore()
    dispatcher = AntigravityDispatcher(store, timeout_seconds=timeout_seconds)
    try:
        res = dispatcher.reconcile_unknown(handoff_id, timeout_seconds=timeout_seconds)
    except BatonError as exc:
        err_payload = {
            "ok": False,
            "status": str(exc.details.get("status") or "error"),
            "resolution": str(exc.details.get("resolution") or "pending"),
            "error_code": exc.code,
            "message": exc.message,
            "handoff_id": handoff_id,
            **exc.details,
        }
        sys.stdout.write(json.dumps(err_payload, ensure_ascii=True) + "\n")
        return int(exc.exit_code)
    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0 if res.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Baton Relay Antigravity hook runner")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--event",
        choices=["SessionStart", "PreToolUse", "PreInvocation", "PostInvocation", "Stop"],
        help="Official Antigravity hook event name",
    )
    mode.add_argument(
        "--reconcile",
        metavar="HANDOFF_ID",
        help="Reconcile an unknown Antigravity dispatch intent by handoff ID",
    )
    parser.add_argument("--state-dir", default=None, help="Optional Baton Relay state directory override")
    parser.add_argument("--timeout", type=float, default=2.0, help="RPC timeout in seconds for --reconcile")
    args = parser.parse_args(argv)

    resolve_plugin_paths()
    if args.reconcile:
        return _run_reconcile(args.reconcile, state_dir=args.state_dir, timeout_seconds=args.timeout)
    from adapters.antigravity.hooks import handle_hook_event

    raw_stdin = sys.stdin.read().lstrip("\ufeff")
    payload: dict[str, Any] = {}
    if raw_stdin and raw_stdin.strip():
        try:
            decoded = json.loads(raw_stdin)
            if isinstance(decoded, dict):
                payload = decoded
            else:
                sys.stderr.write("[baton-relay] Ignoring non-object hook stdin payload.\n")
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"[baton-relay] Invalid JSON on hook stdin: {exc}\n")
            sys.stdout.write(json.dumps(_safe_default_response(args.event), ensure_ascii=True) + "\n")
            return 0

    try:
        response = handle_hook_event(args.event, payload)
    except Exception as exc:  # pragma: no cover - defensive hook fail-safe
        sys.stderr.write(f"[baton-relay] Hook {args.event} failed safely: {exc}\n")
        response = _safe_default_response(args.event)

    sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
