# Host Adapters & Capability Matrix

Baton Relay separates host integration into three progressive tiers so repositories stay clean and untrusted environments never receive accidental auto-restarts.

## Capability Matrix

| Host / Client | T0 (Manual CLI) | T1 (Lifecycle Hook Advisor) | T2 (Outer Headless Runner) | Notes |
| --- | --- | --- | --- | --- |
| **Claude Code** | Supported | Supported (`PreToolUse`, `Stop`) | Supported (`["claude", "-p", <prompt>]`) | `Stop` honors `stop_hook_active` to prevent hook loops; never blocks |
| **Gemini CLI** | Supported | Supported (`BeforeTool`, `AfterAgent`) | Supported (`["gemini", "-p", <prompt>]`) | `AfterAgent` marks `final_model_response` (`is_process_exit: false`) |
| **Codex CLI** | Supported | Version-dependent (pending verification) | Supported (`["codex", "exec", "-C", <worktree>, <prompt>]`) | Use T0 or T2 until local hook version contract is verified |
| **Cursor** | Supported | Unverified | Unverified | Use T0 CLI (`scripts/baton.py` / `baton.pyz`) |
| **OpenCode** | Supported | Unverified | Unverified | Use T0 CLI (`scripts/baton.py` / `baton.pyz`) |
| **Cline** | Supported | Unverified | Unverified | Use T0 CLI (`scripts/baton.py` / `baton.pyz`) |

## T1 Non-Invasive Hook Integration

T1 adapters (`adapters/universal/t1_hooks.py`) read JSON on stdin, write strict hook JSON on stdout, and log diagnostics only to stderr:

- **Claude Code snippet**: `adapters/universal/claude_settings_snippet.json`
  - `PreToolUse`: emits non-blocking `additionalContext` read-size warnings for un-sliced reads `> 48 KiB` or `> 500` lines, plus soft lookahead warnings when context telemetry is provided.
  - `Stop`: strictly checks `stop_hook_active == True` and returns immediately without blocking.
- **Gemini CLI snippet**: `adapters/universal/gemini_settings_snippet.json`
  - `BeforeTool`: emits non-blocking read-size or context lookahead advice.
  - `AfterAgent`: distinguishes final model response (`lifecycle_boundary: "final_model_response"`, `is_process_exit: false`, `auto_relay_triggered: false`) from process exit.

Usage events with missing or cumulative-only tokens normalize to `confidence: "unknown"` and never trigger hard-kill decisions.

## T2 Headless Loop Runner

`adapters/universal/t2_loop.py` is an explicit outer coordinator (`--allow-headless-exec` required) that uses fixed argument templates (`shell=False`) and never executes arbitrary commands from snapshot payloads:

```bash
python3 -B adapters/universal/t2_loop.py \
  --worktree . \
  --runner claude \
  --prompt "Complete the refactor and pack a baton snapshot when ready." \
  --allow-headless-exec \
  --max-batons 4 \
  --max-cost-usd 2.00 \
  --cooldown-seconds 5
```

All T2 signals live strictly inside `<state_dir>/signals/<workspace_key>/.handoff_ready.json`, never in the target repository. Any non-zero exit, user cancellation, missing/duplicate signal, budget overrun, baton cap, `auto_relay_allowed == false`, or concurrent `native` driver ownership stops automatic restarts immediately.

## Same-Machine Dual-Install Deduplication

When running multiple coding agents or plugin managers on the same workstation, avoid duplicate skill discovery or conflicting automation drivers:

1. **Skill registration deduplication**:
   - If installed via Claude plugin marketplace (`.claude-plugin/marketplace.json`), do not copy a duplicate `skills/baton-relay` folder into `~/.claude/skills/baton-relay` or `<repo>/.claude/skills/baton-relay`.
   - If installed manually per host, exclude duplicate host directories or disable one skill registration in the host settings so only a single `baton-relay` skill entry is active per host.
2. **Driver exclusivity**:
   - Never run a `native` host auto-relay integration and `t2_loop.py` concurrently against the same Git worktree. `BatonStore` enforces `WORKTREE_DRIVER_MUTEX` (`exit 5`) per canonical worktree path.
3. **Single `SKILL.md` rule**:
   - Keep only `skills/baton-relay/SKILL.md` inside this repository tree; never copy sample `SKILL.md` files into tests or temporary worktrees.
