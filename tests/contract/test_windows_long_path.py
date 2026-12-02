# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for Windows MAX_PATH (>=240 char) extended-length path protection."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
for entry in (str(REPO_ROOT), str(SRC_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from adapters.universal.t2_loop import signal_file_path, write_handoff_ready_signal
from baton_core.plan import init_plan, load_plan
from baton_core.snapshot import pack_handoff, resume_handoff
from baton_core.storage import (
    WIN_LONG_PATH_THRESHOLD,
    BatonStore,
    _atomic_write_exclusive,
    _make_atomic_temp_path,
    atomic_write_bytes,
    to_win_long_path,
)


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Contract Test",
            "GIT_AUTHOR_EMAIL": "test@baton-relay.local",
            "GIT_COMMITTER_NAME": "Contract Test",
            "GIT_COMMITTER_EMAIL": "test@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    subprocess.run(["git", "init"], cwd=repo_dir, env=env, check=True, capture_output=True)
    (repo_dir / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, env=env, check=True, capture_output=True)


def _cleanup_long_tree(root: Path) -> None:
    root_fs = to_win_long_path(root)
    if not os.path.exists(root_fs):
        return
    for cur, dirs, files in os.walk(root_fs, topdown=False):
        for fname in files:
            try:
                os.unlink(os.path.join(cur, fname))
            except OSError:
                pass
        for dname in dirs:
            try:
                os.rmdir(os.path.join(cur, dname))
            except OSError:
                pass
    try:
        os.rmdir(root_fs)
    except OSError:
        pass


class WindowsLongPathContractTests(unittest.TestCase):
    def test_to_win_long_path_rules(self) -> None:
        self.assertEqual(WIN_LONG_PATH_THRESHOLD, 240)

        posix_sample = "/tmp/" + ("a" * 260) + "/snap.json"
        self.assertEqual(to_win_long_path(posix_sample, _platform="posix"), posix_sample)

        drive_root = chr(67) + ":" + "\\"
        short_drive = drive_root + "short\\state\\manifest.json"
        short_res = to_win_long_path(short_drive, _platform="nt")
        self.assertFalse(short_res.startswith("\\\\?\\"))

        long_drive = drive_root + "\\".join(["seg_" + ("x" * 35)] * 7) + "\\file.manifest.json"
        self.assertGreaterEqual(len(long_drive), 260)
        long_res = to_win_long_path(long_drive, _platform="nt")
        self.assertTrue(long_res.startswith("\\\\?\\" + drive_root), long_res)
        # Idempotent when already prefixed
        self.assertEqual(to_win_long_path(long_res, _platform="nt"), long_res)

        long_unc = "\\\\fileserver\\share\\" + "\\".join(["dir_" + ("y" * 35)] * 7) + "\\manifest.json"
        self.assertGreaterEqual(len(long_unc), 260)
        unc_res = to_win_long_path(long_unc, _platform="nt")
        self.assertTrue(unc_res.startswith("\\\\?\\UNC\\fileserver\\share\\"), unc_res)
        self.assertEqual(to_win_long_path(unc_res, _platform="nt"), unc_res)

        device_path = r"\\.\pipe\baton_test"
        self.assertEqual(to_win_long_path(device_path, _platform="nt"), device_path)

    def test_atomic_temp_filename_compact_suffix(self) -> None:
        target = Path("/tmp/ho_20261201_120000_0123456789abcdef.manifest.json")
        tmp = _make_atomic_temp_path(target)
        self.assertEqual(tmp.parent, target.parent)
        self.assertRegex(tmp.name, r"^\.ho_20261201_120000_0123456789abcdef\.manifest\.json\.tmp_[0-9a-f]{8}$")
        self.assertEqual(len(tmp.name) - len(target.name), 14)

    def test_atomic_write_and_exclusive_beyond_max_path(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="baton_lp_"))
        self.addCleanup(_cleanup_long_tree, base)

        deep_dir = base
        while len(str(deep_dir)) < 225:
            deep_dir = deep_dir / ("nested_" + "a" * 28)

        target = deep_dir / "ho_20261201_164651_0123456789abcdef.manifest.json"
        self.assertGreaterEqual(len(str(target)), 275)

        _atomic_write_exclusive(target, b'{"ok": true}\n')
        self.assertEqual(Path(to_win_long_path(target)).read_bytes(), b'{"ok": true}\n')

        with self.assertRaises(FileExistsError):
            _atomic_write_exclusive(target, b'{"ok": false}\n')
        self.assertEqual(Path(to_win_long_path(target)).read_bytes(), b'{"ok": true}\n')

        view = deep_dir / "latest.md"
        atomic_write_bytes(view, b"v1")
        atomic_write_bytes(view, b"v2")
        self.assertEqual(Path(to_win_long_path(view)).read_bytes(), b"v2")

        leftovers = [name for name in os.listdir(to_win_long_path(deep_dir)) if ".tmp_" in name]
        self.assertEqual(leftovers, [])

    def test_pack_resume_plan_and_t2_signal_beyond_max_path(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="baton_lp_e2e_"))
        self.addCleanup(_cleanup_long_tree, base)

        wt = base / "repo"
        wt.mkdir(parents=True, exist_ok=True)
        _init_git_repo(wt)

        # Build a state_dir deep enough that snapshot manifest + temp suffix exceed 280 chars
        state_dir = base / "state_root"
        while len(str(state_dir)) < 195:
            state_dir = state_dir / ("runtime_segment_" + "b" * 24)

        store = BatonStore(state_dir=state_dir, worktree_root=wt)
        ws_key = store.ensure_worktree(wt)

        init_plan(
            store,
            ws_key,
            goal="Verify Windows extended-length paths",
            batons=[
                {"id": "B1", "title": "Stage one", "exit_gate": "unit test green"},
                {"id": "B2", "title": "Stage two", "exit_gate": "final verify"},
            ],
        )
        loaded_plan = load_plan(store, ws_key)
        self.assertIsNotNone(loaded_plan)
        assert loaded_plan is not None
        self.assertEqual(len(loaded_plan["batons"]), 2)

        payload = {
            "goal": "Verify end-to-end relay under deep state directory (>280 chars).",
            "current_stage": "B1 complete",
            "summary": "Completed B1 storage long-path hardening and verified atomic writes above 280 chars.",
            "decisions": ["Use Windows extended-length path prefix when >=240 chars"],
            "artifacts": ["README.md"],
            "open_issues": ["None"],
            "next_actions": ["Run final verification in B2"],
        }
        pack_res = pack_handoff(
            store,
            wt,
            payload,
            auto_relay=True,
            baton_done="B1",
            emit_t2_signal=True,
            t2_run_id="run_longpath_test",
        )
        self.assertGreaterEqual(len(pack_res["manifest_path"]), 275)
        self.assertFalse(pack_res["manifest_path"].startswith("\\\\?\\"))
        self.assertFalse(pack_res["snapshot_path"].startswith("\\\\?\\"))
        self.assertTrue(os.path.isfile(to_win_long_path(pack_res["manifest_path"])))
        self.assertTrue(os.path.isfile(to_win_long_path(pack_res["t2_signal_path"])))

        resume_res = resume_handoff(
            store,
            wt,
            handoff_id=pack_res["handoff_id"],
            claimer_id="longpath_claimer",
        )
        self.assertEqual(resume_res["handoff_id"], pack_res["handoff_id"])
        self.assertEqual(resume_res["status"], "in_progress")

        sig_target = write_handoff_ready_signal(
            state_dir,
            ws_key,
            run_id="run_longpath_test",
            handoff_id=pack_res["handoff_id"],
            cost_usd=0.05,
        )
        self.assertEqual(sig_target, signal_file_path(state_dir, ws_key))
        sig_payload = json.loads(Path(to_win_long_path(sig_target)).read_text(encoding="utf-8"))
        self.assertEqual(sig_payload["handoff_id"], pack_res["handoff_id"])
        self.assertTrue(re.match(r"^sig_[0-9a-f]{16}$", sig_payload["signal_id"]))


if __name__ == "__main__":
    unittest.main()
