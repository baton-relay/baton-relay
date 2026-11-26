# Baton Relay Architecture

This document describes the single-core design, dual-mode packaging, four-domain coordination store, Antigravity native integration, and progressive universal host adapters.

## 1. Repository Layout and Single-Core Invariant

Baton Relay maintains one zero-dependency Python 3.10+ standard-library core (`src/baton_core/`) that powers every distribution artifact:

```text
baton-relay/
  src/baton_core/                     # Sole hand-edited core source (13 stdlib modules)
  skills/baton-relay/
    SKILL.md                          # Single discoverable Agent Skill definition
    scripts/baton.py                  # Plaintext CLI entrypoint for source checkouts
    scripts/baton_core/               # CI-verified byte-identical mirror of src/baton_core/
    references/                       # PROTOCOL.md and HOST_ADAPTERS.md
  adapters/
    antigravity/                      # Official Connect HTTP+JSON RPC + 5 lifecycle hooks
    universal/                        # T1 non-blocking hook advisor + T2 headless loop runner
  scripts/
    sync_skill_tree.py                # Mirrors src/baton_core/ -> skills/baton-relay/scripts/baton_core/
    build_pyz.py                      # Deterministic stdlib zipapp builder & --verify checker
    build_dist.py                     # Deterministic dual-suite packager & SHA256SUMS generator
    leak_sentinel.py                  # Release hygiene scanner (tree, Git history, tags, zips)
  bench/                              # Paired 4-arm + 3-ablation synthetic SWE benchmark suite
  tests/contract/                     # Contract, isolation, fault-injection, and packaging tests
```

```mermaid
flowchart TB
  Core["src/baton_core/ (13 stdlib modules)"]
  Sync["scripts/sync_skill_tree.py (--check)"]
  SkillMirror["skills/baton-relay/scripts/baton_core/"]
  PyzBuilder["scripts/build_pyz.py (deterministic baton.pyz)"]
  DistBuilder["scripts/build_dist.py (SHA256SUMS + zip hygiene)"]
  AgAdapter["adapters/antigravity/ (5 hooks + Connect RPC)"]
  UniAdapter["adapters/universal/ (T1 t1_hooks + T2 t2_loop)"]
  AgBundle["dist/antigravity-plugin.zip (native plugin)"]
  UniBundle["dist/universal-skill/baton-relay.zip (universal skill)"]
  Hosts["Target Hosts (Antigravity, Claude Code, Gemini CLI, Codex CLI)"]

  Core --> Sync --> SkillMirror
  Core --> PyzBuilder --> DistBuilder
  AgAdapter --> DistBuilder
  UniAdapter --> DistBuilder
  DistBuilder --> AgBundle --> Hosts
  DistBuilder --> UniBundle --> Hosts
```

### Git Plaintext vs. Release Zipapp Split

- **Git source tree**: Stores zero `.pyz` binaries. `scripts/sync_skill_tree.py --check` enforces exact relative-path and byte parity between `src/baton_core/` and `skills/baton-relay/scripts/baton_core/`, preventing broken symlinks during subdirectory extraction (`npx skills add`) and eliminating opaque binary blobs in source review.
- **GitHub Release archives**: `scripts/build_pyz.py` constructs `dist/baton.pyz` from an explicit source whitelist with LF normalization, lexicographical member sorting, fixed ZIP timestamp (`1980-01-01 00:00:00`), fixed permissions, `ZIP_STORED`, and zero `.pyc` bytecode. `scripts/build_dist.py` embeds that byte-identical `baton.pyz` into both `dist/antigravity-plugin.zip` (`skills/baton-relay/scripts/baton.pyz`) and `dist/universal-skill/baton-relay.zip` (`baton-relay/scripts/baton.pyz`), with no duplicate source tree inside either archive.

## 2. Canonical Snapshot, Manifest, and Streaming Focus

Every `pack` call produces two immutable files in `<state_dir>/snapshots/<workspace_key>/`:

1. **Snapshot (`<handoff_id>.md`, hard cap `4096` UTF-8 bytes)**: Six sections in fixed order (`Goal and checkpoint`, `Decisions`, `Artifacts`, `Open issues`, `Next actions`, `Provenance`). Deterministic trimming drops lower-priority tails (`open_issues` -> `decisions` -> `next_actions[1..]` -> `provenance[1..]` -> `checkpoint` -> `goal` -> trailing `artifacts`) while preserving two non-negotiable invariants:
   - `next_actions[0]` is substantive and never replaced with placeholders.
   - Full 64-hex SHA-256 digests are never truncated.
2. **Manifest (`<handoff_id>.manifest.json`, hard cap `16384` bytes, `baton-manifest/v1`)**: Stores canonical Git baseline (`head_oid`, `branch`, `dirty`, `status_entries`), up to 16 artifact records (`rel_path`, full `sha256`, `bytes`, `scope`), optional `--focus` metadata (`slice_sha256`), plan/terminal flags (`auto_relay_allowed`), and render stats.

`--focus <rel_path>#L<start>-L<end>` streams line-by-line within `worktree_root` (rejecting path escape and out-of-root symlinks) under bounded caps (`<= 60` lines, `<= 2 MiB` scanned, `<= 4 KiB` per line), hashing the exact slice so `resume` re-verifies line content before rendering.

## 3. Four-Domain Coordination and Mutex Architecture

All mutable coordination state resides in `<state_dir>/baton_state.sqlite3` (WAL mode, busy timeout, short write transactions):

| Domain | Tables | Invariant & Failure Degradation |
| --- | --- | --- |
| **Worktree** | `worktrees` | Maps canonical resolved worktree path 1:1 to random `workspace_key` (`ws_<24-hex>`). Globally blocks concurrent `native` and `t2` automation on the same worktree (`WORKTREE_DRIVER_MUTEX`, `exit 5`). |
| **Session** | `session_bindings` | Keyed by `(workspace_key, host_namespace, host_profile, host_session_id)`. Resolves driver priority (`native > t1 > t2`) from explicit trusted host configuration only; never preempts an in-flight dispatch. |
| **Lease** | `leases` | Short-transaction CAS lock with unique `owner_token`, monotonic `generation`, `expires_at`, and `last_seen_epoch`. Never holds a SQLite transaction across RPCs or child processes. Clock regression (`exit 5`) or expired pending dispatches (`UNKNOWN_EFFECT`, `exit 6`) fail closed to reconciliation. |
| **Handoff Effect** | `handoffs`, `dispatch_intents` | `claim_handoff_atomic` transitions `ready -> in_progress` exactly once (`BEGIN IMMEDIATE`, `exit 7` on duplicate). `reserve_dispatch_intent` persists an immutable `creation_tag` before any external conversation creation. |

```mermaid
flowchart LR
  Ready["handoffs: status = ready"]
  Lease["leases: CAS lock (owner_token, generation, expires_at)"]
  Intent["dispatch_intents: persist immutable creation_tag"]
  RPC["Loopback RPC: CreateConversation(creation_tag)"]
  Reconcile["Timeout / unknown: ListConversations(creation_tag)"]
  Claim["claim_handoff_atomic: BEGIN IMMEDIATE (ready -> in_progress)"]
  Dup["Duplicate resume: BLOCKED ALREADY_CLAIMED (exit 7)"]
  Halt["Fail closed: Halt for inspection (0 or >1 hits / clock regression)"]

  Ready --> Lease --> Intent --> RPC
  RPC -- "200 OK (1 match)" --> Claim
  RPC -- "Timeout or dropped response (unknown)" --> Reconcile
  Reconcile -- "Exact 1 match" --> Claim
  Reconcile -- "0 hits or >1 matches" --> Halt
  Lease -- "Mutex or clock regression (exit 5 / exit 6)" --> Halt
  Claim -- "Subsequent claim attempt" --> Dup
```

## 4. Antigravity Native Adapter (`adapters/antigravity/`)

The native adapter communicates exclusively via documented local Connect HTTP+JSON RPCs (`product.v1.ConversationService`) over `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN`:

- **Transport & Model Safety**: Enforces local loopback (`localhost`, `127.0.0.1`, `::1`), plain `http://`, proxy bypass, and no redirects. Requires explicit valid target model IDs or mapped aliases (`flash_lite`, `flash`, `pro`); missing or unmapped model names fail closed (`MODEL_MAPPING_MISSING`) rather than silently falling back.
- **Reconciliation**: Transport timeouts or dropped responses mark the dispatch intent `unknown`. Recovery paginates `ListConversations` (`parentConversationId: ""`, `includeArchived: true`) filtering by the immutable `creation_tag`; zero hits allow safe inspection, one hit binds deterministically, and multiple hits halt for human review.
- **Title Preservation**: Post-claim `UpdateConversation` patches only intended fields, checks for concurrent human title edits, and skips archiving unless explicitly configured.
- **Lifecycle Hooks (`hooks.json`)**:
  - `SessionStart`: Injects a single-use claim prompt only for tagged newly dispatched sessions; never duplicates delivery or elevates `--focus` slices into trusted instructions.
  - `PreToolUse`: Emits non-blocking warnings for large un-sliced reads (`> 48 KiB` or `> 500` lines).
  - `PreInvocation`: Emits deduplicated context-horizon lookahead advice.
  - `PostInvocation`: Records bounded telemetry observations.
  - `Stop`: Dispatches only for top-level idle sessions (`terminationReason == "NO_TOOL_CALL"`, `fullyIdle == true`, `continuationActive == false`, `auto_relay_allowed == true`) with strict timeout (`<= 2.0 s`), never blocking on remote ACK.

## 5. Universal Progressive Tiers (`adapters/universal/`)

- **T0 (CLI & Skill)**: Works in any agent or terminal via `scripts/baton.py` or `scripts/baton.pyz`.
- **T1 (`t1_hooks.py`)**: Translates host hook JSON (Claude Code `PreToolUse`/`Stop`, Gemini CLI `BeforeTool`/`AfterAgent`) into normalized `(value, unit, source, confidence)` metrics; emits non-blocking soft advisories and honors `stop_hook_active`.
- **T2 (`t2_loop.py`)**: Explicit outer headless runner (`--allow-headless-exec`) using fixed `shell=False` command templates (`claude -p`, `gemini -p`, `codex exec`), user-local `.handoff_ready.json` signals, baton/cost caps, cooldowns, and strict `WORKTREE_DRIVER_MUTEX` enforcement against native plugins.

## 6. Context Gate & Core Robustness Guarantees

`src/baton_core/context_gate.py` reads at most `256 KiB` from the JSONL tail (`<= 64 KiB`/line), requires explicit `cache_semantics` (`included_in_input` vs. `excluded_from_input`) and `usage_scope` (`single_turn` vs. `cumulative`), resets trend windows on drops `>= 10,000` tokens, evaluates unrounded lookahead `H = (soft_limit - current) / avg_growth <= 3.0`, aligns both `stepIdx` and legacy step keys, skips subagents (`parentConversationId` or `nesting_depth >= 1`), and degrades unknown metrics to `action: "unknown"` with zero false hard-kills.
