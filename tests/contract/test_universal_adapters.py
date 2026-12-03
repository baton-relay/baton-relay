# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for SKILL.md, plugin manifests, T1 hooks, and T2 headless loop."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.universal.t1_hooks import (  # noqa: E402
    handle_claude_hook,
    handle_gemini_hook,
    normalize_usage_event,
)
from adapters.universal.t2_loop import (  # noqa: E402
    RunnerOutcome,
    build_runner_command,
    run_t2_loop,
    signal_file_path,
    write_handoff_ready_signal,
)
from baton_core.constants import EXIT_LEASE_CONFLICT  # noqa: E402
from baton_core.errors import LeaseConflictError, ValidationError  # noqa: E402
from baton_core.plan import init_plan  # noqa: E402
from baton_core.snapshot import pack_handoff, resume_handoff  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402

PY_EXE = sys.executable


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Adapter Test",
            "GIT_AUTHOR_EMAIL": "adapter@baton-relay.local",
            "GIT_COMMITTER_NAME": "Adapter Test",
            "GIT_COMMITTER_EMAIL": "adapter@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "app.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "initial"], env=env, check=True, capture_output=True)


def _snapshot_tree(repo_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(repo_dir.rglob("*")):
        if ".git" in p.parts:
            continue
        rel = p.relative_to(repo_dir).as_posix()
        if p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        elif p.is_dir():
            out[rel + "/"] = "DIR"
    return out


class SkillAndPluginContractTests(unittest.TestCase):
    def test_single_skill_md_and_frontmatter(self) -> None:
        all_skills = [
            p.relative_to(REPO_ROOT).as_posix()
            for p in REPO_ROOT.rglob("SKILL.md")
            if not (set(p.parts) & {".git", "dist", ".venv", "venv"})
        ]
        self.assertEqual(all_skills, ["skills/baton-relay/SKILL.md"])

        skill_path = REPO_ROOT / "skills" / "baton-relay" / "SKILL.md"
        text = skill_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0], "---")
        end_idx = lines.index("---", 1)
        fm_lines = lines[1:end_idx]
        body_lines = lines[end_idx + 1 :]
        self.assertLess(len(body_lines), 500)

        fm_keys = {}
        for line in fm_lines:
            key, val = line.split(":", 1)
            fm_keys[key.strip()] = val.strip()
        self.assertEqual(set(fm_keys.keys()), {"name", "description"})
        self.assertEqual(fm_keys["name"], "baton-relay")
        self.assertGreater(len(fm_keys["description"]), 40)
        self.assertLessEqual(len(fm_keys["description"]), 1024)

        for required_ref in ("scripts/baton.py", "scripts/baton.pyz", "references/PROTOCOL.md", "references/HOST_ADAPTERS.md", "demo"):
            self.assertIn(required_ref, text)
        self.assertNotIn("80 ms", text.lower())
        self.assertNotIn("80ms", text.lower())

        for doc_rel in (
            "skills/baton-relay/AGENTS.md",
            "skills/baton-relay/references/PROTOCOL.md",
            "skills/baton-relay/references/HOST_ADAPTERS.md",
        ):
            p = REPO_ROOT / doc_rel
            self.assertTrue(p.is_file(), f"Missing doc: {doc_rel}")
            doc_text = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"[\u3400-\u9fff]", doc_text))
            self.assertIsNone(re.search(r"[A-Za-z]:\\", doc_text))

    def test_claude_plugin_and_hook_snippets(self) -> None:
        marketplace = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(marketplace["name"], "baton-relay-tools")
        plugins = marketplace["plugins"]
        self.assertEqual(len(plugins), 1)
        self.assertEqual(plugins[0]["name"], "baton-relay")
        self.assertEqual(plugins[0]["source"], "./")

        plugin = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["name"], "baton-relay")
        self.assertEqual(plugin["version"], "0.1.1")
        self.assertEqual(plugin["license"], "Apache-2.0")

        claude_snip = json.loads((REPO_ROOT / "adapters" / "universal" / "claude_settings_snippet.json").read_text(encoding="utf-8"))
        self.assertIn("PreToolUse", claude_snip["hooks"])
        self.assertIn("Stop", claude_snip["hooks"])

        gemini_snip = json.loads((REPO_ROOT / "adapters" / "universal" / "gemini_settings_snippet.json").read_text(encoding="utf-8"))
        self.assertIn("BeforeTool", gemini_snip["hooks"])
        self.assertIn("AfterAgent", gemini_snip["hooks"])


class T1HooksContractTests(unittest.TestCase):
    def test_usage_normalization_exact_estimated_unknown(self) -> None:
        exact_inc = normalize_usage_event(
            "gemini",
            {"usage": {"input_tokens": 60000, "cached_tokens": 20000}, "cache_semantics": "included_in_input", "usage_scope": "single_turn"},
        )
        self.assertEqual(exact_inc["value"], 60000)
        self.assertEqual(exact_inc["confidence"], "context_exact")

        exact_exc = normalize_usage_event(
            "claude",
            {"usage": {"input_tokens": 12000, "cache_read_input_tokens": 50000}, "usage_scope": "single_turn"},
        )
        self.assertEqual(exact_exc["value"], 62000)
        self.assertEqual(exact_exc["cache_semantics"], "excluded_from_input")
        self.assertEqual(exact_exc["confidence"], "context_exact")

        est = normalize_usage_event("claude", {"estimated_tokens": 81000})
        self.assertEqual(est["value"], 81000)
        self.assertEqual(est["confidence"], "context_estimated")

        unk_cum = normalize_usage_event(
            "gemini",
            {"usage": {"input_tokens": 180000}, "usage_scope": "cumulative", "cache_semantics": "included_in_input"},
        )
        self.assertIsNone(unk_cum["value"])
        self.assertEqual(unk_cum["confidence"], "unknown")
        self.assertEqual(unk_cum["usage_scope"], "cumulative")

        unk_empty = normalize_usage_event("claude", {})
        self.assertIsNone(unk_empty["value"])
        self.assertEqual(unk_empty["confidence"], "unknown")

    def test_claude_pre_tool_use_advisory_and_unknown_never_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            wt.mkdir()
            (wt / "huge.log").write_bytes(b"x" * (50 * 1024))

            over_lines = handle_claude_hook(
                "PreToolUse",
                {"tool_name": "Read", "tool_input": {"file_path": "app.py", "StartLine": 1, "EndLine": 650}},
                worktree=wt,
            )
            self.assertTrue(over_lines["continue"])
            self.assertNotIn("permissionDecision", over_lines["hookSpecificOutput"])
            self.assertIn("Large read advisory", over_lines["hookSpecificOutput"]["additionalContext"])

            over_bytes = handle_claude_hook(
                "PreToolUse",
                {"tool_name": "Read", "tool_input": {"file_path": "huge.log"}},
                worktree=wt,
            )
            self.assertTrue(over_bytes["continue"])
            self.assertNotIn("permissionDecision", over_bytes["hookSpecificOutput"])
            self.assertIn("Large read advisory", over_bytes["hookSpecificOutput"]["additionalContext"])

            cum_unknown = handle_claude_hook(
                "PreToolUse",
                {
                    "tool_name": "Read",
                    "tool_input": {"file_path": "app.py", "limit": 40},
                    "usage": {"input_tokens": 190000},
                    "usage_scope": "cumulative",
                },
                worktree=wt,
            )
            self.assertTrue(cum_unknown["continue"])
            self.assertNotIn("permissionDecision", cum_unknown["hookSpecificOutput"])
            self.assertEqual(cum_unknown["usage"]["confidence"], "unknown")
            self.assertEqual(cum_unknown["advisory"]["gate"]["action"], "unknown")
            self.assertNotIn("additionalContext", cum_unknown["hookSpecificOutput"])

            high_usage = handle_claude_hook(
                "PreToolUse",
                {
                    "tool_name": "Read",
                    "tool_input": {"file_path": "app.py", "limit": 10},
                    "usage": {"input_tokens": 125000, "cache_read_input_tokens": 0},
                    "usage_scope": "single_turn",
                },
                worktree=wt,
            )
            self.assertTrue(high_usage["continue"])
            self.assertNotIn("permissionDecision", high_usage["hookSpecificOutput"])
            self.assertEqual(high_usage["advisory"]["gate"]["action"], "hard_stop")
            self.assertIn("Context gate advisory", high_usage["hookSpecificOutput"]["additionalContext"])

    def test_claude_stop_loop_guard_and_normal_stop(self) -> None:
        guarded = handle_claude_hook("Stop", {"stop_hook_active": True, "estimated_tokens": 130000})
        self.assertTrue(guarded["continue"])
        self.assertTrue(guarded["stop_hook_active"])
        self.assertEqual(guarded["action"], "noop")
        self.assertFalse(guarded["blocked"])
        self.assertEqual(guarded["reason"], "stop_hook_active_loop_guard")

        normal = handle_claude_hook("Stop", {"stop_hook_active": False})
        self.assertTrue(normal["continue"])
        self.assertFalse(normal["stop_hook_active"])
        self.assertEqual(normal["action"], "allow")
        self.assertFalse(normal["blocked"])
        self.assertNotIn("systemMessage", normal)

        advised = handle_claude_hook(
            "Stop",
            {
                "stop_hook_active": False,
                "usage": {"input_tokens": 105000, "cache_read_input_tokens": 0},
                "usage_scope": "single_turn",
            },
        )
        self.assertTrue(advised["continue"])
        self.assertFalse(advised["blocked"])
        self.assertEqual(advised["action"], "allow")
        self.assertIn("Context gate advisory", advised["systemMessage"])

    def test_gemini_before_tool_and_after_agent_boundaries(self) -> None:
        before_adv = handle_gemini_hook(
            "BeforeTool",
            {
                "toolName": "read_file",
                "toolInput": {"limit": 650},
                "estimated_tokens": 105000,
            },
        )
        self.assertEqual(before_adv["decision"], "allow")
        self.assertEqual(before_adv["hookSpecificOutput"]["hookEventName"], "BeforeTool")
        ctx = before_adv["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Large read advisory", ctx)
        self.assertIn("Context gate advisory", ctx)

        before_small = handle_gemini_hook(
            "BeforeTool",
            {"toolName": "read_file", "toolInput": {"limit": 20}},
        )
        self.assertEqual(before_small["decision"], "allow")
        self.assertNotIn("additionalContext", before_small["hookSpecificOutput"])

        after = handle_gemini_hook("AfterAgent", {"estimated_tokens": 110000, "stepIdx": 5})
        self.assertEqual(after["decision"], "allow")
        self.assertEqual(after["hook_event"], "AfterAgent")
        self.assertEqual(after["lifecycle_boundary"], "final_model_response")
        self.assertFalse(after["is_process_exit"])
        self.assertFalse(after["auto_relay_triggered"])
        self.assertEqual(len(after["advisory"]["warnings"]), 1)

    def test_t1_cli_subprocess_strict_json_and_zero_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "target_repo"
            wt.mkdir()
            _init_git_repo(wt)
            (wt / "big_data.txt").write_bytes(b"line\n" * 12000)
            before_tree = _snapshot_tree(wt)

            clean_env = dict(os.environ)
            clean_env.pop("PYTHONPATH", None)
            clean_env["PYTHONDONTWRITEBYTECODE"] = "1"
            t1_script = REPO_ROOT / "adapters" / "universal" / "t1_hooks.py"

            p_claude = subprocess.run(
                [PY_EXE, "-B", str(t1_script), "--host", "claude", "--event", "PreToolUse", "--worktree", str(wt)],
                input=json.dumps({"tool_name": "Read", "tool_input": {"file_path": "big_data.txt"}}),
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_claude.returncode, 0, p_claude.stderr)
            self.assertEqual(p_claude.stderr, "")
            claude_out = json.loads(p_claude.stdout)
            self.assertTrue(claude_out["continue"])
            self.assertNotIn("permissionDecision", claude_out["hookSpecificOutput"])
            self.assertIn("Large read advisory", claude_out["hookSpecificOutput"]["additionalContext"])

            p_gemini = subprocess.run(
                [PY_EXE, "-B", str(t1_script), "--host", "gemini", "--event", "AfterAgent", "--worktree", str(wt)],
                input=json.dumps({"stepIdx": 4}),
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_gemini.returncode, 0, p_gemini.stderr)
            self.assertEqual(p_gemini.stderr, "")
            gemini_out = json.loads(p_gemini.stdout)
            self.assertEqual(gemini_out["decision"], "allow")
            self.assertEqual(gemini_out["lifecycle_boundary"], "final_model_response")
            self.assertFalse(gemini_out["is_process_exit"])
            self.assertFalse(gemini_out["auto_relay_triggered"])
            self.assertEqual(_snapshot_tree(wt), before_tree)



class T2LoopContractTests(unittest.TestCase):
    def test_build_runner_command_templates_and_no_shell_splitting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "repo"
            wt.mkdir()
            nasty_prompt = "Check app.py; rm -rf / && $(whoami) | cat"
            self.assertEqual(
                build_runner_command("claude", wt, nasty_prompt),
                ["claude", "-p", "--output-format", "stream-json", "--verbose", nasty_prompt],
            )
            self.assertEqual(
                build_runner_command("gemini", wt, nasty_prompt),
                ["gemini", "-p", nasty_prompt, "--output-format", "stream-json"],
            )
            self.assertEqual(
                build_runner_command("codex", wt, nasty_prompt),
                ["codex", "exec", "-C", str(wt.resolve()), nasty_prompt],
            )
            with self.assertRaises(ValidationError) as exc:
                build_runner_command("bash", wt, "echo hi")
            self.assertEqual(exc.exception.code, "UNSUPPORTED_RUNNER")

    def test_t2_fail_closed_unauthorized_and_cli_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            before_tree = _snapshot_tree(wt)
            store = BatonStore(state_dir=state_dir)

            with self.assertRaises(LeaseConflictError) as exc1:
                run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="Run step",
                    allow_headless_exec=False,
                )
            self.assertEqual(exc1.exception.code, "HEADLESS_EXEC_NOT_AUTHORIZED")

            with self.assertRaises(LeaseConflictError) as exc2:
                run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="Run step",
                    allow_headless_exec=False,
                    authorized_runners={"gemini"},
                )
            self.assertEqual(exc2.exception.code, "HEADLESS_EXEC_NOT_AUTHORIZED")

            t2_script = REPO_ROOT / "adapters" / "universal" / "t2_loop.py"
            unauth = subprocess.run(
                [
                    PY_EXE,
                    "-B",
                    str(t2_script),
                    "--worktree",
                    str(wt),
                    "--state-dir",
                    str(state_dir),
                    "--runner",
                    "claude",
                    "--prompt",
                    "Run step",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(unauth.returncode, EXIT_LEASE_CONFLICT, unauth.stderr)
            self.assertEqual(json.loads(unauth.stdout)["error"]["code"], "HEADLESS_EXEC_NOT_AUTHORIZED")

            dry = subprocess.run(
                [
                    PY_EXE,
                    "-B",
                    str(t2_script),
                    "--worktree",
                    str(wt),
                    "--state-dir",
                    str(state_dir),
                    "--runner",
                    "codex",
                    "--prompt",
                    "Dry run check",
                    "--allow-headless-exec",
                    "--dry-run",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            dry_out = json.loads(dry.stdout)
            self.assertTrue(dry_out["ok"])
            self.assertTrue(dry_out["dry_run"])
            self.assertEqual(dry_out["planned_command"], ["codex", "exec", "-C", str(wt.resolve()), "Dry run check"])
            self.assertTrue(Path(dry_out["signal_path"]).resolve().is_relative_to(state_dir.resolve()))
            self.assertEqual(_snapshot_tree(wt), before_tree)

    def test_t2_single_baton_signal_isolation_and_zero_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            before_tree = _snapshot_tree(wt)
            store = BatonStore(state_dir=state_dir)

            def single_exec(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Execute single baton task",
                        "checkpoint": "Single baton completed without relay",
                        "artifacts": ["app.py"],
                        "next_actions": ["Review finished work in app.py"],
                    },
                    auto_relay=False,
                )
                write_handoff_ready_signal(
                    store.state_dir,
                    ctx["workspace_key"],
                    run_id=ctx["run_id"],
                    handoff_id=packed["handoff_id"],
                    cost_usd=0.15,
                )
                return RunnerOutcome(returncode=0, cost_usd=0.15)

            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Run single baton",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=single_exec,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["refused_restart"])
            self.assertEqual(res["stop_reason"], "auto_relay_disallowed")
            self.assertEqual(len(res["iterations"]), 1)
            sig_path = signal_file_path(store.state_dir, res["workspace_key"])
            self.assertTrue(sig_path.is_file())
            self.assertTrue(sig_path.resolve().is_relative_to(state_dir.resolve()))
            self.assertEqual(list(wt.rglob(".handoff_ready.json")), [])
            self.assertEqual(_snapshot_tree(wt), before_tree)

    def test_t2_multi_baton_continuation_with_subprocess_stub_and_terminal_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            state_dir = root / "state"
            wt.mkdir()
            _init_git_repo(wt)
            before_tree = _snapshot_tree(wt)
            store = BatonStore(state_dir=state_dir)
            ws_key = store.ensure_worktree(wt)
            init_plan(
                store,
                ws_key,
                goal="Deliver two-baton task cleanly",
                batons=[
                    {"id": "B1", "title": "Stage 1", "exit_gate": "Stage 1 complete"},
                    {"id": "B2", "title": "Stage 2", "exit_gate": "Stage 2 complete"},
                ],
            )

            stub_py = root / "stub_runner.py"
            stub_py.write_text(
                "\n".join(
                    [
                        "import json, sys",
                        "from pathlib import Path",
                        "cfg = json.loads(sys.argv[1])",
                        "sys.path.insert(0, cfg['repo_root'])",
                        "sys.path.insert(0, cfg['src_dir'])",
                        "from adapters.universal.t2_loop import write_handoff_ready_signal",
                        "from baton_core.snapshot import pack_handoff, resume_handoff",
                        "from baton_core.storage import BatonStore",
                        "st = BatonStore(state_dir=Path(cfg['state_dir']))",
                        "wt_p = Path(cfg['worktree'])",
                        "if cfg['handoff_id']:",
                        "    resume_handoff(st, wt_p, handoff_id=cfg['handoff_id'])",
                        "packed = pack_handoff(",
                        "    st, wt_p,",
                        "    {",
                        "        'goal': 'Deliver two-baton task cleanly',",
                        "        'checkpoint': f\"Completed baton {cfg['baton_done']}\",",
                        "        'artifacts': ['app.py'],",
                        "        'next_actions': ['Continue to next baton or finalize'],",
                        "    },",
                        "    auto_relay=True,",
                        "    baton_done=cfg['baton_done'],",
                        ")",
                        "write_handoff_ready_signal(",
                        "    st.state_dir, cfg['workspace_key'],",
                        "    run_id=cfg['run_id'], handoff_id=packed['handoff_id'], cost_usd=cfg['cost'],",
                        ")",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            sleeps: list[float] = []
            seen_prompts: list[str] = []
            now_val = [1000.0]

            def fake_clock() -> float:
                now_val[0] += 0.25
                return now_val[0]

            def subproc_stub_exec(cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                self.assertEqual(cmd[0:5], ["claude", "-p", "--output-format", "stream-json", "--verbose"])
                prompt_val = ctx.get("stdin_text") if ctx.get("stdin_text") is not None else cmd[-1]
                seen_prompts.append(str(prompt_val))
                hop = int(ctx["hop"])
                cfg = {
                    "repo_root": str(REPO_ROOT),
                    "src_dir": str(SRC_DIR),
                    "state_dir": str(state_dir),
                    "worktree": str(target_wt),
                    "workspace_key": ctx["workspace_key"],
                    "run_id": ctx["run_id"],
                    "handoff_id": ctx["handoff_id"],
                    "baton_done": f"B{hop}",
                    "cost": 0.25 if hop == 1 else 0.35,
                }
                proc = subprocess.run(
                    [PY_EXE, "-B", str(stub_py), json.dumps(cfg)],
                    cwd=str(target_wt),
                    shell=False,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                return RunnerOutcome(returncode=proc.returncode, cost_usd=cfg["cost"], stdout=proc.stdout, stderr=proc.stderr)

            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Start B1",
                allow_headless_exec=True,
                max_batons=4,
                max_cost_usd=5.0,
                cooldown_seconds=1.5,
                runner_executor=subproc_stub_exec,
                clock=fake_clock,
                sleep_fn=sleeps.append,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["refused_restart"])
            self.assertEqual(res["stop_reason"], "auto_relay_disallowed")
            self.assertEqual(len(res["iterations"]), 2)
            self.assertIsNone(res["iterations"][0]["handoff_id"])
            h1 = res["iterations"][1]["handoff_id"]
            self.assertIsNotNone(h1)
            self.assertTrue(str(res["iterations"][1]["creation_tag"]).startswith(f"baton-relay:{h1}:"))
            self.assertTrue(res["iterations"][1]["stdin_used"])
            self.assertEqual(res["iterations"][1]["command"], ["claude", "-p", "--output-format", "stream-json", "--verbose"])
            self.assertIn(h1, seen_prompts[1])
            self.assertEqual(res["total_cost_usd"], 0.6)
            self.assertEqual(len(sleeps), 1)
            self.assertGreater(sleeps[0], 0.0)
            self.assertEqual(_snapshot_tree(wt), before_tree)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)
            init_plan(
                store,
                ws_key,
                goal="Review pause test",
                batons=[
                    {"id": "B1", "title": "Stage 1", "exit_gate": "Ready for review"},
                    {"id": "B2", "title": "Stage 2", "exit_gate": "Done"},
                ],
            )

            def review_exec(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Review pause test",
                        "checkpoint": "B1 awaiting review",
                        "artifacts": ["app.py"],
                        "next_actions": ["Await human signoff before continuing"],
                    },
                    auto_relay=True,
                    baton_done="B1",
                    awaiting_review=True,
                )
                write_handoff_ready_signal(
                    store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                )
                return RunnerOutcome(returncode=0, cost_usd=0.1)

            rev_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="gemini",
                initial_prompt="Run review check",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=review_exec,
            )
            self.assertTrue(rev_res["ok"])
            self.assertFalse(rev_res["refused_restart"])
            self.assertEqual(rev_res["stop_reason"], "terminal_awaiting_review")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            def endless_exec(_cmd: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                if ctx["handoff_id"]:
                    resume_handoff(store, target_wt, handoff_id=ctx["handoff_id"])
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Enforce max_batons cap",
                        "checkpoint": f"Hop {ctx['hop']} packed",
                        "artifacts": ["app.py"],
                        "next_actions": ["Run next baton step"],
                    },
                    auto_relay=True,
                )
                write_handoff_ready_signal(
                    store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                )
                return RunnerOutcome(returncode=0, cost_usd=0.1)

            cap_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Loop until cap",
                allow_headless_exec=True,
                max_batons=2,
                cooldown_seconds=0.0,
                runner_executor=endless_exec,
            )
            self.assertTrue(cap_res["ok"])
            self.assertFalse(cap_res["refused_restart"])
            self.assertEqual(cap_res["stop_reason"], "max_batons_reached")
            self.assertEqual(len(cap_res["iterations"]), 2)

    def test_t2_stop_guards_missing_duplicate_nonzero_budget_and_mutex(self) -> None:
        # 1) Missing signal
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="No signal",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=lambda _c, _w, _ctx: RunnerOutcome(returncode=0),
            )
            self.assertFalse(res["ok"])
            self.assertTrue(res["refused_restart"])
            self.assertEqual(res["stop_reason"], "missing_signal")

        # 2) Duplicate signal (replayed seen signal_id) and already-claimed handoff_id
        for fresh_sig_id, expected_reason in ((False, "duplicate_signal"), (True, "handoff_not_ready")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                wt = root / "wt"
                wt.mkdir()
                _init_git_repo(wt)
                store = BatonStore(state_dir=root / "state")
                held_hid: list[str] = []

                def dup_exec(_c: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                    if ctx["hop"] == 1:
                        packed = pack_handoff(
                            store,
                            target_wt,
                            {
                                "goal": "Duplicate signal guard",
                                "checkpoint": "Hop 1 packed",
                                "artifacts": ["app.py"],
                                "next_actions": ["Claim handoff in hop 2"],
                            },
                            auto_relay=True,
                        )
                        held_hid.append(packed["handoff_id"])
                        write_handoff_ready_signal(
                            store.state_dir,
                            ctx["workspace_key"],
                            run_id=ctx["run_id"],
                            handoff_id=packed["handoff_id"],
                            signal_id="sig_fixed_1",
                        )
                    else:
                        self.assertFalse(Path(ctx["signal_path"]).exists())
                        resume_handoff(store, target_wt, handoff_id=ctx["handoff_id"])
                        write_handoff_ready_signal(
                            store.state_dir,
                            ctx["workspace_key"],
                            run_id=ctx["run_id"],
                            handoff_id=held_hid[0],
                            signal_id="sig_fixed_2" if fresh_sig_id else "sig_fixed_1",
                        )
                    return RunnerOutcome(returncode=0, cost_usd=0.05)

                dup_res = run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="Dup check",
                    allow_headless_exec=True,
                    cooldown_seconds=0.0,
                    runner_executor=dup_exec,
                )
                self.assertFalse(dup_res["ok"])
                self.assertTrue(dup_res["refused_restart"])
                self.assertEqual(dup_res["stop_reason"], expected_reason)
                self.assertEqual(len(dup_res["iterations"]), 2)

        # 3) Non-zero runner exit
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            def fail_exec(_c: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Non-zero guard",
                        "checkpoint": "Runner failed after pack",
                        "artifacts": ["app.py"],
                        "next_actions": ["Inspect failure"],
                    },
                    auto_relay=True,
                )
                write_handoff_ready_signal(
                    store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                )
                return RunnerOutcome(returncode=2, cost_usd=0.1)

            fail_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Fail exit",
                allow_headless_exec=True,
                cooldown_seconds=0.0,
                runner_executor=fail_exec,
            )
            self.assertFalse(fail_res["ok"])
            self.assertTrue(fail_res["refused_restart"])
            self.assertEqual(fail_res["stop_reason"], "non_zero_exit")

        # 4) Budget exceeded
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")

            def budget_exec(_c: list[str], target_wt: Path, ctx: dict[str, Any]) -> RunnerOutcome:
                if ctx["handoff_id"]:
                    resume_handoff(store, target_wt, handoff_id=ctx["handoff_id"])
                packed = pack_handoff(
                    store,
                    target_wt,
                    {
                        "goal": "Budget ceiling test",
                        "checkpoint": f"Hop {ctx['hop']} done",
                        "artifacts": ["app.py"],
                        "next_actions": ["Stop if budget exceeded"],
                    },
                    auto_relay=True,
                )
                write_handoff_ready_signal(
                    store.state_dir, ctx["workspace_key"], run_id=ctx["run_id"], handoff_id=packed["handoff_id"]
                )
                return RunnerOutcome(returncode=0, cost_usd=0.6 if ctx["hop"] == 1 else 0.5)

            bud_res = run_t2_loop(
                store=store,
                worktree=wt,
                runner="claude",
                initial_prompt="Budget check",
                allow_headless_exec=True,
                max_batons=5,
                max_cost_usd=1.0,
                cooldown_seconds=0.0,
                runner_executor=budget_exec,
            )
            self.assertFalse(bud_res["ok"])
            self.assertTrue(bud_res["refused_restart"])
            self.assertEqual(bud_res["stop_reason"], "budget_exceeded")
            self.assertEqual(bud_res["total_cost_usd"], 1.1)
            self.assertEqual(len(bud_res["iterations"]), 2)

        # 5) Native driver mutex
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)
            store.bind_session_driver(
                workspace_key=ws_key,
                host_namespace="antigravity",
                host_profile="default",
                host_session_id="native_sess",
                enabled_drivers=["native", "t1", "t2"],
                requested_driver="native",
            )
            with self.assertRaises(LeaseConflictError) as mutex:
                run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="Should fail mutex",
                    allow_headless_exec=True,
                )
            self.assertEqual(mutex.exception.code, "WORKTREE_DRIVER_MUTEX")


if __name__ == "__main__":
    unittest.main()
