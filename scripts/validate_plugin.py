#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared Antigravity plugin validator with scoped source-root AGENTS.md warning filter."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
MODE_SOURCE = "source"
MODE_DIST = "dist"
VALID_MODES = (MODE_SOURCE, MODE_DIST)


def is_root_agents_warning(finding: Any) -> bool:
    """Return True only for a warning emitted for the repository-root AGENTS.md."""
    return (
        isinstance(finding, dict)
        and finding.get("severity") == "warning"
        and finding.get("file") == "AGENTS.md"
    )


def detect_validate_mode(target: Path) -> str:
    """Infer 'dist' for packaged Antigravity bundles/zips and 'source' for repo roots."""
    resolved = target.expanduser().resolve()
    if resolved.is_file() and resolved.suffix.lower() == ".zip":
        return MODE_DIST
    has_dist_pyz = (resolved / "skills" / "baton-relay" / "scripts" / "baton.pyz").is_file()
    has_src_layout = (resolved / "src" / "baton_core").is_dir() or (resolved / "scripts" / "build_dist.py").is_file()
    if has_dist_pyz and not has_src_layout:
        return MODE_DIST
    return MODE_SOURCE


def build_validate_command(target: Path, *, mode: str = MODE_SOURCE, agy_bin: str | None = None) -> list[str]:
    """Build the underlying agy plugin validate command for source or dist mode."""
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported validation mode {mode!r}; expected one of {VALID_MODES}")
    exe = agy_bin or "agy"
    if mode == MODE_DIST:
        return [exe, "plugin", "validate", "--strict", "--json", str(target)]
    return [exe, "plugin", "validate", "--json", str(target)]


def _parse_report(stdout_text: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None, str | None]:
    raw = (stdout_text or "").strip()
    if not raw:
        return None, None, "Empty JSON output from agy plugin validate."
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, None, f"Invalid JSON output from agy plugin validate: {exc}"
    if not isinstance(payload, dict):
        return None, None, "Validation report root must be a JSON object."
    findings = payload.get("findings")
    if not isinstance(findings, list):
        return None, None, "Validation report missing 'findings' list."
    for idx, item in enumerate(findings):
        if not isinstance(item, dict) or not isinstance(item.get("severity"), str) or not isinstance(item.get("file"), str):
            return None, None, f"Validation finding at index {idx} must include string 'severity' and 'file'."
    return payload, list(findings), None


def _evaluate_validation(
    stdout_text: str,
    *,
    mode: str,
    allow_root_agents_warning: bool,
    returncode: int = 0,
    stderr_text: str = "",
    command: list[str] | None = None,
) -> dict[str, Any]:
    stderr_clean = (stderr_text or "").strip()
    cmd_list = list(command or [])
    payload, raw_findings, parse_err = _parse_report(stdout_text)
    if parse_err is not None or payload is None or raw_findings is None:
        err_code = "PLUGIN_VALIDATE_CLI_FAILED" if returncode != 0 else "PLUGIN_VALIDATE_INVALID_JSON"
        message = stderr_clean or parse_err or "Invalid agy plugin validate output."
        if stderr_clean and parse_err:
            message = f"{stderr_clean} ({parse_err})"
        return {
            "ok": False,
            "mode": mode,
            "returncode": returncode,
            "error_code": err_code,
            "message": message,
            "findings": [],
            "filtered_findings": [],
            "blocking_findings": [],
            "raw_report": None,
            "stderr": stderr_clean,
            "command": cmd_list,
        }

    filtered = [f for f in raw_findings if allow_root_agents_warning and is_root_agents_warning(f)]
    blocking = [
        f
        for f in raw_findings
        if not (allow_root_agents_warning and is_root_agents_warning(f)) and f.get("severity") != "note"
    ]
    ok = (returncode == 0) and (len(blocking) == 0)
    error_code: str | None = None
    message = ""
    if returncode != 0:
        error_code = "PLUGIN_VALIDATE_CLI_FAILED"
        message = stderr_clean or f"agy plugin validate exited with code {returncode}."
    elif blocking:
        error_code = "PLUGIN_VALIDATE_FAILED"
        parts = [f"{f.get('severity')}:{f.get('file')}: {f.get('message', '')}".strip() for f in blocking]
        message = f"{len(blocking)} blocking validation finding(s): " + "; ".join(parts)

    return {
        "ok": ok,
        "mode": mode,
        "returncode": returncode,
        "error_code": error_code,
        "message": message,
        "findings": raw_findings,
        "filtered_findings": filtered,
        "blocking_findings": blocking,
        "raw_report": payload,
        "dir": payload.get("dir"),
        "manifest": payload.get("manifest"),
        "name": payload.get("name"),
        "components": payload.get("components"),
        "stderr": stderr_clean,
        "command": cmd_list,
    }


def filter_source_root_validation(
    stdout_text: str,
    *,
    returncode: int = 0,
    stderr_text: str = "",
    command: list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate source-root `agy plugin validate --json` output, exempting ONLY root AGENTS.md warning."""
    return _evaluate_validation(
        stdout_text,
        mode=MODE_SOURCE,
        allow_root_agents_warning=True,
        returncode=returncode,
        stderr_text=stderr_text,
        command=command,
    )


def evaluate_strict_validation(
    stdout_text: str,
    *,
    returncode: int = 0,
    stderr_text: str = "",
    command: list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate strict `agy plugin validate --strict --json` output with zero exemptions."""
    return _evaluate_validation(
        stdout_text,
        mode=MODE_DIST,
        allow_root_agents_warning=False,
        returncode=returncode,
        stderr_text=stderr_text,
        command=command,
    )


def validate_plugin(
    target: Path,
    *,
    mode: str = "auto",
    agy_bin: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Run agy plugin validate in source (filtered) or dist (strict) mode."""
    target_path = target.expanduser().resolve()
    resolved_mode = detect_validate_mode(target_path) if mode == "auto" else mode
    if resolved_mode not in VALID_MODES:
        raise ValueError(f"Unsupported validation mode {mode!r}; expected 'auto', 'source', or 'dist'")

    exe = agy_bin or (shutil.which("agy") if runner is None else "agy")
    cmd = build_validate_command(target_path, mode=resolved_mode, agy_bin=exe)
    if not exe:
        return {
            "ok": False,
            "mode": resolved_mode,
            "returncode": None,
            "error_code": "AGY_CLI_NOT_FOUND",
            "message": "agy CLI not found on PATH.",
            "findings": [],
            "filtered_findings": [],
            "blocking_findings": [],
            "raw_report": None,
            "stderr": "",
            "command": cmd,
        }

    run_fn = runner or subprocess.run
    proc = run_fn(cmd, capture_output=True, text=True, check=False)
    if resolved_mode == MODE_SOURCE:
        return filter_source_root_validation(
            proc.stdout,
            returncode=proc.returncode,
            stderr_text=proc.stderr,
            command=cmd,
        )
    return evaluate_strict_validation(
        proc.stdout,
        returncode=proc.returncode,
        stderr_text=proc.stderr,
        command=cmd,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Antigravity plugin source root or dist bundle")
    parser.add_argument("target", nargs="?", type=Path, default=REPO_ROOT, help="Plugin root directory or zip (default: repo root)")
    parser.add_argument("--mode", choices=("auto", MODE_SOURCE, MODE_DIST), default="auto", help="Validation mode (default: auto)")
    parser.add_argument("--agy-bin", default=None, help="Explicit path to agy CLI executable")
    parser.add_argument("--json", action="store_true", help="Print structured JSON validation result")
    args = parser.parse_args(argv)

    result = validate_plugin(args.target, mode=args.mode, agy_bin=args.agy_bin)
    if args.json:
        sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    else:
        status = "OK" if result["ok"] else "FAIL"
        print(
            f"[{status}] mode={result['mode']} filtered={len(result['filtered_findings'])} "
            f"blocking={len(result['blocking_findings'])}"
        )
        for item in result["filtered_findings"]:
            print(f"[EXEMPT] {item.get('severity')}:{item.get('file')}: {item.get('message', '')}")
        for item in result["blocking_findings"]:
            sys.stderr.write(f"[BLOCK] {item.get('severity')}:{item.get('file')}: {item.get('message', '')}\n")
        if not result["ok"] and result.get("message") and not result["blocking_findings"]:
            sys.stderr.write(f"[ERROR:{result.get('error_code')}] {result['message']}\n")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
