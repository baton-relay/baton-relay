# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for P1 cross-host core fixes (B1, B3, B4, B5)."""

from __future__ import annotations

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
from baton_core.constants import EXIT_DRIFT, EXIT_OK, EXIT_VALIDATION  # noqa: E402
from baton_core.context_gate import (  # noqa: E402
    evaluate_context_gate,
    extract_codex_usage_observation,
    extract_dsh_usage_observation,
    read_codex_rollout_observations,
    read_dsh_session_observations,
)
from baton_core.errors import (  # noqa: E402
    LEASE_LOST,
    STATE_DIR_INSIDE_WORKTREE,
    BatonError,
    DriftError,
    ValidationError,
)
from baton_core.git_baseline import (  # noqa: E402
    GitBaseline,
    capture_git_baseline,
    compare_git_baselines,
)
from baton_core.snapshot import pack_handoff, resume_handoff  # noqa: E402
from baton_core.storage import (  # noqa: E402
    BatonStore,
    default_state_dir,
    validate_external_state_dir,
)


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "P1 Test",
            "GIT_AUTHOR_EMAIL": "p1@baton-relay.local",
            "GIT_COMMITTER_NAME": "P1 Test",
            "GIT_COMMITTER_EMAIL": "p1@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )

    def _run(*args: str) -> None:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr}")

    _run("init", "-b", "main")
    _run("config", "user.name", "P1 Test")
    _run("config", "user.email", "p1@baton-relay.local")
    _run("config", "core.autocrlf", "false")
    (repo_dir / "code.txt").write_text("original\n", encoding="utf-8")
    (repo_dir / "unlisted.txt").write_text("original\n", encoding="utf-8")
    _run("add", "code.txt", "unlisted.txt")
    _run("commit", "-m", "seed repo")


class P1CoreFixesTests(unittest.TestCase):
    def test_b1_codex_inclusive_and_dsh_exclusive_semantics(self) -> None:
        # Codex rollout: input_tokens already includes cached_input_tokens; ignore total_token_usage
        rollout_ev = {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 26_548,
                        "cached_input_tokens": 15_488,
                        "output_tokens": 332,
                    },
                    "total_token_usage": {
                        "input_tokens": 480_000,
                        "cached_input_tokens": 410_000,
                        "output_tokens": 9_000,
                    },
                },
            },
        }
        c_obs = extract_codex_usage_observation(rollout_ev)
        self.assertIsNotNone(c_obs)
        assert c_obs is not None
        self.assertEqual(c_obs.cache_semantics, "inclusive")
        self.assertEqual(c_obs.effective_context_tokens(), 26_548)

        # Codex app-server thread/tokenUsage/updated uses tokenUsage.last, never total
        app_ev = {
            "method": "thread/tokenUsage/updated",
            "params": {
                "threadId": "th_1",
                "turnId": "tu_1",
                "tokenUsage": {
                    "last": {"inputTokens": 102_000, "cachedInputTokens": 90_000, "outputTokens": 400},
                    "total": {"inputTokens": 900_000, "cachedInputTokens": 800_000, "outputTokens": 5_000},
                },
            },
        }
        app_obs = extract_codex_usage_observation(app_ev)
        self.assertIsNotNone(app_obs)
        assert app_obs is not None
        self.assertEqual(app_obs.cache_semantics, "inclusive")
        self.assertEqual(app_obs.effective_context_tokens(), 102_000)
        self.assertEqual(evaluate_context_gate([app_obs]).action, "soft_handoff")

        # Codex cumulative-only event must never be treated as single-turn occupancy
        cum_only = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 500_000}}}}
        self.assertIsNone(extract_codex_usage_observation(cum_only))
        turn_obs = extract_codex_usage_observation(
            {"type": "turn.completed", "usage": {"input_tokens": 358_321, "cached_input_tokens": 320_000, "output_tokens": 1_450}}
        )
        self.assertIsNotNone(turn_obs)
        assert turn_obs is not None
        self.assertEqual(turn_obs.usage_scope, "cumulative")
        self.assertEqual(turn_obs.confidence, "billing_cumulative")
        self.assertIsNone(turn_obs.effective_context_tokens())
        self.assertEqual(evaluate_context_gate([turn_obs]).action, "unknown")

        # dsh camelCase variants (data.usage, usage, tokenUsage, message.usage, top-level): exclusive sum
        dsh_variants = [
            {"type": "assistant/message", "data": {"step": 1, "usage": {"inputTokens": 4_167, "cacheReadTokens": 9_344, "cacheWriteTokens": 0, "outputTokens": 306, "reasoningTokens": 12}}},
            {"usage": {"inputTokens": 4_167, "cacheReadTokens": 9_344, "cacheWriteTokens": 0, "outputTokens": 306}},
            {"tokenUsage": {"inputTokens": 4_167, "cacheReadTokens": 9_344, "cacheWriteTokens": 0}},
            {"message": {"usage": {"inputTokens": 4_167, "cacheReadTokens": 9_344, "cacheWriteTokens": 0}}},
            {"inputTokens": 4_167, "cacheReadTokens": 9_344, "cacheWriteTokens": 0},
        ]
        for ev in dsh_variants:
            d_obs = extract_dsh_usage_observation(ev)
            self.assertIsNotNone(d_obs)
            assert d_obs is not None
            self.assertEqual(d_obs.cache_semantics, "exclusive")
            self.assertEqual(d_obs.effective_context_tokens(), 13_511)

        # Ignore retry-summed status/step_end and assistant/chunk
        self.assertIsNone(extract_dsh_usage_observation({"type": "assistant/chunk", "data": {"usage": {"inputTokens": 1000, "cacheReadTokens": 0, "cacheWriteTokens": 0}}}))
        self.assertIsNone(extract_dsh_usage_observation({"type": "status", "data": {"phase": "step_end", "usage": {"inputTokens": 99_000, "cacheReadTokens": 0, "cacheWriteTokens": 0}}}))

        # Bounded tail readers + compaction reset
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            codex_log = root / "codex_rollout.jsonl"
            codex_log.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}}),
                        json.dumps(rollout_ev),
                        json.dumps({"type": "compacted"}),
                        json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 12_000, "cached_input_tokens": 8_000}}}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            c_list = read_codex_rollout_observations(str(codex_log))
            self.assertEqual([o.effective_context_tokens() for o in c_list], [26_548, 12_000])
            self.assertTrue(evaluate_context_gate(c_list).window_reset)

            dsh_log = root / "dsh_session.jsonl"
            dsh_log.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "request/context", "data": {"model": "deepseek-flash"}}),
                        json.dumps(dsh_variants[0]),
                        json.dumps({"type": "assistant/message", "data": {"step": 2, "usage": {"inputTokens": 20_000, "cacheReadTokens": 90_000, "cacheWriteTokens": 10_000, "outputTokens": 500, "reasoningTokens": 100}}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            d_list = read_dsh_session_observations(str(dsh_log))
            self.assertEqual([o.effective_context_tokens() for o in d_list], [13_511, 120_000])
            self.assertEqual(d_list[-1].model, "deepseek-flash")
            self.assertEqual(evaluate_context_gate(d_list).action, "hard_stop")

    def test_b3_cas_lease_renewal_and_stale_owner_fencing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir()
            # Seed a legacy SQLite DB missing owner_token/generation/owner_pid/updated_at
            legacy_db = state_dir / "baton_state.sqlite3"
            conn = sqlite3.connect(str(legacy_db))
            conn.execute(
                "CREATE TABLE leases (workspace_key TEXT PRIMARY KEY, expires_at REAL NOT NULL)"
            )
            conn.commit()
            conn.close()

            store = BatonStore(state_dir=state_dir)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            ws_key = store.ensure_worktree(wt)

            # Positional acquire_lease(worktree_id, owner_pid, ttl_seconds, owner_token=...)
            l1 = store.acquire_lease(ws_key, 1001, 30.0, now_epoch=100.0, owner_token="owner_one")
            self.assertEqual(l1.generation, 1)
            self.assertEqual(l1.owner_token, "owner_one")

            # Heartbeat renewals keep 30s lease alive past initial t=130 expiry
            l1 = store.renew_lease(l1, ttl_seconds=30.0, now_epoch=110.0)
            l1 = store.renew_lease(l1, ttl_seconds=30.0, now_epoch=120.0)
            self.assertAlmostEqual(l1.expires_at, 150.0)
            with self.assertRaises(BatonError) as held:
                store.acquire_lease(workspace_key=ws_key, driver="t2", now_epoch=135.0)
            self.assertEqual(held.exception.code, "LEASE_HELD")

            # After t=150 expiry, second worker steals lease with generation=2
            l2 = store.acquire_lease(ws_key, 2002, 30.0, now_epoch=150.0)
            self.assertEqual(l2.generation, 2)
            self.assertNotEqual(l2.owner_token, l1.owner_token)

            # Stale owner 1 renew_lease MUST fail closed with LEASE_LOST
            with self.assertRaises(BatonError) as lost:
                store.renew_lease(l1, ttl_seconds=30.0, now_epoch=151.0)
            self.assertEqual(lost.exception.code, LEASE_LOST)

            # Stale owner 1 release_lease MUST NOT delete owner 2's active lease
            store.release_lease(l1)
            with self.assertRaises(BatonError) as still_held:
                store.acquire_lease(workspace_key=ws_key, driver="t2", now_epoch=160.0)
            self.assertEqual(still_held.exception.code, "LEASE_HELD")

    def test_b4_already_dirty_unlisted_file_tamper_detected(self) -> None:
        old_base = GitBaseline.from_dict(
            {
                "is_git_repo": True,
                "head_oid": "a" * 40,
                "branch": "main",
                "dirty": False,
                "staged_count": 0,
                "unstaged_count": 0,
                "untracked_count": 0,
                "status_digest": "b" * 64,
            }
        )
        self.assertEqual(old_base.dirty_file_digests, {})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            # Modify both tracked artifact and already-dirty unlisted.txt BEFORE pack
            (wt / "code.txt").write_text("working\n", encoding="utf-8")
            (wt / "unlisted.txt").write_text("dirty v1\n", encoding="utf-8")
            (wt / "untracked_dir").mkdir()
            (wt / "untracked_dir" / "note.txt").write_text("dir v1\n", encoding="utf-8")

            packed = pack_handoff(
                store,
                wt,
                {
                    "goal": "Verify dirty unlisted tamper detection",
                    "checkpoint": "Captured dirty baseline with SHA-256 digests",
                    "artifacts": ["code.txt"],
                    "next_actions": ["Resume only when dirty files are untouched"],
                },
            )
            hid = packed["handoff_id"]
            b_pack = capture_git_baseline(wt)
            self.assertIn("unlisted.txt", b_pack.dirty_file_digests)
            self.assertIn("untracked_dir/note.txt", b_pack.dirty_file_digests)

            # Mutate already-dirty unlisted.txt AFTER pack while porcelain text stays identical
            (wt / "unlisted.txt").write_text("dirty v2 tampered!\n", encoding="utf-8")
            b_now = capture_git_baseline(wt)
            self.assertEqual(b_pack.status_digest, b_now.status_digest)
            drift_code, details = compare_git_baselines(b_pack, b_now)
            self.assertEqual(drift_code, "GIT_WORKTREE_DRIFT")
            self.assertIn("unlisted.txt", details["changed_files"])

            with self.assertRaises(DriftError) as err:
                resume_handoff(store, wt, handoff_id=hid)
            self.assertEqual(err.exception.code, "GIT_WORKTREE_DRIFT")
            self.assertEqual(err.exception.exit_code, EXIT_DRIFT)

            # Mutate file inside untracked directory -> also caught even with same porcelain
            (wt / "unlisted.txt").write_text("dirty v1\n", encoding="utf-8")
            (wt / "untracked_dir" / "note.txt").write_text("dir v2 tampered!\n", encoding="utf-8")
            with self.assertRaises(DriftError) as err_dir:
                resume_handoff(store, wt, handoff_id=hid)
            self.assertEqual(err_dir.exception.code, "GIT_WORKTREE_DRIFT")

            # Restore exact dirty contents -> resume succeeds cleanly
            (wt / "untracked_dir" / "note.txt").write_text("dir v1\n", encoding="utf-8")
            claimed = resume_handoff(store, wt, handoff_id=hid, claimer_id="sess_ok")
            self.assertEqual(claimed["status"], "in_progress")

    def test_b5_external_state_dir_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)

            with self.assertRaises(ValidationError) as err:
                validate_external_state_dir(wt / ".baton", wt)
            self.assertEqual(err.exception.code, STATE_DIR_INSIDE_WORKTREE)
            self.assertEqual(err.exception.exit_code, EXIT_VALIDATION)

            self.assertEqual(
                validate_external_state_dir(wt / ".baton", wt, allow_in_tree=True),
                (wt / ".baton").resolve(),
            )
            ext = validate_external_state_dir(root / "state", wt)
            self.assertEqual(ext, (root / "state").resolve())

            payload = json.dumps(
                {
                    "goal": "Reject in-tree state directory",
                    "checkpoint": "Testing CLI guard",
                    "artifacts": ["code.txt"],
                    "next_actions": ["Store state outside worktree"],
                }
            )
            rc_bad = cli_main(
                ["--state-dir", str(wt / ".baton"), "--worktree", str(wt), "--json", "pack", "--input-json", payload]
            )
            self.assertEqual(rc_bad, EXIT_VALIDATION)
            self.assertFalse((wt / ".baton").exists())

            rc_ok = cli_main(
                ["--state-dir", str(root / "state"), "--worktree", str(wt), "--json", "pack", "--input-json", payload]
            )
            self.assertEqual(rc_ok, EXIT_OK)

            old_local = os.environ.get("LOCALAPPDATA")
            old_xdg = os.environ.get("XDG_STATE_HOME")
            old_baton = os.environ.get("BATON_STATE_DIR")
            try:
                os.environ["LOCALAPPDATA"] = ""
                os.environ["XDG_STATE_HOME"] = ""
                os.environ.pop("BATON_STATE_DIR", None)
                d_path = default_state_dir()
                self.assertNotEqual(d_path, Path.cwd().resolve())
                self.assertEqual(d_path.name, "baton-relay")
            finally:
                if old_local is not None:
                    os.environ["LOCALAPPDATA"] = old_local
                if old_xdg is not None:
                    os.environ["XDG_STATE_HOME"] = old_xdg
                if old_baton is not None:
                    os.environ["BATON_STATE_DIR"] = old_baton


if __name__ == "__main__":
    unittest.main()
