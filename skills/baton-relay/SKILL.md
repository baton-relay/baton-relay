---
name: baton-relay
description: Deterministic session handoff and context checkpointing for coding agents. Use when saving coding checkpoints before context window growth, executing phase-boundary fresh-window handoffs, resuming work by handoff ID, verifying workspace Git baseline and full SHA-256 artifact digests, or running guarded multi-baton continuation without repository pollution.
---

# Baton Relay

Baton Relay coordinates multi-turn coding continuity across context-window boundaries using immutable, size-bounded Markdown snapshots (`<= 4096 B`), full SHA-256 artifact digests, Git baseline drift checks, and user-local SQLite leases. All coordination artifacts stay strictly outside target repositories under a user-local state directory (`BATON_STATE_DIR` or `PLUGIN_DATA`).

## Entrypoints

Both the skill plaintext tree and the deterministic release bundle expose the exact same CLI commands and stable exit codes (`0..7`):

```bash
# Source / skill plaintext entrypoint
python3 -B scripts/baton.py --json version

# Release zipapp bundle entrypoint
python3 -B scripts/baton.pyz --json version
```

If running from the repository root rather than the installed skill directory, invoke `python3 -B skills/baton-relay/scripts/baton.py` or `python3 -B dist/baton.pyz` (built via `python3 -B scripts/build_pyz.py`).

## Quick Verification Demo

Run the self-contained fixed-HEAD tamper guard demo in an isolated temporary Git repository (zero changes to your current repository):

```bash
python3 -B scripts/baton.py demo
```

The demo packs a canonical snapshot with a tracked file digest and `file#L1-L10` focus slice, mutates that tracked file without moving Git `HEAD`, verifies `resume` blocks with `ARTIFACT_DRIFT` (`exit 4`) while keeping the handoff `ready`, restores exact bytes, claims atomically once (`in_progress`), and rejects a duplicate claim (`ALREADY_CLAIMED`, `exit 7`).

## Core Workflow

### 1. Plan Multi-Baton Stages (Optional)

Define phase-boundary batons so terminal states override automatic relay requests:

```bash
python3 -B scripts/baton.py --worktree . --json plan init --input-json '{
  "goal": "Implement module migration safely",
  "batons": [
    {"id": "B1", "title": "Core encoder", "exit_gate": "Unit tests green"},
    {"id": "B2", "title": "Integration check", "exit_gate": "Contract tests green"}
  ]
}'
python3 -B scripts/baton.py --worktree . --json plan show
```

### 2. Pack an Immutable Checkpoint Snapshot

Pack a six-section `<= 4096 B` snapshot and `<= 16 KiB` manifest before closing or rotating a session:

```bash
python3 -B scripts/baton.py --worktree . --json pack --input-json '{
  "goal": "Complete storage adapter refactoring",
  "checkpoint": "Updated validator helpers and verified baseline unit tests",
  "decisions": ["Keep schema backward compatible across relay steps"],
  "artifacts": ["src/validator.py"],
  "open_issues": ["Add edge case test for empty payload"],
  "next_actions": ["Run contract suite and verify output digests"],
  "focus": "src/validator.py#L1-L40"
}'
```

Use `--baton-done <id>` to advance a plan, or `--awaiting-review` / `--terminal-state <complete|awaiting_review|cancelled>` to enforce human review stops (`auto_relay_allowed: false`).

### 3. Inspect or Atomically Claim on Resume

Preview without claiming (`--inspect`), or atomically claim the single `ready` snapshot (or pass `--id <handoff_id>` when multiple ready snapshots exist):

```bash
python3 -B scripts/baton.py --worktree . --json resume --inspect --id <handoff_id>
python3 -B scripts/baton.py --worktree . --json resume --id <handoff_id> --claimer-id session_2
```

By default, both `GIT_HEAD_DRIFT` and `GIT_WORKTREE_DRIFT` block claim (`exit 4`). Pass `--allow-worktree-drift` only when unstaged edits between `pack` and `resume` are intentional and tracked artifacts remain intact or updated cleanly.

### 4. Evaluate Context Lookahead Gate

Check bounded JSONL tail usage with explicit cache and scope semantics:

```bash
python3 -B scripts/baton.py --json gate \
  --log-file usage.jsonl \
  --cache-semantics included_in_input \
  --usage-scope single_turn
```

Unknown token semantics return `action: "unknown"` and never trigger hard-kill decisions.

## Automation Tiers (T0 / T1 / T2)

- **T0 (Manual CLI)**: Explicit `plan`, `pack`, `resume`, and `gate` commands in any terminal or host.
- **T1 (Hook Advisory)**: Non-blocking lifecycle hooks (`adapters/universal/t1_hooks.py`) normalize usage metrics and emit soft read-size or context-horizon advisories without touching target repositories.
- **T2 (Headless Loop Runner)**: Explicit external CLI coordinator (`python3 -B adapters/universal/t2_loop.py --runner <claude|gemini|codex> --allow-headless-exec ...`) with fixed argument templates, worktree mutex against `native` drivers, state-dir `.handoff_ready.json` deduplication, budget/baton caps, and cooldown guards.

## Security & Hygiene Boundary

- Baton Relay **verifies digests, renders fenced payloads, and claims handoffs atomically**; it never implicitly executes instructions contained inside snapshot text.
- Snapshot payloads and `--focus` slices are sanitized (ANSI escapes and Unicode bidirectional controls stripped) and wrapped in a fresh 128-bit random fence (`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`) on every render.
- Target repositories remain completely clean: SQLite state, snapshots, plans, and T2 signals live exclusively in the user-local state directory.

## Dual-Install Deduplication

If this repository is installed both via a plugin marketplace (`.claude-plugin`) and as a standalone skill directory (`~/.claude/skills/baton-relay` or `.gemini/skills/baton-relay`), keep only **one** active registration to avoid duplicate skill triggers:

1. Remove or disable the duplicate standalone skill folder when using the plugin marketplace install, **or** disable the plugin registration if managing skills manually.
2. Never run a `native` host automation loop and the T2 outer runner concurrently on the same Git worktree; the four-domain store rejects concurrent ownership with `WORKTREE_DRIVER_MUTEX` (`exit 5`).

## Further Reference

- Protocol contract, schemas, fencing, four-domain leases, and exit codes: [PROTOCOL.md](references/PROTOCOL.md)
- Host compatibility matrix (T0/T1/T2) and hook setup snippets: [HOST_ADAPTERS.md](references/HOST_ADAPTERS.md)
