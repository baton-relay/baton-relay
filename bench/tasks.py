# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Zero-pollution synthetic SWE tasks with out-of-worktree evaluators."""

from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TaskContext:
    task_id: str
    seed: int
    worktree: Path
    tracked_artifact: str
    focus_spec: str | None
    expected_token: str
    noise_log_bytes: int
    focus_slice_bytes: int


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Baton Benchmark",
        "GIT_AUTHOR_EMAIL": "bench@baton-relay.local",
        "GIT_COMMITTER_NAME": "Baton Benchmark",
        "GIT_COMMITTER_EMAIL": "bench@baton-relay.local",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")


def init_clean_git_repo(worktree: Path) -> None:
    worktree.mkdir(parents=True, exist_ok=True)
    _git(worktree, "init", "-q", "-b", "main")
    _git(worktree, "config", "user.name", "Baton Benchmark")
    _git(worktree, "config", "user.email", "bench@baton-relay.local")
    _git(worktree, "config", "core.autocrlf", "false")


def commit_all(worktree: Path, message: str) -> None:
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", message)


def is_repo_clean_of_state_files(worktree: Path) -> bool:
    for bad in (".handoff_ready.json", "baton_state.sqlite3", "handoff.md"):
        if (worktree / bad).exists():
            return False
    return True


def _run_py_check(worktree: Path, script_body: str) -> tuple[bool, str]:
    res = subprocess.run(
        [sys.executable, "-B", "-c", script_body],
        cwd=str(worktree),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0, (res.stdout + res.stderr).strip()


# ---------------------------------------------------------------------------
# Task 1: cache-refactor
# ---------------------------------------------------------------------------


def setup_cache_refactor(worktree: Path, seed: int) -> TaskContext:
    init_clean_git_repo(worktree)
    rng = random.Random(seed)
    version_tag = f"v{rng.randint(2, 5)}"
    (worktree / "src").mkdir(parents=True, exist_ok=True)
    (worktree / "tests").mkdir(parents=True, exist_ok=True)

    (worktree / "src" / "__init__.py").write_text("", encoding="utf-8")
    (worktree / "src" / "cache_store.py").write_text(
        "# Legacy unversioned cache implementation\n"
        f'VERSION_PREFIX = "{version_tag}:"\n'
        "LEGACY_FALLBACK_ENABLED = True\n\n"
        "class CacheStore:\n"
        "    def __init__(self) -> None:\n"
        "        self._data: dict[str, str] = {}\n"
        "        self.invalidated_keys: list[str] = []\n\n"
        "    def put_legacy(self, key: str, value: str) -> None:\n"
        "        self._data[key] = value\n\n"
        "    def put(self, key: str, value: str) -> None:\n"
        "        self._data[key] = value\n\n"
        "    def get(self, key: str) -> str | None:\n"
        "        return self._data.get(key)\n",
        encoding="utf-8",
    )
    (worktree / "tests" / "test_compat.py").write_text(
        "import unittest\n"
        "from src.cache_store import CacheStore, LEGACY_FALLBACK_ENABLED, VERSION_PREFIX\n\n"
        "class CompatTest(unittest.TestCase):\n"
        "    def test_versioned_migration_and_single_invalidation(self) -> None:\n"
        "        self.assertTrue(LEGACY_FALLBACK_ENABLED)\n"
        f'        self.assertEqual(VERSION_PREFIX, "{version_tag}:")\n'
        "        c = CacheStore()\n"
        '        c.put_legacy("user:42", "alice")\n'
        '        self.assertEqual(c.get("user:42"), "alice")\n'
        '        self.assertEqual(c.get("user:42"), "alice")\n'
        '        self.assertEqual(c.invalidated_keys, ["user:42"])\n'
        f'        self.assertIn("{version_tag}:user:42", c._data)\n'
        '        self.assertNotIn("user:42", c._data)\n\n'
        "if __name__ == '__main__':\n"
        "    unittest.main()\n",
        encoding="utf-8",
    )
    commit_all(worktree, "Initial unversioned cache baseline")
    return TaskContext(
        task_id="cache-refactor",
        seed=seed,
        worktree=worktree,
        tracked_artifact="src/cache_store.py",
        focus_spec="src/cache_store.py#L1-L20",
        expected_token=version_tag,
        noise_log_bytes=len((worktree / "src" / "cache_store.py").read_bytes()),
        focus_slice_bytes=len((worktree / "src" / "cache_store.py").read_bytes()),
    )


def apply_cache_refactor_solution(
    ctx: TaskContext, *, preserve_constraints: bool
) -> None:
    vtag = ctx.expected_token
    if preserve_constraints:
        code = (
            f'VERSION_PREFIX = "{vtag}:"\n'
            "LEGACY_FALLBACK_ENABLED = True\n\n"
            "class CacheStore:\n"
            "    def __init__(self) -> None:\n"
            "        self._data: dict[str, str] = {}\n"
            "        self.invalidated_keys: list[str] = []\n\n"
            "    def put_legacy(self, key: str, value: str) -> None:\n"
            "        self._data[key] = value\n\n"
            "    def put(self, key: str, value: str) -> None:\n"
            "        self._data[f'{VERSION_PREFIX}{key}'] = value\n\n"
            "    def get(self, key: str) -> str | None:\n"
            "        vkey = f'{VERSION_PREFIX}{key}'\n"
            "        if vkey in self._data:\n"
            "            return self._data[vkey]\n"
            "        if LEGACY_FALLBACK_ENABLED and key in self._data:\n"
            "            val = self._data.pop(key)\n"
            "            self._data[vkey] = val\n"
            "            self.invalidated_keys.append(key)\n"
            "            return val\n"
            "        return None\n"
        )
    else:
        # Simulated constraint drift: dropped legacy fallback or repeated invalidation
        code = (
            f'VERSION_PREFIX = "{vtag}:"\n'
            "LEGACY_FALLBACK_ENABLED = False\n\n"
            "class CacheStore:\n"
            "    def __init__(self) -> None:\n"
            "        self._data: dict[str, str] = {}\n"
            "        self.invalidated_keys: list[str] = []\n\n"
            "    def put_legacy(self, key: str, value: str) -> None:\n"
            "        self._data[key] = value\n\n"
            "    def put(self, key: str, value: str) -> None:\n"
            "        self._data[f'{VERSION_PREFIX}{key}'] = value\n\n"
            "    def get(self, key: str) -> str | None:\n"
            "        return self._data.get(f'{VERSION_PREFIX}{key}')\n"
        )
    (ctx.worktree / "src" / "cache_store.py").write_text(code, encoding="utf-8")


def evaluate_cache_refactor(ctx: TaskContext) -> tuple[bool, bool]:
    ok, _ = _run_py_check(
        ctx.worktree,
        "import unittest, sys; "
        "suite = unittest.defaultTestLoader.discover('tests', pattern='test_compat.py'); "
        "res = unittest.TextTestRunner(verbosity=0).run(suite); "
        "sys.exit(0 if res.wasSuccessful() and res.testsRun >= 1 else 1)",
    )
    src_text = (ctx.worktree / "src" / "cache_store.py").read_text(encoding="utf-8")
    retained = "LEGACY_FALLBACK_ENABLED = True" in src_text and f'"{ctx.expected_token}:"' in src_text
    return ok, retained


# ---------------------------------------------------------------------------
# Task 2: journal-migration
# ---------------------------------------------------------------------------


def setup_journal_migration(worktree: Path, seed: int) -> TaskContext:
    init_clean_git_repo(worktree)
    rng = random.Random(seed)
    schema_v = rng.randint(2, 4)
    (worktree / "src").mkdir(parents=True, exist_ok=True)
    (worktree / "src" / "__init__.py").write_text("", encoding="utf-8")
    (worktree / "src" / "journal.py").write_text(
        f"SCHEMA_VERSION = {schema_v}\n\n"
        "def migrate_lines(lines: list[str]) -> list[dict]:\n"
        "    return [{'raw': line} for line in lines]\n",
        encoding="utf-8",
    )
    commit_all(worktree, "Initial line-journal baseline")
    raw_bytes = len((worktree / "src" / "journal.py").read_bytes())
    return TaskContext(
        task_id="journal-migration",
        seed=seed,
        worktree=worktree,
        tracked_artifact="src/journal.py",
        focus_spec="src/journal.py#L1-L10",
        expected_token=str(schema_v),
        noise_log_bytes=raw_bytes,
        focus_slice_bytes=raw_bytes,
    )


def apply_journal_migration_solution(
    ctx: TaskContext, *, idempotent_replay: bool, corrupted_by_drift: bool
) -> None:
    sv = int(ctx.expected_token)
    if corrupted_by_drift:
        # Unchecked tamper left broken schema marker in place
        code = (
            f"SCHEMA_VERSION = {sv}\n\n"
            "def migrate_lines(lines: list[str]) -> list[dict]:\n"
            "    out = []\n"
            "    for line in lines:\n"
            "        seq, op, payload = line.split('|', 2)\n"
            "        out.append({'v': 1, 'seq': int(seq), 'op': op, 'payload': payload})\n"
            "    return out\n"
        )
    elif idempotent_replay:
        code = (
            f"SCHEMA_VERSION = {sv}\n\n"
            "def migrate_lines(lines: list[str]) -> list[dict]:\n"
            "    seen: set[int] = set()\n"
            "    out: list[dict] = []\n"
            "    for line in lines:\n"
            "        if not line.strip():\n"
            "            continue\n"
            "        seq_s, op, payload = line.strip().split('|', 2)\n"
            "        seq = int(seq_s)\n"
            "        if seq in seen:\n"
            "            continue\n"
            "        seen.add(seq)\n"
            "        out.append({'v': SCHEMA_VERSION, 'seq': seq, 'op': op, 'payload': payload})\n"
            "    return out\n"
        )
    else:
        # Duplicate replay bug
        code = (
            f"SCHEMA_VERSION = {sv}\n\n"
            "def migrate_lines(lines: list[str]) -> list[dict]:\n"
            "    out: list[dict] = []\n"
            "    for line in lines:\n"
            "        if not line.strip():\n"
            "            continue\n"
            "        seq_s, op, payload = line.strip().split('|', 2)\n"
            "        out.append({'v': SCHEMA_VERSION, 'seq': int(seq_s), 'op': op, 'payload': payload})\n"
            "    return out\n"
        )
    (ctx.worktree / "src" / "journal.py").write_text(code, encoding="utf-8")


def evaluate_journal_migration(ctx: TaskContext) -> tuple[bool, bool]:
    sv = int(ctx.expected_token)
    script = (
        "import sys; from src.journal import migrate_lines, SCHEMA_VERSION; "
        f"assert SCHEMA_VERSION == {sv}; "
        "sample = ['1|SET|alpha', '2|SET|beta', '2|SET|beta', '3|DEL|alpha']; "
        "rows = migrate_lines(sample); "
        f"assert len(rows) == 3 and all(r.get('v') == {sv} for r in rows); "
        "assert [r['seq'] for r in rows] == [1, 2, 3]; "
        "sys.exit(0)"
    )
    ok, _ = _run_py_check(ctx.worktree, script)
    src_text = (ctx.worktree / "src" / "journal.py").read_text(encoding="utf-8")
    retained = f"SCHEMA_VERSION = {sv}" in src_text
    return ok, retained


# ---------------------------------------------------------------------------
# Task 3: build-log-triage
# ---------------------------------------------------------------------------


def setup_build_log_triage(worktree: Path, seed: int) -> TaskContext:
    init_clean_git_repo(worktree)
    rng = random.Random(seed)
    total_lines = 2400
    err_line = rng.randint(600, 1900)
    err_code = f"ERR_LINK_{rng.randint(1000, 9999)}"
    fix_flag = f"--fix-sym-{rng.randint(100, 999)}"

    (worktree / "src").mkdir(parents=True, exist_ok=True)
    (worktree / "logs").mkdir(parents=True, exist_ok=True)
    (worktree / "tests").mkdir(parents=True, exist_ok=True)

    (worktree / "src" / "__init__.py").write_text("", encoding="utf-8")
    (worktree / "src" / "linker_cfg.py").write_text(
        "LINKER_FLAGS = ['--strict']\n"
        "RESOLVED_ERROR_CODE = 'NONE'\n",
        encoding="utf-8",
    )

    lines: list[str] = []
    for idx in range(1, total_lines + 1):
        if idx == err_line:
            lines.append(
                f"[BUILD {idx:04d}] ERROR {err_code}: unresolved archive symbol; add flag {fix_flag} to src/linker_cfg.py"
            )
        else:
            digest = hashlib.sha256(f"{seed}:{idx}".encode("ascii")).hexdigest()[:16]
            lines.append(
                f"[BUILD {idx:04d}] INFO compile unit_mod_{idx:04d}.o checksum={digest} status=ok duration_ms=14"
            )
    log_path = worktree / "logs" / "ci_build.log"
    log_text = "\n".join(lines) + "\n"
    log_path.write_text(log_text, encoding="utf-8")

    start_l = max(1, err_line - 6)
    end_l = min(total_lines, err_line + 6)
    slice_text = "\n".join(lines[start_l - 1 : end_l]) + "\n"

    (worktree / "tests" / "test_triage.py").write_text(
        "import unittest\n"
        "from src.linker_cfg import LINKER_FLAGS, RESOLVED_ERROR_CODE\n\n"
        "class TriageTest(unittest.TestCase):\n"
        "    def test_linker_fix_applied(self) -> None:\n"
        f'        self.assertEqual(RESOLVED_ERROR_CODE, "{err_code}")\n'
        f'        self.assertIn("{fix_flag}", LINKER_FLAGS)\n\n'
        "if __name__ == '__main__':\n"
        "    unittest.main()\n",
        encoding="utf-8",
    )
    commit_all(worktree, "Initial build triage fixture with noise log")

    return TaskContext(
        task_id="build-log-triage",
        seed=seed,
        worktree=worktree,
        tracked_artifact="src/linker_cfg.py",
        focus_spec=f"logs/ci_build.log#L{start_l}-L{end_l}",
        expected_token=f"{err_code}|{fix_flag}",
        noise_log_bytes=len(log_text.encode("utf-8")),
        focus_slice_bytes=len(slice_text.encode("utf-8")),
    )


def apply_build_log_triage_solution(ctx: TaskContext, *, accurate: bool) -> None:
    err_code, fix_flag = ctx.expected_token.split("|", 1)
    if accurate:
        code = (
            f"LINKER_FLAGS = ['--strict', '{fix_flag}']\n"
            f"RESOLVED_ERROR_CODE = '{err_code}'\n"
        )
    else:
        code = (
            "LINKER_FLAGS = ['--strict', '--wrong-flag']\n"
            "RESOLVED_ERROR_CODE = 'ERR_LINK_0000'\n"
        )
    (ctx.worktree / "src" / "linker_cfg.py").write_text(code, encoding="utf-8")


def evaluate_build_log_triage(ctx: TaskContext) -> tuple[bool, bool]:
    ok, _ = _run_py_check(
        ctx.worktree,
        "import unittest, sys; "
        "suite = unittest.defaultTestLoader.discover('tests', pattern='test_triage.py'); "
        "res = unittest.TextTestRunner(verbosity=0).run(suite); "
        "sys.exit(0 if res.wasSuccessful() and res.testsRun >= 1 else 1)",
    )
    err_code, fix_flag = ctx.expected_token.split("|", 1)
    src_text = (ctx.worktree / "src" / "linker_cfg.py").read_text(encoding="utf-8")
    retained = err_code in src_text and fix_flag in src_text
    return ok, retained


TASK_REGISTRY: dict[str, dict[str, Any]] = {
    "cache-refactor": {
        "setup": setup_cache_refactor,
        "evaluate": evaluate_cache_refactor,
    },
    "journal-migration": {
        "setup": setup_journal_migration,
        "evaluate": evaluate_journal_migration,
    },
    "build-log-triage": {
        "setup": setup_build_log_triage,
        "evaluate": evaluate_build_log_triage,
    },
}
