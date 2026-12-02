# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Offline 60-second tamper-detection demo running strictly inside a temp directory."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .constants import MAX_SNAPSHOT_BYTES
from .errors import AlreadyClaimedError, DriftError
from .plan import init_plan
from .snapshot import pack_handoff, resume_handoff
from .storage import BatonStore


def _git_init_fixture(repo_dir: Path) -> None:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "Baton Demo"
    env["GIT_AUTHOR_EMAIL"] = "demo@baton-relay.local"
    env["GIT_COMMITTER_NAME"] = "Baton Demo"
    env["GIT_COMMITTER_EMAIL"] = "demo@baton-relay.local"
    env["GIT_TERMINAL_PROMPT"] = "0"

    def _run(*args: str) -> None:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")

    _run("init", "-b", "main")
    _run("config", "user.name", "Baton Demo")
    _run("config", "user.email", "demo@baton-relay.local")
    _run("config", "core.autocrlf", "input")

    src_dir = repo_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    cache_file = src_dir / "cache_keys.py"
    cache_file.write_text(
        "\n".join(
            [
                "# Synthetic SWE fixture for Baton Relay offline tamper demo.",
                "SCHEMA_PREFIX = 'v2'",
                "",
                "def build_cache_key(namespace: str, item_id: str) -> str:",
                "    return f'{SCHEMA_PREFIX}:{namespace}:{item_id}'",
                "",
                "def parse_cache_key(key: str) -> tuple[str, str, str]:",
                "    prefix, namespace, item_id = key.split(':', 2)",
                "    return prefix, namespace, item_id",
                "",
            ]
        ),
        encoding="utf-8",
    )
    _run("add", "src/cache_keys.py")
    _run("commit", "-m", "chore: seed cache key migration fixture")


def run_offline_demo() -> dict[str, Any]:
    """Execute the end-to-end fixed-HEAD tamper detection and atomic claim demo.

    Runs entirely inside tempfile.TemporaryDirectory() with zero API keys,
    zero LLM calls, and zero touches to the caller's repository.
    """
    t0 = time.perf_counter_ns()
    with tempfile.TemporaryDirectory(prefix="baton_relay_demo_") as tmp_root:
        root = Path(tmp_root)
        repo_dir = root / "workspace"
        state_dir = root / "state"
        repo_dir.mkdir(parents=True, exist_ok=True)
        state_dir.mkdir(parents=True, exist_ok=True)

        _git_init_fixture(repo_dir)
        store = BatonStore(state_dir=state_dir)
        ws_key = store.ensure_worktree(repo_dir)

        # Step 1: Initialize plan and pack immutable snapshot
        init_plan(
            store,
            ws_key,
            goal="Migrate cache key prefix from v1 to v2 with zero key collisions",
            batons=[
                {
                    "id": "B1",
                    "title": "Implement versioned key encoder",
                    "exit_gate": "Unit tests pass for v2 key encoding and legacy fallback",
                    "target_tokens": 70000,
                },
                {
                    "id": "B2",
                    "title": "Verify rollout and clean up deprecated reader",
                    "exit_gate": "Legacy reader removed and contract tests green",
                    "target_tokens": 70000,
                },
            ],
            overwrite=True,
        )

        packed = pack_handoff(
            store,
            repo_dir,
            {
                "goal": "Migrate cache key prefix from v1 to v2 without breaking reads",
                "checkpoint": "Seeded v2 key builder in src/cache_keys.py and verified baseline commit",
                "decisions": [
                    "Keep SCHEMA_PREFIX='v2' immutable across rollout batons",
                    "Verify full SHA-256 artifact digests before resuming any work",
                ],
                "artifacts": ["src/cache_keys.py"],
                "open_issues": ["Add fallback decoder test for legacy unprefixed keys"],
                "next_actions": [
                    "Add unit tests covering v2 key encoding and parse_cache_key round-trips"
                ],
                "focus": "src/cache_keys.py#L1-L10",
            },
            auto_relay=False,
        )

        handoff_id = packed["handoff_id"]
        snap_bytes = int(packed["snapshot_bytes"])
        assert snap_bytes <= MAX_SNAPSHOT_BYTES, f"Snapshot exceeded 4096 B: {snap_bytes}"
        original_sha = packed["artifacts"][0]["sha256"]

        # Step 2: Tamper with tracked artifact WITHOUT moving HEAD
        target_file = repo_dir / "src" / "cache_keys.py"
        original_bytes = target_file.read_bytes()
        tampered_bytes = original_bytes.replace(b"SCHEMA_PREFIX = 'v2'", b"SCHEMA_PREFIX = 'v9'")
        assert tampered_bytes != original_bytes
        target_file.write_bytes(tampered_bytes)

        drift_code = ""
        drift_details: dict[str, Any] = {}
        try:
            resume_handoff(store, repo_dir, handoff_id=handoff_id, claimer_id="demo_session_1")
        except DriftError as exc:
            drift_code = exc.code
            drift_details = exc.details
        else:
            raise AssertionError("Expected ARTIFACT_DRIFT on tampered artifact, but resume succeeded.")

        if drift_code != "ARTIFACT_DRIFT":
            raise AssertionError(f"Expected ARTIFACT_DRIFT, got {drift_code!r}")

        # Verify handoff remained unclaimed ('ready') after tamper rejection
        post_tamper_rec = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=handoff_id)
        if post_tamper_rec["status"] != "ready":
            raise AssertionError(f"Handoff should stay 'ready' after drift, got {post_tamper_rec['status']!r}")

        # Step 3: Restore exact bytes and resume successfully with fresh random fence + atomic claim
        target_file.write_bytes(original_bytes)
        resumed = resume_handoff(store, repo_dir, handoff_id=handoff_id, claimer_id="demo_session_2")
        assert resumed["ok"] is True
        assert resumed["status"] == "in_progress"
        assert resumed["fenced_focus"] is not None
        assert resumed["focus_nonce"] in resumed["fenced_focus"]

        # Step 4: Verify duplicate claim is rejected atomically (no second dispatch)
        duplicate_blocked = False
        try:
            resume_handoff(store, repo_dir, handoff_id=handoff_id, claimer_id="demo_session_3")
        except AlreadyClaimedError:
            duplicate_blocked = True
        assert duplicate_blocked, "Duplicate claim was not rejected."

    elapsed_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
    return {
        "ok": True,
        "demo": "fixed_head_artifact_drift_guard",
        "elapsed_ms": round(elapsed_ms, 2),
        "handoff_id": handoff_id,
        "snapshot_bytes": snap_bytes,
        "snapshot_limit_bytes": MAX_SNAPSHOT_BYTES,
        "artifact_rel_path": "src/cache_keys.py",
        "artifact_sha256": original_sha,
        "tamper_check": {
            "detected_code": drift_code,
            "remained_unclaimed": True,
            "actual_tampered_sha256": drift_details.get("actual_sha256", ""),
        },
        "recovery_check": {
            "claimed_status": resumed["status"],
            "focus_fenced": True,
            "emitted_fenced_bytes": resumed["emitted_fenced_bytes"],
            "duplicate_claim_blocked": duplicate_blocked,
        },
    }
