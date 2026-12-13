# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for baton_core v0.1.2 concurrency hardening, orthogonal tables, and lanes."""

from __future__ import annotations

import concurrent.futures
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from baton_core.cli import main as cli_main  # noqa: E402
from baton_core.constants import (  # noqa: E402
    DEFAULT_STALE_READY_TTL_SEC,
    EXIT_AMBIGUOUS,
    EXIT_OK,
    EXIT_SUPERSEDE_ALREADY_CLAIMED,
    EXIT_SUPERSEDED_REVOKED,
    VERSION,
)
from baton_core.errors import (  # noqa: E402
    AlreadyClaimedError,
    AmbiguousHandoffError,
    SupersedeAlreadyClaimedError,
    SupersededRevokedError,
    ValidationError,
)
from baton_core.lanes import (  # noqa: E402
    build_ordered_snapshot_name,
    extract_lane_label,
    format_short_ref,
    hash_claim_token,
)
from baton_core.plan import init_plan, insert_baton, load_plan, mark_baton_done  # noqa: E402
from baton_core.snapshot import pack_handoff, resume_handoff  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402


def _init_git_repo(repo_dir: Path) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "V012 Test",
        "GIT_AUTHOR_EMAIL": "v012@baton-relay.local",
        "GIT_COMMITTER_NAME": "V012 Test",
        "GIT_COMMITTER_EMAIL": "v012@baton-relay.local",
        "GIT_TERMINAL_PROMPT": "0",
    }
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "core.autocrlf", "false"], env=env, check=True, capture_output=True)
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "app.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "seed"], env=env, check=True, capture_output=True)


def _payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "goal": "Refactor GBox scheduler cleanly",
        "checkpoint": "Verified initial baseline state",
        "artifacts": ["app.py"],
        "next_actions": ["Run targeted concurrency suite and verify invariants"],
    }
    base.update(overrides)
    return base


class V012ConcurrencyAndLanesTests(unittest.TestCase):
    def test_version_and_lane_helpers(self) -> None:
        self.assertEqual(VERSION, "0.1.2")
        self.assertEqual(DEFAULT_STALE_READY_TTL_SEC, 1800)
        self.assertEqual(extract_lane_label(task="Continue fix GBox routing stage"), "GBox")
        self.assertLessEqual(len(extract_lane_label(goal="SuperLongIdentifierNameForTesting")), 12)
        self.assertEqual(format_short_ref(2, 3), "L2#3")
        self.assertEqual(format_short_ref(2, 3, generation=2, include_gen=True), "L2#3(g2)")
        self.assertEqual(format_short_ref(2, 3, generation=1, include_gen=True), "L2#3")
        self.assertEqual(
            build_ordered_snapshot_name(2, 3, "ho_20261213_080000_0123456789abcdef"),
            "handoff_L02_s03_89abcdef.md",
        )

    def test_legacy_v1_sqlite_migration_lossless(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir()
            db_path = state_dir / "baton_state.sqlite3"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO meta(key, value) VALUES('schema_version', '1');
                CREATE TABLE handoffs (
                    handoff_id TEXT PRIMARY KEY,
                    workspace_key TEXT NOT NULL,
                    chain_id TEXT NOT NULL,
                    relay_seq INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    snapshot_rel_path TEXT NOT NULL,
                    manifest_rel_path TEXT NOT NULL,
                    snapshot_sha256 TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    snapshot_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    claimed_by TEXT NOT NULL DEFAULT '',
                    claimed_at TEXT NOT NULL DEFAULT '',
                    superseded_by TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO handoffs VALUES(
                    'ho_old_1', 'ws_1', 'chain_a', 1, 'in_progress',
                    's1.md', 'm1.json', 'a', 'b', 10, '2026-12-01T00:00:00Z', 'conv_alpha', '2026-12-01T00:01:00Z', ''
                );
                INSERT INTO handoffs VALUES(
                    'ho_old_2', 'ws_1', 'chain_b', 1, 'ready',
                    's2.md', 'm2.json', 'c', 'd', 10, '2026-12-02T00:00:00Z', '', '', ''
                );
                CREATE TABLE baton_plans (
                    workspace_key TEXT PRIMARY KEY,
                    plan_json TEXT NOT NULL,
                    lifecycle_state TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                INSERT INTO baton_plans VALUES(
                    'ws_1', '{"goal":"Legacy","batons":[],"lifecycle_state":"active"}',
                    'active', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'
                );
                """
            )
            conn.commit()
            conn.close()

            store = BatonStore(state_dir=state_dir)
            lanes = store.list_lanes("ws_1")
            self.assertEqual([(l["chain_id"], l["lane_no"]) for l in lanes], [("chain_a", 1), ("chain_b", 2)])
            r1 = store.resolve_handoff_record(workspace_key="ws_1", handoff_id="ho_old_1")
            self.assertEqual(r1["lane_no"], 1)
            self.assertEqual(r1["owner_id"], "conv_alpha")
            self.assertEqual(r1["generation"], 1)
            legacy_plan = store.load_plan("ws_1", chain_id="")
            self.assertIsNotNone(legacy_plan)
            store.save_plan("ws_1", {"goal": "Chain A", "batons": [], "lifecycle_state": "active"}, chain_id="chain_a")
            self.assertEqual(store.load_plan("ws_1", chain_id="")["goal"], "Legacy")
            self.assertEqual(store.load_plan("ws_1", chain_id="chain_a")["goal"], "Chain A")

    def test_rc31_exact_continuation_rc33_isolation_and_lanes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)

            p1 = pack_handoff(store, wt, _payload(), lane_label="GBox", source_conv_id="conv_a1")
            self.assertEqual((p1["lane_no"], p1["relay_seq"], p1["lane_label"]), (1, 1, "GBox"))
            resume_handoff(store, wt, handoff_id=p1["handoff_id"], owner_id="conv_a2")

            # Unrelated session without matching source_conv_id MUST start a new lane L2, NOT hijack L1
            p_other = pack_handoff(store, wt, _payload(goal="Build OAuth token cache"), source_conv_id="conv_b1")
            self.assertEqual((p_other["lane_no"], p_other["relay_seq"]), (2, 1))
            self.assertNotEqual(p_other["chain_id"], p1["chain_id"])
            rec_a1 = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=p1["handoff_id"])
            self.assertEqual(rec_a1["status"], "in_progress")

            # Exact owner_id continuation inherits L1, seq=2, lane_label='GBox', and supersedes ONLY L1#1
            p2 = pack_handoff(store, wt, _payload(), source_conv_id="conv_a2")
            self.assertEqual((p2["lane_no"], p2["relay_seq"], p2["lane_label"]), (1, 2, "GBox"))
            self.assertEqual(p2["chain_id"], p1["chain_id"])
            self.assertEqual(
                store.resolve_handoff_record(workspace_key=ws_key, handoff_id=p1["handoff_id"])["status"],
                "superseded",
            )
            self.assertEqual(
                store.resolve_handoff_record(workspace_key=ws_key, handoff_id=p_other["handoff_id"])["status"],
                "ready",
            )

    def test_7s_supersede_exit20_21s_claimed_exit21_and_25s_late_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)

            # 1) Initial pack from conv_src slot_1
            h1 = pack_handoff(store, wt, _payload(), source_conv_id="conv_src", source_slot="slot_1", lane_label="Kernel")
            with self.assertRaises(ValidationError) as dup:
                pack_handoff(store, wt, _payload(), source_conv_id="conv_src", source_slot="slot_1")
            self.assertEqual(dup.exception.code, "DUPLICATE_SOURCE_SLOT")

            # 2) 7.0s case: unclaimed -> --supersede-prev revokes h1, creates g2 on same L1#1
            h2 = pack_handoff(
                store, wt, _payload(checkpoint="Updated at 7s before claim"),
                source_conv_id="conv_src", source_slot="slot_1", supersede_prev=True,
            )
            self.assertEqual((h2["chain_id"], h2["relay_seq"], h2["generation"]), (h1["chain_id"], 1, 2))
            self.assertEqual(h2["short_ref"], "L1#1(g2)")
            self.assertEqual(h2["revoked_handoff_id"], h1["handoff_id"])

            # Claiming revoked h1 MUST exit 20
            with self.assertRaises(SupersededRevokedError) as rev_err:
                resume_handoff(store, wt, handoff_id=h1["handoff_id"], owner_id="conv_late")
            self.assertEqual(rev_err.exception.exit_code, EXIT_SUPERSEDED_REVOKED)
            rc_rev = cli_main(
                ["--state-dir", str(root / "state"), "--worktree", str(wt), "--json", "resume", "--id", h1["handoff_id"]]
            )
            self.assertEqual(rc_rev, EXIT_SUPERSEDED_REVOKED)

            # 3) 21.0s case: claim h2 -> --supersede-prev MUST refuse with exit 21
            att = store.create_dispatch_attempt(
                handoff_id=h2["handoff_id"], workspace_key=ws_key, channel="rpc", send_state="sending", generation=2
            )
            c1 = resume_handoff(store, wt, handoff_id=h2["handoff_id"], owner_id="conv_worker")
            self.assertFalse(c1["idempotent_replay"])
            # Same owner_id idempotent replay
            c1_again = resume_handoff(store, wt, handoff_id=h2["handoff_id"], owner_id="conv_worker")
            self.assertTrue(c1_again["idempotent_replay"])
            with self.assertRaises(AlreadyClaimedError):
                resume_handoff(store, wt, handoff_id=h2["handoff_id"], owner_id="conv_intruder")

            with self.assertRaises(SupersedeAlreadyClaimedError) as claimed_err:
                pack_handoff(
                    store, wt, _payload(checkpoint="Late 21s retry"),
                    source_conv_id="conv_src", source_slot="slot_1", supersede_prev=True,
                )
            self.assertEqual(claimed_err.exception.exit_code, EXIT_SUPERSEDE_ALREADY_CLAIMED)
            self.assertEqual(claimed_err.exception.details["claimed_handoff_id"], h2["handoff_id"])
            self.assertEqual(claimed_err.exception.details["owner_id"], "conv_worker")
            self.assertEqual(claimed_err.exception.details["chain_id"], h2["chain_id"])
            self.assertEqual(claimed_err.exception.details["seq"], 1)

            rc_21 = cli_main([
                "--state-dir", str(root / "state"), "--worktree", str(wt), "--json", "pack",
                "--input-json", json.dumps(_payload(checkpoint="CLI 21s retry")),
                "--source-conv-id", "conv_src", "--source-slot", "slot_1", "--supersede-prev",
            ])
            self.assertEqual(rc_21, EXIT_SUPERSEDE_ALREADY_CLAIMED)

            # 4) 25s late dispatch ack/unknown NEVER mutates handoffs.owner_id or status
            store.update_dispatch_attempt(att["attempt_id"], send_state="unknown", error="rpc_timeout_25s")
            store.update_dispatch_attempt(att["attempt_id"], send_state="ack", target_kind="conv", target_id="conv_ghost")
            rec_after = store.resolve_handoff_record(workspace_key=ws_key, handoff_id=h2["handoff_id"])
            self.assertEqual(rec_after["owner_id"], "conv_worker")
            self.assertEqual(rec_after["status"], "in_progress")
            self.assertEqual(store.get_dispatch_attempt(att["attempt_id"])["send_state"], "ack")

    def test_30m_stale_folding_held_ref_addressing_and_claim_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)

            tok_secret = "one-time-secret-xyz"
            tok_hash = hash_claim_token(tok_secret)
            old_ts = "2026-12-13T00:00:00Z"
            fresh_ts = "2026-12-13T00:40:00Z"
            now_epoch = 1797122700.0  # 2026-12-13T00:45:00Z (old=45m > 30m, fresh=5m <= 30m)

            p_old = store.save_handoff(
                handoff_id="ho_stale_1", workspace_key=ws_key, chain_id="chain_stale", relay_seq=1,
                snapshot_markdown="# S\n", manifest={"artifacts": []}, lane_label="OldLane",
                created_at=old_ts, held=False,
            )
            p_fresh = store.save_handoff(
                handoff_id="ho_fresh_1", workspace_key=ws_key, chain_id="chain_fresh", relay_seq=1,
                snapshot_markdown="# F\n", manifest={"artifacts": []}, lane_label="FreshLane",
                created_at=fresh_ts, claim_token_hash=tok_hash,
            )
            # Stale L1 is folded out of bare selection -> fresh L2 wins directly
            chosen = store.resolve_handoff_record(workspace_key=ws_key, stale_ready_ttl_sec=1800, now_ts=now_epoch)
            self.assertEqual(chosen["handoff_id"], p_fresh["handoff_id"])

            # Explicit --ref L1#1 or --id STILL resolves stale L1
            self.assertEqual(
                store.resolve_handoff_record(workspace_key=ws_key, ref="L1#1", now_ts=now_epoch)["handoff_id"],
                p_old["handoff_id"],
            )
            self.assertEqual(
                store.resolve_handoff_record(workspace_key=ws_key, ref="FreshLane", now_ts=now_epoch)["handoff_id"],
                p_fresh["handoff_id"],
            )

            # Adding a held stale lane makes bare selection ambiguous (exit 3) grouped by L2, L3
            store.save_handoff(
                handoff_id="ho_held_1", workspace_key=ws_key, chain_id="chain_held", relay_seq=1,
                snapshot_markdown="# H\n", manifest={"artifacts": []}, lane_label="HeldLane",
                created_at=old_ts, held=True,
            )
            with self.assertRaises(AmbiguousHandoffError) as amb:
                store.resolve_handoff_record(workspace_key=ws_key, stale_ready_ttl_sec=1800, now_ts=now_epoch)
            self.assertEqual(amb.exception.exit_code, EXIT_AMBIGUOUS)
            self.assertEqual(amb.exception.details["folded_stale_count"], 1)
            self.assertEqual([g["lane_no"] for g in amb.exception.details["lanes"]], [2, 3])

            # One-time claim token check
            with self.assertRaises(ValidationError) as need_tok:
                store.claim_handoff_atomic(handoff_id=p_fresh["handoff_id"], workspace_key=ws_key, owner_id="u1")
            self.assertEqual(need_tok.exception.code, "CLAIM_TOKEN_REQUIRED")
            with self.assertRaises(ValidationError) as bad_tok:
                store.claim_handoff_atomic(
                    handoff_id=p_fresh["handoff_id"], workspace_key=ws_key, owner_id="u1", claim_token="wrong"
                )
            self.assertEqual(bad_tok.exception.code, "INVALID_CLAIM_TOKEN")
            ok_claim = store.claim_handoff_atomic(
                handoff_id=p_fresh["handoff_id"], workspace_key=ws_key, owner_id="u1", claim_token=tok_secret
            )
            self.assertEqual(ok_claim["owner_id"], "u1")

    def test_concurrent_lane_allocation_claim_race_and_chain_plans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)

            # Concurrent lane allocation across 8 threads must yield unique contiguous 1..8
            def _alloc(idx: int) -> int:
                return store.ensure_lane(ws_key, f"chain_par_{idx}", lane_label=f"Lane{idx}")["lane_no"]

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                nums = sorted(ex.map(_alloc, range(8)))
            self.assertEqual(nums, list(range(1, 9)))

            # Concurrent claim race across 8 threads -> strictly 1 winner
            packed = pack_handoff(store, wt, _payload(), chain_id="chain_par_0")
            hid = packed["handoff_id"]

            def _try_claim(idx: int) -> str:
                try:
                    store.claim_handoff_atomic(handoff_id=hid, workspace_key=ws_key, owner_id=f"worker_{idx}")
                    return "WIN"
                except AlreadyClaimedError:
                    return "LOST"

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(_try_claim, range(8)))
            self.assertEqual(results.count("WIN"), 1)
            self.assertEqual(results.count("LOST"), 7)

            # Composite PK baton_plans physical isolation
            init_plan(store, ws_key, goal="Plan A", batons=[{"id": "A1", "title": "T1", "exit_gate": "G1"}], chain_id="chain_a")
            init_plan(store, ws_key, goal="Plan B", batons=[{"id": "B1", "title": "T1", "exit_gate": "G1"}], chain_id="chain_b")
            insert_baton(store, ws_key, {"id": "A2", "title": "T2", "exit_gate": "G2"}, after_baton_id="A1", chain_id="chain_a")
            mark_baton_done(store, ws_key, "A1", chain_id="chain_a")
            self.assertEqual(load_plan(store, ws_key, chain_id="chain_a")["batons"][0]["status"], "done")
            self.assertEqual(load_plan(store, ws_key, chain_id="chain_a")["batons"][1]["id"], "A2")
            self.assertEqual(load_plan(store, ws_key, chain_id="chain_b")["batons"][0]["status"], "pending")

            # CLI status / list check
            rc_st = cli_main(["--state-dir", str(root / "state"), "--worktree", str(wt), "--json", "status"])
            self.assertEqual(rc_st, EXIT_OK)


if __name__ == "__main__":
    unittest.main()
