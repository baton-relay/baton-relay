# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for T2 hop watchdog (wall/idle timeouts, watermark early-stop, tree cleanup)."""

from __future__ import annotations

import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.universal.t2_loop import main as t2_main, run_t2_loop  # noqa: E402
from adapters.universal.t2_watchdog import HopWatchdog, WatchdogConfig  # noqa: E402
from baton_core.errors import ValidationError  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402

PY_EXE = sys.executable


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="Watchdog Test",
        GIT_AUTHOR_EMAIL="watchdog@baton-relay.local",
        GIT_COMMITTER_NAME="Watchdog Test",
        GIT_COMMITTER_EMAIL="watchdog@baton-relay.local",
        GIT_TERMINAL_PROMPT="0",
    )
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "app.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_pid_dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


class T2WatchdogContractTests(unittest.TestCase):
    def test_watchdog_config_validation(self) -> None:
        default_cfg = WatchdogConfig()
        self.assertFalse(default_cfg.is_enabled())
        self.assertEqual(default_cfg.watermark_early_stop, "off")
        self.assertEqual(default_cfg.terminate_grace_seconds, 1.5)

        enabled_cfg = WatchdogConfig(
            hop_timeout_seconds=12,
            idle_timeout_seconds=4.5,
            watermark_early_stop="soft_handoff",
            watermark_grace_seconds=0.5,
            terminate_grace_seconds=0.2,
        )
        self.assertTrue(enabled_cfg.is_enabled())
        self.assertEqual(enabled_cfg.to_dict()["hop_timeout_seconds"], 12.0)

        invalid_cases = [
            {"hop_timeout_seconds": 0},
            {"hop_timeout_seconds": -1.0},
            {"hop_timeout_seconds": float("nan")},
            {"hop_timeout_seconds": float("inf")},
            {"hop_timeout_seconds": True},
            {"idle_timeout_seconds": 0.0},
            {"idle_timeout_seconds": -5},
            {"watermark_early_stop": "always"},
            {"watermark_grace_seconds": -0.1},
            {"watermark_grace_seconds": float("inf")},
            {"terminate_grace_seconds": -1.0},
            {"terminate_grace_seconds": False},
        ]
        for kwargs in invalid_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError) as ctx:
                    WatchdogConfig(**kwargs)
                self.assertEqual(ctx.exception.code, "INVALID_WATCHDOG_CONFIG")

    def test_hop_watchdog_unit_clocks_and_watermark_grace(self) -> None:
        now = [100.0]
        wd = HopWatchdog(
            WatchdogConfig(
                hop_timeout_seconds=10.0,
                idle_timeout_seconds=3.0,
                watermark_early_stop="soft_handoff",
                watermark_grace_seconds=1.5,
            ),
            mono_clock=lambda: now[0],
        )
        now[0] = 102.0
        self.assertIsNone(wd.evaluate(gate_action="ok", effective_tokens=10000))
        wd.note_activity("stdout")
        now[0] = 104.5
        wd.note_activity("stderr")
        self.assertIsNone(wd.evaluate(gate_action="soft_handoff", effective_tokens=30000))
        now[0] = 105.5
        # Reset grace if gate drops below threshold
        self.assertIsNone(wd.evaluate(gate_action="ok", effective_tokens=20000))
        wd.note_activity("telemetry")
        now[0] = 106.0
        self.assertIsNone(wd.evaluate(gate_action="soft_handoff", effective_tokens=31000))
        now[0] = 107.6
        trip = wd.evaluate(gate_action="soft_handoff", effective_tokens=32000)
        self.assertIsNotNone(trip)
        assert trip is not None
        self.assertEqual(trip.reason, "watermark_soft_handoff")
        self.assertEqual(trip.stop_reason, "watermark_soft_handoff")
        self.assertEqual(wd.evaluate(gate_action="ok"), trip)
        snap = wd.snapshot()
        self.assertTrue(snap["tripped"])
        self.assertEqual(snap["reason"], "watermark_soft_handoff")
        self.assertEqual(snap["last_activity_source"], "telemetry")

        # Idle timeout unit check
        now_i = [0.0]
        wd_idle = HopWatchdog(WatchdogConfig(idle_timeout_seconds=2.0), mono_clock=lambda: now_i[0])
        now_i[0] = 1.5
        wd_idle.note_activity("stdout")
        now_i[0] = 3.0
        self.assertIsNone(wd_idle.evaluate())
        now_i[0] = 3.6
        trip_i = wd_idle.evaluate()
        self.assertIsNotNone(trip_i)
        assert trip_i is not None
        self.assertEqual(trip_i.reason, "idle_timeout")

        # Hard-stop mode ignores soft_handoff and trips on hard_stop
        now2 = [10.0]
        wd_hard = HopWatchdog(
            WatchdogConfig(watermark_early_stop="hard_stop", watermark_grace_seconds=0.0),
            mono_clock=lambda: now2[0],
        )
        self.assertIsNone(wd_hard.evaluate(gate_action="soft_handoff", effective_tokens=29000))
        trip_h = wd_hard.evaluate(gate_action="hard_stop", effective_tokens=35000)
        self.assertIsNotNone(trip_h)
        assert trip_h is not None
        self.assertEqual(trip_h.reason, "watermark_hard_stop")

    def test_hop_timeout_cleans_grandchild_process_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "repo"
            wt.mkdir()
            _init_git_repo(wt)
            state_dir = root / "state"
            pid_file = root / "grandchild.pid"
            child_script = root / "spawn_tree.py"
            child_script.write_text(
                "import pathlib, subprocess, sys, time\n"
                "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                "pathlib.Path(sys.argv[1]).write_text(str(gc.pid), encoding='utf-8')\n"
                "print('ready', flush=True)\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            store = BatonStore(state_dir=state_dir)
            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="custom",
                runner_cmd_template=[PY_EXE, "-B", str(child_script), str(pid_file)],
                initial_prompt="run",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                hop_timeout_seconds=0.5,
                terminate_grace_seconds=0.2,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["stop_reason"], "hop_timeout")
            self.assertTrue(res["refused_restart"])
            self.assertTrue(res["watchdog"]["tripped"])
            self.assertEqual(res["watchdog"]["tripped_hop"], 1)
            self.assertEqual(res["watchdog"]["reason"], "hop_timeout")
            self.assertTrue(res["iterations"][0]["watchdog_tripped"])
            self.assertTrue(pid_file.is_file())
            gc_pid = int(pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(_wait_pid_dead(gc_pid, timeout=3.0), f"grandchild pid {gc_pid} survived cleanup")

    def test_idle_timeout_trips_on_hang_and_refreshes_on_output_and_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "repo"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            # Case 1: silent child trips idle_timeout
            hang_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="custom",
                runner_cmd_template=[PY_EXE, "-B", "-c", "import time; time.sleep(10)"],
                initial_prompt="hang",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                idle_timeout_seconds=0.35,
                terminate_grace_seconds=0.15,
            )
            self.assertFalse(hang_res["ok"])
            self.assertEqual(hang_res["stop_reason"], "idle_timeout")
            self.assertTrue(hang_res["watchdog"]["tripped"])
            self.assertEqual(hang_res["watchdog"]["reason"], "idle_timeout")

            # Case 2: periodic stdout, stderr, and usage-log telemetry keep idle watchdog alive
            usage_log = root / "usage.jsonl"
            active_script = root / "active_child.py"
            active_script.write_text(
                "import json, pathlib, sys, time\n"
                "log_p = pathlib.Path(sys.argv[1])\n"
                "print('tick stdout', flush=True)\n"
                "time.sleep(0.15)\n"
                "print('tick stderr', file=sys.stderr, flush=True)\n"
                "time.sleep(0.15)\n"
                "ev = {'type': 'assistant/message', 'id': 'm1', 'data': {'usage': {'inputTokens': 2000, 'cacheReadTokens': 1000, 'cacheWriteTokens': 0}}}\n"
                "log_p.write_text(json.dumps(ev) + '\\n', encoding='utf-8')\n"
                "time.sleep(0.15)\n"
                "ev2 = {'type': 'assistant/message', 'id': 'm2', 'data': {'usage': {'inputTokens': 2500, 'cacheReadTokens': 1000, 'cacheWriteTokens': 0}}}\n"
                "with log_p.open('a', encoding='utf-8') as fh: fh.write(json.dumps(ev2) + '\\n')\n"
                "time.sleep(0.12)\n",
                encoding="utf-8",
            )
            alive_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="dsh",
                runner_cmd_template=[PY_EXE, "-B", str(active_script), str(usage_log)],
                use_stdin=False,
                usage_log_path=usage_log,
                initial_prompt="active",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                idle_timeout_seconds=0.35,
                terminate_grace_seconds=0.15,
            )
            self.assertFalse(alive_res["watchdog"]["tripped"])
            self.assertEqual(alive_res["stop_reason"], "missing_signal")
            self.assertGreaterEqual(alive_res["iterations"][0]["watchdog"]["activity_events"], 3)
            self.assertEqual(alive_res["iterations"][0]["last_context_tokens"], 3500)

    def test_streaming_watermark_early_stop_with_clamped_shared_64k_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "repo"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            emitter = root / "emit_tokens.py"
            emitter.write_text(
                "import json, sys, time\n"
                "tok = int(sys.argv[1])\n"
                "sleep_s = float(sys.argv[2])\n"
                "ev = {'type': 'assistant/message', 'id': 'w1', 'data': {'usage': {'inputTokens': tok, 'cacheReadTokens': 0, 'cacheWriteTokens': 0}}}\n"
                "print(json.dumps(ev), flush=True)\n"
                "if sleep_s > 0:\n"
                "    time.sleep(sleep_s)\n",
                encoding="utf-8",
            )

            # shared-64k clamps to lookahead=21000, soft=29000, hard=35000
            soft_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="dsh",
                runner_cmd_template=[PY_EXE, "-B", str(emitter), "30000", "10"],
                use_stdin=False,
                initial_prompt="soft",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                gate_profile="shared-64k",
                watermark_early_stop="soft_handoff",
                watermark_grace_seconds=0.0,
                terminate_grace_seconds=0.15,
            )
            self.assertFalse(soft_res["ok"])
            self.assertEqual(soft_res["stop_reason"], "watermark_soft_handoff")
            self.assertTrue(soft_res["watchdog"]["tripped"])
            self.assertEqual(soft_res["gate_policy"]["soft_limit"], 29000)
            self.assertEqual(soft_res["gate_policy"]["hard_limit"], 35000)
            self.assertEqual(soft_res["iterations"][0]["gate_action"], "soft_handoff")
            self.assertEqual(soft_res["iterations"][0]["last_context_tokens"], 30000)

            hard_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="dsh",
                runner_cmd_template=[PY_EXE, "-B", str(emitter), "36000", "10"],
                use_stdin=False,
                initial_prompt="hard",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                gate_profile="shared-64k",
                watermark_early_stop="hard_stop",
                watermark_grace_seconds=0.0,
                terminate_grace_seconds=0.15,
            )
            self.assertFalse(hard_res["ok"])
            self.assertEqual(hard_res["stop_reason"], "watermark_hard_stop")
            self.assertTrue(hard_res["watchdog"]["tripped"])
            self.assertEqual(hard_res["iterations"][0]["gate_action"], "hard_stop")

            # Default mode ("off") preserves backward compatibility and does not kill on watermark
            off_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="dsh",
                runner_cmd_template=[PY_EXE, "-B", str(emitter), "36000", "0"],
                use_stdin=False,
                initial_prompt="off",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                heartbeat_interval_seconds=0.0,
                gate_profile="shared-64k",
                watermark_early_stop="off",
            )
            self.assertFalse(off_res["watchdog"]["tripped"])
            self.assertEqual(off_res["stop_reason"], "missing_signal")
            self.assertEqual(off_res["iterations"][0]["gate_action"], "hard_stop")

    def test_cli_dry_run_exposes_watchdog_and_gate_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "repo"
            wt.mkdir()
            _init_git_repo(wt)
            state_dir = root / "state"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = t2_main(
                    [
                        "--worktree",
                        str(wt),
                        "--state-dir",
                        str(state_dir),
                        "--runner",
                        "dsh",
                        "--prompt",
                        "check",
                        "--allow-headless-exec",
                        "--gate-profile",
                        "shared-64k",
                        "--hop-timeout-seconds",
                        "45",
                        "--idle-timeout-seconds",
                        "12",
                        "--watermark-early-stop",
                        "soft_handoff",
                        "--watermark-grace-seconds",
                        "2.5",
                        "--terminate-grace-seconds",
                        "1.0",
                        "--dry-run",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["stop_reason"], "dry_run")
            self.assertEqual(data["gate_policy"]["hard_limit"], 35000)
            self.assertEqual(data["gate_policy"]["soft_limit"], 29000)
            self.assertEqual(data["watchdog"]["config"]["hop_timeout_seconds"], 45.0)
            self.assertEqual(data["watchdog"]["config"]["idle_timeout_seconds"], 12.0)
            self.assertEqual(data["watchdog"]["config"]["watermark_early_stop"], "soft_handoff")
            self.assertEqual(data["watchdog"]["config"]["watermark_grace_seconds"], 2.5)
            self.assertEqual(data["watchdog"]["config"]["terminate_grace_seconds"], 1.0)


if __name__ == "__main__":
    unittest.main()
