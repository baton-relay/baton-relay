<p align="center">
  <img src="assets/logo.svg" alt="Baton Relay" width="96" height="96">
</p>

# Baton Relay

Deterministic session handoff, SHA-256 artifact verification, and bounded context-horizon relay for Antigravity.

## Prerequisites

- **Antigravity** (`agy` CLI or Desktop)
- **Python 3.10 or newer** available via `BATON_PYTHON`, `python3`, `python`, or `py -3` on Windows
- **Git** available on `PATH` for baseline and worktree drift verification

## Included Components

- `plugin.json` & `hooks.json` — Plugin metadata and cross-platform lifecycle hook definitions (`SessionStart`, `PreToolUse`, `PreInvocation`, `PostInvocation`, `Stop`)
- `adapters/antigravity/` — Cross-platform hook launcher (`launch_hook.cmd`), hook runner (`run_hook.py`), event handlers (`hooks.py`), and Connect RPC client (`rpc_client.py`)
- `rules/AGENTS.md` — Untrusted-data fencing, external state isolation, and handoff lifecycle rules
- `skills/baton-relay/` — Skill definition (`SKILL.md`), operational rules (`AGENTS.md`), protocol and host references (`references/PROTOCOL.md`, `references/HOST_ADAPTERS.md`), and deterministic CLI zipapp (`scripts/baton.pyz`)

## Quick Example (`pack` & `resume`)

Pack a bounded checkpoint snapshot (`<= 4096 B`) before switching sessions, storing state outside the target repository:

```bash
python3 -B skills/baton-relay/scripts/baton.pyz --worktree . --json pack --input-json '{
  "goal": "Refactor storage adapter safely",
  "checkpoint": "Updated validator helpers and verified contract tests",
  "decisions": ["Preserve schema compatibility across relay turns"],
  "artifacts": ["src/validator.py"],
  "open_issues": ["Add edge-case coverage for empty input"],
  "next_actions": ["Run full contract suite and verify checksums"],
  "focus": "src/validator.py#L1-L40"
}'
```

Inspect or atomically claim the active `ready` handoff in a fresh session:

```bash
python3 -B skills/baton-relay/scripts/baton.pyz --worktree . --json resume --inspect --id <handoff_id>
python3 -B skills/baton-relay/scripts/baton.pyz --worktree . --json resume --id <handoff_id> --claimer-id session_2
```

## Automation Boundary

- **External State Only**: All snapshots, manifests, baton plans, and SQLite coordination databases live strictly outside the target repository under `PLUGIN_DATA` or `BATON_STATE_DIR`.
- **Passive Untrusted Fencing**: Resumed snapshot text and `--focus` slices are sanitized and wrapped in a fresh per-render 128-bit nonce fence (`<<<BEGIN_BATON_UNTRUSTED_DATA:...>>>`).
- **Guarded Auto-Relay**: Automatic session handoff on `Stop` requires an explicit idle non-error turn (`NO_TOOL_CALL`, `fullyIdle`, not `continuationActive`), explicit opt-in, and a non-terminal plan state. When host token telemetry is unavailable, trigger manual `pack` at a planned `exit_gate`, `12` top-level tool rounds, or `128 KiB` of delivered tool output.
- **Ambiguous Dispatch Recovery**: If an external session creation ends in an `unknown` state, reconcile the pending handoff before starting a new relay dispatch.

## Support & License

- Source repository & documentation: [https://github.com/baton-relay/baton-relay](https://github.com/baton-relay/baton-relay)
- Issue tracker: [https://github.com/baton-relay/baton-relay/issues](https://github.com/baton-relay/baton-relay/issues)
- Licensed under the [Apache License, Version 2.0](LICENSE) — see [NOTICE](NOTICE).
