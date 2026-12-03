# Baton Relay Architecture

This document describes the single-core design, dual-mode packaging, four-domain coordination store, Antigravity native integration, and progressive universal host adapters.

## 1. Repository Layout and Single-Core Invariant

Baton Relay maintains one zero-dependency Python 3.10+ standard-library core (`src/baton_core/`) that powers every distribution artifact:

```text
baton-relay/
  src/baton_core/                     # Sole hand-edited core source (14 stdlib modules, incl. gate_policy.py)
  skills/baton-relay/
    SKILL.md                          # Single discoverable Agent Skill definition
    scripts/baton.py                  # Plaintext CLI entrypoint for source checkouts
    scripts/baton_core/               # CI-verified byte-identical mirror of src/baton_core/
    references/                       # PROTOCOL.md and HOST_ADAPTERS.md
  adapters/
    antigravity/                      # Official Connect HTTP+JSON RPC, 5 hooks, launch_hook.cmd & PLUGIN_README.md
    universal/                        # T1 non-blocking hook advisor + T2 headless loop & hop watchdog
  scripts/
    sync_skill_tree.py                # Mirrors src/baton_core/ -> skills/baton-relay/scripts/baton_core/
    build_pyz.py                      # Deterministic stdlib zipapp builder & --verify checker
    build_dist.py                     # Deterministic dual-suite packager & SHA256SUMS generator
    validate_plugin.py                # Shared source/dist agy plugin validate wrapper (used by CI & install.py)
    install.py                        # Unified cross-host offline installer (--dry-run / --verify / --uninstall)
    leak_sentinel.py                  # Release hygiene scanner (tree, Git history, tags, zips)
  bench/                              # Paired 4-arm + 3-ablation synthetic SWE benchmark suite
  tests/contract/                     # Contract, isolation, fault-injection, and packaging tests
```

```mermaid
flowchart TB
  Core["src/baton_core/ (14 stdlib modules)"]
  Sync["scripts/sync_skill_tree.py (--check)"]
  SkillMirror["skills/baton-relay/scripts/baton_core/"]
  PyzBuilder["scripts/build_pyz.py (deterministic baton.pyz)"]
  DistBuilder["scripts/build_dist.py (SHA256SUMS + zip hygiene)"]
  AgAdapter["adapters/antigravity/ (5 hooks + Connect RPC)"]
  UniAdapter["adapters/universal/ (T1 t1_hooks + T2 t2_loop/t2_watchdog)"]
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
- **GitHub Release archives**: `scripts/build_pyz.py` constructs `dist/baton.pyz` from an explicit source whitelist with LF normalization, lexicographical member sorting, fixed ZIP timestamp (`1980-01-01 00:00:00`), fixed permissions, `ZIP_STORED`, and zero `.pyc` bytecode. `scripts/build_dist.py` embeds that byte-identical `baton.pyz` into both `dist/antigravity-plugin.zip` (`skills/baton-relay/scripts/baton.pyz`) and `dist/universal-skill/baton-relay.zip` (`baton-relay/scripts/baton.pyz`), maps `adapters/antigravity/PLUGIN_README.md` to package-root `README.md`, preserves `adapters/antigravity/launch_hook.cmd` as LF + `0o100755`, excludes repository-root `AGENTS.md` (keeping `rules/AGENTS.md` so the packaged plugin passes bare `agy plugin validate --strict --json`), and omits duplicate source trees inside either archive.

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

- **Cross-Platform Hook Bootstrap & Strict `protojson` Compliance**: All 5 entries in `hooks.json` invoke `./adapters/antigravity/launch_hook.cmd --event <Event>` (LF-only, `0o100755`, Batch/POSIX polyglot) which resolves a working Python `>= 3.10` (`BATON_PYTHON`, `python3`, `python`, or Windows `py -3`) before executing `adapters/antigravity/run_hook.py` (which strips leading UTF-8 BOMs from stdin). Every hook event strictly outputs only fields accepted by the `agy 1.5.21` `protojson` schema (no undeclared keys).
- **Transport, Model & Workspace Safety**: Enforces local loopback (`localhost`, `127.0.0.1`, `::1`), plain `http://`, proxy bypass, and no redirects. Requires explicit valid target model IDs or mapped aliases (`flash_lite`, `flash`, `pro`, or mapped `auto`); missing or unmapped model names fail closed (`MODEL_MAPPING_MISSING`) rather than silently falling back. Target workspaces are resolved against `cwd` and `workspacePaths[]`; ambiguous multi-root payloads skip auto-dispatch.
- **Reconciliation (`run_hook.py --reconcile <handoff_id>`)**: Transport timeouts or dropped responses after server commit (`commit_then_drop`) persist `unknown` on the dispatch intent, keep the pending handoff lease, and raise `UnknownEffectError` across SQLite DB reopens to prevent blind duplicate `CreateConversation` calls. Explicit CLI recovery (`python3 -B adapters/antigravity/run_hook.py --reconcile <handoff_id>`) paginates `ListConversations` (`parentConversationId: ""`, `includeArchived: true`) by immutable `creation_tag`: `0` hits -> `not_found`/`pending` (exit `1`), `1` top-level hit -> `reconciled`/`bound` (exit `0`), `>= 2` hits -> `ambiguous`/`pending` (exit `2`, halting for human review).
- **Title Preservation**: Post-claim `UpdateConversation` patches only intended fields, checks for concurrent human title edits, and skips archiving unless explicitly configured.
- **Lifecycle Hooks (`hooks.json`)**:
  - `SessionStart`: Relies on `CreateConversation.prompt` as the primary recovery pointer; only supplements a single-use claim prompt when target session identity and delivery status are verifiable, avoiding false redelivery when standard payloads omit custom fields, and never elevating `--focus` slices into trusted instructions.
  - `PreToolUse`: Parses official `toolCall.name` / `toolCall.args` (including capitalized `Path` on `read_file`, with legacy input fallback), enforces strict `> 500` lines or `> 48 KiB` boundaries (exact boundary allowed silently), and emits strict `protojson` `{"decision": "allow", "reason": ...}` non-blocking advisories.
  - `PreInvocation`: Resolves adaptive thresholds via `gate_policy.py` (defaulting to provisional `antigravity-1m`, `1M / 32K -> 75K / 100K / 120K`), preserves `confidence`, `cache_creation_tokens`, model, and sample identifiers across telemetry round-trips (downgrading legacy records lacking provenance to `unknown`), and emits `injectSteps[].systemMessage` separating model-facing instructions (inner `systemMessage`, live-verified on `agy 1.5.21`) from documented user-facing notices (empty `systemMessage` + `metadata.user_markdown`, accepted by strict `protojson` without leaking to the model; inline UI display is a documented host UI contract not emitted in headless `stream-json`).
  - `PostInvocation`: Records faithful `invocationNum` and `initialNumSteps` progress counts from standard stdin. On `agy 1.5.21`, standard `PostInvocation` payloads carry zero token telemetry fields, so numeric gating remains `unknown` (falling back to T0 structural thresholds unless verified extended telemetry is supplied).
  - `Stop`: Uses a strict allowlist (`terminationReason == "NO_TOOL_CALL"`, `fullyIdle == true`, `continuationActive == false`, empty `error`, verified non-terminal manifest, and explicit opt-in); all 9 documented `ExecutorTerminationReason` values (including `USER_CANCELED` and `MAX_TOKEN_BUDGET_EXCEEDED`) and default official payloads produce `0` conversations. Note that `0.05-2.0 s` is the **per-RPC transport timeout**, not an end-to-end `Stop` ceiling: synchronous `Stop` may chain `GetConversation` + `CreateConversation` plus up to `3 s` of SQLite lock wait (`busy_timeout`). Ambiguous `unknown` dispatch outcomes are surfaced to stderr/status artifacts for explicit `--reconcile` recovery rather than silently discarded or blindly retried.

## 5. Universal Progressive Tiers (`adapters/universal/`)

- **T0 (CLI & Structural Fallback)**: Works in any agent or terminal via `scripts/baton.py` or `scripts/baton.pyz`, persisting plans at `<state_dir>/plans/<workspace_key>.plan.json` and packing at `exit_gate` OR after `12` top-level tool rounds OR `128 KiB` of delivered tool output when token telemetry is unavailable.
- **T1 (`t1_hooks.py`)**: Translates host hook JSON into normalized `(value, unit, source, confidence)` metrics under `gate_policy.py` thresholds without altering target repositories:
  - **Claude Code**: Parses 3-part cache totals (`input_tokens + cached_tokens + cache_creation_tokens`) from nested `message.usage` and `context_window.current_usage`, samples bounded `256 KiB` tails of `transcript_path` for multi-point lookahead, demotes `transcript_bytes` / `char_count` to advisory (`unknown`), keeps `PreToolUse` permission-neutral (omits `permissionDecision: "allow"`), and honors `stop_hook_active` on `Stop`.
  - **Gemini CLI (Live-Verified `0.71.1`, `G1-G4` PASS)**: Captures request-level `promptTokenCount` (`cache_semantics="included_in_input"`) in `AfterModel` persisted to `<state_dir>`, injects model-visible `additionalContext` (large-read `> 48 KiB` and context-gate advisories) on `BeforeTool`, `AfterTool`, and `BeforeAgent` (`hook_stderr_error=false`), and retains a diagnostic-only `AfterAgent` handler (`model_visible_injection: false`).
  - **Codex CLI**: T1 hooks remain version-dependent/unverified; use T0 CLI or T2 outer loop.
- **T2 (`t2_loop.py` + `t2_watchdog.py`)**: Explicit outer headless runner (`--allow-headless-exec`) injecting `BATON_T2_RUN_ID` and `BATON_STATE_DIR` into fixed `shell=False` command templates (`claude -p`, `gemini -p`, `codex exec`, `dsh`), paired with `baton pack --emit-t2-signal` / `--t2-run-id` to atomically persist `<state_dir>/signals/<workspace_key>/.handoff_ready.json` (`baton-signal/v1`) and return `t2_signal_path` / `t2_signal_id` under baton/cost caps, cooldowns, and `WORKTREE_DRIVER_MUTEX`. Each hop runs in an isolated process group (`start_new_session=True` on POSIX; `CREATE_NEW_PROCESS_GROUP` on Windows) guarded in-process (zero daemons) by `HopWatchdog` (`WatchdogConfig`): wall-clock `--hop-timeout-seconds` (`stop_reason: "hop_timeout"`), stdout/stderr/telemetry liveness `--idle-timeout-seconds` (`"idle_timeout"`), and streaming `Q/I/C/M` watermark early-stop (`--watermark-early-stop off|hard_stop|soft_handoff`, `--watermark-grace-seconds`, `--gate-profile` / `Q/I/C/M` flags -> `"watermark_hard_stop"` / `"watermark_soft_handoff"`), terminating the full child/grandchild process tree (`--terminate-grace-seconds`, `SIGTERM -> SIGKILL` on POSIX or `taskkill /T` -> `/T /F` on Windows) and refusing automatic restarts while emitting structured `watchdog` and `gate_policy` summaries.

## 6. Unified Gate Policy & Context Gate Guarantees

`src/baton_core/gate_policy.py` computes `I`, `C`, and `U = min(I, C)` with `DEFAULT_QUALITY_BUDGET Q = 120,000` and `DEFAULT_PACK_HEADROOM M = 12,000`: `hard = min(Q, K(U - M - 1))`, `soft = K((5 * hard) // 6)`, and `lookahead = K((5 * hard) // 8)` where `K(x) = 1000 * (x // 1000)`. Resolution applies 5-level precedence (CLI flags > `BATON_GATE_*` env > `<state_dir>/gate_policy.json` > trusted session metadata > `GATE_PROFILES`) and validates `U > M` (`INSUFFICIENT_HEADROOM`) and `0 < lookahead < soft < hard` (`INVALID_GATE_THRESHOLDS`). Large-context profiles (`U >= 132,001`, including `codex-272k`, `gemini-1m` [`window_mode="separate_input"`, live-verified `0.71.1`], `claude-200k`/`claude-1m` [live-verified `2.1.330`], and provisional `antigravity-1m`) resolve to `75K / 100K / 120K`, while tighter shared windows automatically downscale (`shared-128k -> 51K / 69K / 83K`, `shared-64k -> 21K / 29K / 35K`). `gate --profile ... --json` emits `{"ok": true, "gate": ..., "policy": ...}`.

`src/baton_core/context_gate.py` reads at most `256 KiB` from JSONL or Claude `transcript_path` tails (`<= 64 KiB`/line), skips sidechains/subagents (`isSidechain`, `parentConversationId`, `nesting_depth >= 1`), deduplicates by `requestId`/`message.id`/`uuid`, resets on `compact_boundary`/`isCompactSummary`/model change or drops `>= 10,000` tokens, evaluates unrounded `H = (soft_limit - current) / avg_growth <= 3.0`, caps `confidence == "context_estimated"` at `soft_handoff`, and degrades unknown or byte-estimated telemetry to `action: "unknown"` with zero false hard-kills.
