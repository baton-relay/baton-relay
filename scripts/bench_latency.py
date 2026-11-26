# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Four-tier latency benchmark separating pure core, in-process CLI, cold subprocess, and offline demo."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from baton_core.cli import main as cli_main
from baton_core.snapshot import pack_handoff, resume_handoff
from baton_core.storage import BatonStore


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * (pct / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 3)


def _summarize(samples_ms: list[float]) -> dict[str, Any]:
    return {
        "n": len(samples_ms),
        "min_ms": round(min(samples_ms), 3),
        "p50_ms": _percentile(samples_ms, 50.0),
        "p95_ms": _percentile(samples_ms, 95.0),
        "max_ms": round(max(samples_ms), 3),
    }


def _seed_fixture(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Bench Runner",
            "GIT_AUTHOR_EMAIL": "bench@baton-relay.local",
            "GIT_COMMITTER_NAME": "Bench Runner",
            "GIT_COMMITTER_EMAIL": "bench@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    for args in (
        ["init", "-b", "main"],
        ["config", "user.name", "Bench Runner"],
        ["config", "user.email", "bench@baton-relay.local"],
        ["config", "core.autocrlf", "input"],
    ):
        subprocess.run(["git", "-C", str(repo_dir), *args], check=True, env=env, capture_output=True)

    # 65,536 B tracked artifact + 30-line focus fixture
    lines = [f"# line {i:03d}: synthetic cache fixture payload\n" for i in range(1, 41)]
    head_text = "".join(lines).encode("utf-8")
    pad_len = max(0, 65536 - len(head_text))
    artifact_bytes = head_text + (b"x" * pad_len)
    assert len(artifact_bytes) == 65536
    (repo_dir / "tracked_artifact.bin").write_bytes(artifact_bytes)

    subprocess.run(["git", "-C", str(repo_dir), "add", "tracked_artifact.bin"], check=True, env=env, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "chore: seed 64 KiB fixture"], check=True, env=env, capture_output=True)


def run_benchmark(iterations: int, demo_runs: int) -> dict[str, Any]:
    pyz_path = REPO_ROOT / "dist" / "baton.pyz"
    skill_entry = REPO_ROOT / "skills" / "baton-relay" / "scripts" / "baton.py"
    if not pyz_path.exists():
        raise FileNotFoundError(f"Missing {pyz_path}; build baton.pyz before benchmarking.")

    with tempfile.TemporaryDirectory(prefix="baton_bench_") as tmp:
        root = Path(tmp)
        repo_dir = root / "workspace"
        state_dir = root / "state"
        repo_dir.mkdir()
        state_dir.mkdir()
        _seed_fixture(repo_dir)

        store = BatonStore(state_dir=state_dir)
        packed = pack_handoff(
            store,
            repo_dir,
            {
                "goal": "Benchmark four-tier Baton Relay resume latency on a 64 KiB artifact",
                "checkpoint": "Seeded deterministic 65536-byte artifact with 30-line focus slice",
                "decisions": ["Report pure core, in-process CLI, cold subprocess, and demo separately"],
                "artifacts": ["tracked_artifact.bin"],
                "open_issues": ["None"],
                "next_actions": ["Run inspect resume verification across all four measurement tiers"],
                "focus": "tracked_artifact.bin#L1-L30",
            },
        )
        hid = packed["handoff_id"]

        # Warm up 1 call
        resume_handoff(store, repo_dir, handoff_id=hid, inspect_only=True)

        # Tier 1: Pure core direct Python call
        t1: list[float] = []
        for _ in range(iterations):
            s = time.perf_counter_ns()
            res = resume_handoff(store, repo_dir, handoff_id=hid, inspect_only=True)
            t1.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert res["ok"] is True

        # Tier 2: In-process CLI entry
        t2: list[float] = []
        cli_argv = ["--state-dir", str(state_dir), "--worktree", str(repo_dir), "--json", "resume", "--inspect", "--id", hid]
        for _ in range(iterations):
            buf = io.StringIO()
            s = time.perf_counter_ns()
            with contextlib.redirect_stdout(buf):
                rc = cli_main(cli_argv)
            t2.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert rc == 0

        # Tier 3a: Cold-start Python subprocess via plaintext skill entrypoint
        t3_src: list[float] = []
        cmd_src = [sys.executable, "-B", str(skill_entry), *cli_argv]
        for _ in range(iterations):
            s = time.perf_counter_ns()
            proc = subprocess.run(cmd_src, capture_output=True, text=True, check=False)
            t3_src.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert proc.returncode == 0, proc.stderr

        # Tier 3b: Cold-start Python subprocess via deterministic baton.pyz
        t3_pyz: list[float] = []
        cmd_pyz = [sys.executable, "-B", str(pyz_path), *cli_argv]
        for _ in range(iterations):
            s = time.perf_counter_ns()
            proc = subprocess.run(cmd_pyz, capture_output=True, text=True, check=False)
            t3_pyz.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert proc.returncode == 0, proc.stderr

        # Tier 4: Offline fixed-HEAD tamper demo end-to-end
        t4_src: list[float] = []
        t4_pyz: list[float] = []
        for _ in range(demo_runs):
            s = time.perf_counter_ns()
            p1 = subprocess.run([sys.executable, "-B", str(skill_entry), "--json", "demo"], capture_output=True, text=True, check=False)
            t4_src.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert p1.returncode == 0, p1.stderr

            s = time.perf_counter_ns()
            p2 = subprocess.run([sys.executable, "-B", str(pyz_path), "--json", "demo"], capture_output=True, text=True, check=False)
            t4_pyz.append((time.perf_counter_ns() - s) / 1_000_000.0)
            assert p2.returncode == 0, p2.stderr

    s3_src = _summarize(t3_src)
    s3_pyz = _summarize(t3_pyz)
    return {
        "schema": "baton-latency-report/v1",
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "fixture": {
            "artifact_bytes": 65536,
            "focus_lines": 30,
            "snapshot_bytes": int(packed["snapshot_bytes"]),
        },
        "tiers": {
            "tier1_pure_core_inspect": _summarize(t1),
            "tier2_in_process_cli_inspect": _summarize(t2),
            "tier3a_cold_subprocess_source_tree": s3_src,
            "tier3b_cold_subprocess_baton_pyz": s3_pyz,
            "tier4a_offline_demo_source_tree": _summarize(t4_src),
            "tier4b_offline_demo_baton_pyz": _summarize(t4_pyz),
        },
        "policy_checks": {
            "cold_cli_p95_under_80ms": (s3_src["p95_ms"] < 80.0 and s3_pyz["p95_ms"] < 80.0),
            "demo_p95_under_3000ms": (_summarize(t4_src)["p95_ms"] < 3000.0 and _summarize(t4_pyz)["p95_ms"] < 3000.0),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run four-tier Baton Relay latency benchmark")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--demo-runs", type=int, default=5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    report = run_benchmark(iterations=args.iterations, demo_runs=args.demo_runs)
    text = json.dumps(report, ensure_ascii=True, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
