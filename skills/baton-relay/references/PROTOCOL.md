# Baton Relay Protocol Specification (`baton/v1`)

This document defines the immutable snapshot contract, manifest schema, streaming focus limits, untrusted data fencing, four-domain coordination store, and stable exit codes.

## 1. Snapshot Contract (`<= 4096 B`)

Every packed handoff produces an immutable UTF-8 Markdown file under `<state_dir>/snapshots/<workspace_key>/handoff_L<lane:02d>_s<seq:02d>_<hid8>.md` (with legacy `<handoff_id>.md` backward compatibility) bounded strictly to `MAX_SNAPSHOT_BYTES = 4096`.

### Canonical Six-Section Order

1. `Goal and checkpoint` (`- Goal: ...` and `- Checkpoint: ...`)
2. `Decisions` (up to `12` entries, max `1024 B` each)
3. `Artifacts` (up to `16` tracked files formatted as ``- `<rel_path>` | <bytes> B | sha256:<64-hex>``)
4. `Open issues` (up to `12` entries, max `1024 B` each)
5. `Next actions` (`1..4` numbered items, max `256 B` each)
6. `Provenance` (`schema: baton/v1 | chain_id: ... | relay_seq: ...`, Git baseline, optional focus digest)

### Deterministic Trimming & Anti-Empty-Shell Check

If the rendered Markdown exceeds `4096` UTF-8 bytes, fields are trimmed in strict deterministic order:
`open_issues` (tail) -> `decisions` (tail) -> `next_actions[1..]` (tail) -> `provenance[1..]` -> `checkpoint` (down to `>= 160 B`) -> `goal` (down to `>= 160 B`) -> trailing `artifacts` entries.

Two invariants are always preserved:
- `next_actions[0]` is never dropped or replaced with a placeholder (`""`, `"-"`, `"tbd"`, `"todo"`, `"continue"`, etc.).
- Full 64-hex SHA-256 digests are never truncated; an excess artifact entry is dropped whole rather than shortening its hash.

## 2. Manifest Contract (`<= 16 KiB`)

Each snapshot is paired with `<handoff_id>.manifest.json` (`schema: baton-manifest/v1`), capped at `MAX_MANIFEST_BYTES = 16384`.
Key fields:
- `handoff_id`, `workspace_key`, `chain_id`, `relay_seq`, `created_at`
- `git_baseline`: `{is_git_repo, head_oid, branch, dirty, status_entries}`
- `artifacts`: list of `{rel_path, sha256, bytes, scope}`
- `focus`: optional `{rel_path, start_line, end_line, scope, slice_sha256, bytes}`
- `auto_relay_allowed` and `auto_relay_reason` (terminal plan states `complete`, `awaiting_review`, `cancelled` always force `auto_relay_allowed: false`)
- `render_stats`: `{snapshot_bytes, trimmed_fields, kept_artifacts, kept_next_actions}`

Both files are written via `O_CREAT | O_EXCL` temp file + `fsync` + atomic link/replace, and verified against full SHA-256 digests stored in SQLite before any resume render or claim.

### Plan & T2 Signal State Files

- **Baton plans**: Stored per chain in SQLite `baton_plans` keyed by `(workspace_key, chain_id)` and mirrored under `<state_dir>/plans/` (`schema: baton-plan/v1`). Stage boundaries define explicit `exit_gate` stops and terminal lifecycle states (`complete`, `awaiting_review`, `cancelled`).
- **T2 readiness signals**: When `baton pack --emit-t2-signal` is invoked (explicitly via `--t2-run-id <run_id>` or implicitly when `BATON_T2_RUN_ID` is injected by `t2_loop.py`), Baton Relay atomically writes `<state_dir>/signals/<workspace_key>/.handoff_ready.json` (`schema: baton-signal/v1`) and includes `t2_signal_path` and `t2_signal_id` in the `pack` result.

## 3. Dual-End Git Baseline & Artifact Verification

During `pack` and `resume`, Baton Relay evaluates:
1. **Tracked Artifacts**: Full-file SHA-256 recomputed inside `worktree_root` (symlinks escaping the root are rejected). Any mismatch raises `ARTIFACT_DRIFT` (`exit 4`) **before** claiming, leaving handoff status untouched (`ready`).
2. **Git `HEAD` Baseline**: If `head_oid` differs between `pack` and `resume`, `resume` blocks with `GIT_HEAD_DRIFT` (`exit 4`).
3. **Git Worktree Dirty State**: If tracked/untracked status changed between `pack` and `resume`, `resume` blocks with `GIT_WORKTREE_DRIFT` (`exit 4`) unless `--allow-worktree-drift` is explicitly passed.

## 4. Streaming `--focus` Slices

`--focus` specs (`<rel_path>#L<start>-L<end>`) stream from disk without loading oversized files into memory:
- `MAX_FOCUS_LINES = 60`
- `MAX_FOCUS_SCAN_BYTES = 2 MiB` (`2097152 B` max scanned from file start)
- `MAX_FOCUS_LINE_BYTES = 4 KiB` (`4096 B` max per line)

The exact slice SHA-256 is stored in the manifest and re-verified at `resume` time before rendering.

## 5. 128-Bit Random Untrusted Data Fence

All snapshot bodies and focus slices emitted by `resume` pass through `fence_untrusted_data`:
- Strips ANSI CSI/OSC escape sequences and Unicode bidirectional control characters (`U+202A..U+202E`, `U+2066..U+2069`, `U+200E/F`, `U+061C`).
- Escapes control bytes `< 0x20`, `0x7F`, `0x80..0x9F`.
- Wraps content with a fresh per-render 128-bit hex nonce (`secrets.token_hex(16)`) guaranteed absent from the payload body:

```text
<<<BATON_UNTRUSTED_DATA:<32-hex-nonce> source="snapshot_text" id="<handoff_id>">>>
...sanitized passive payload...
<<<END_BATON_UNTRUSTED_DATA:<32-hex-nonce>>>>
```

Allowed `source` enum values: `focus_slice`, `git_metadata`, `snapshot_text`, `workspace_data`, `diagnostics`. Byte truncation always aligns on valid UTF-8 character boundaries and reserves closing delimiter bytes.

## 6. Four-Domain Coordination & Mutex Rules

SQLite WAL store (`<state_dir>/baton_state.sqlite3`) separates four domains:

1. **Worktree (`worktrees`)**: Canonical resolved worktree path mapped 1:1 to random `workspace_key` (`ws_<24-hex>`), holding `active_automation_driver`.
2. **Session (`session_bindings`)**: Keyed by `(workspace_key, host_namespace, host_profile, host_session_id)`. Enforces driver priority `native > t1 > t2` and globally blocks concurrent `native` and `t2` automation on the same worktree (`WORKTREE_DRIVER_MUTEX`, `exit 5`).
3. **Lease (`leases`)**: Short-transaction CAS lock with `owner_token`, monotonic `generation`, `expires_at`, `last_seen_epoch`, and `pending_handoff_id`. Rejects backward clock jumps (`CLOCK_REGRESSION`, `exit 5`), active leases (`LEASE_HELD`, `exit 5`), and unresolved expired pending dispatches (`UNKNOWN_EFFECT`, `exit 6`). External RPCs or child processes never execute inside SQLite write transactions.
4. **Lanes, Handoffs & Dispatch Attempts (`lanes`, `handoffs`, `dispatch_attempts`, `dispatch_intents`, schema `v2`)**: Each independent chain in a worktree receives an atomic monotonic lane number (`L1`, `L2`, ...) and compact `<= 12`-char `lane_label`, addressable via short refs (`L<n>#<s>`, `L<n>`, or `lane_label`). `claim_handoff_atomic` uses `BEGIN IMMEDIATE` to transition `ready -> in_progress` once (idempotent for the same `owner_id`, `ALREADY_CLAIMED` `exit 7` for competing sessions), verifies optional one-time `claim_token_hash` secrets, folds bare `ready` handoffs older than `DEFAULT_STALE_READY_TTL_SEC = 1800` unless marked `--held`, and tracks generation upgrades via `--supersede-prev` (`exit 20` / `exit 21`). `reserve_dispatch_intent` and `dispatch_attempts` persist immutable creation tags and transport outcomes without overwriting an already-claimed `owner_id`.

## 7. Unified Gate Policy & Context Gate Semantics

### Adaptive Threshold Formula (`Q / I / C / M`)

Baton Relay separates the cognitive quality budget (`DEFAULT_QUALITY_BUDGET Q = 120,000`) from host physical limits and compaction boundaries using mandatory pack headroom (`DEFAULT_PACK_HEADROOM M = 12,000`) and floor-to-thousand rounding `K(x) = 1000 * (x // 1000)`:

- **Available input window (`I`)**: `I = context_window` when `window_mode == "separate_input"`, or `I = context_window - output_reserve` when `window_mode == "shared"`.
- **Host compaction ceiling (`C`)**: `C = None` if `compact_disabled` is true, else `compact_limit`.
- **Effective guardrail (`U`)**: `U = min(non-None of I, C)`. If `U is not None` and (`U <= M` or `K(U - M - 1) < 3000`), resolution fails closed with `ValidationError("INSUFFICIENT_HEADROOM")`.
- **Derived thresholds**:
  - `hard = min(Q, K(U - M - 1))` (strictly guarantees `hard + M < U`; e.g., `U = 132,000 -> 119,000`, `U >= 132,001 -> 120,000`)
  - `soft = K((5 * hard) // 6)` (`derived_soft`)
  - `lookahead = K((5 * hard) // 8)` (`derived_lookahead`; if an explicit `soft_limit < derived_lookahead` and `lookahead_start` is unset, `lookahead_start = K((3 * soft_limit) // 4)`)
  - Enforces `0 < lookahead_start < soft_limit < hard_limit`, raising `ValidationError("INVALID_GATE_THRESHOLDS")` otherwise.

Any large-context profile with `U >= 132,001` (`default`, `legacy-120k`, `claude-200k`, `claude-1m`, `codex-272k`, `codex-400k`, `codex-1m`, `gemini-1m`, provisional `antigravity-1m`) resolves to the standard `75K / 100K / 120K` cadence. Tighter shared windows automatically downscale proportionally (`shared-128k` `128K/32K -> 51K / 69K / 83K`; `shared-64k` `64K/16K -> 21K / 29K / 35K`).

### Five-Level Policy Precedence

Gate configuration resolves in strict order (highest priority first):
1. Explicit CLI flags (`--profile`, `--lookahead-start`, `--soft-limit`, `--hard-limit`, `--context-window`, `--output-reserve`, `--compact-limit`, `--headroom`, `--window-mode`; `None` when unset)
2. `BATON_GATE_*` environment variables (`PROFILE`, `HARD_LIMIT`, `SOFT_LIMIT`, `LOOKAHEAD_START`, `CONTEXT_WINDOW`, `OUTPUT_RESERVE`, `COMPACT_LIMIT`, `HEADROOM`, `WINDOW_MODE`, `COMPACT_DISABLED`, `CONFIG`)
3. User config file (`<state_dir>/gate_policy.json`, or `BATON_GATE_CONFIG`)
4. Trusted session metadata
5. Named profiles (`GATE_PROFILES`)

`baton gate --profile <name> --json` emits `{"ok": true, "gate": ..., "policy": ...}` with effective thresholds, source provenance, and clamping reason.

### Telemetry Tail Evaluation & Guardrails

`gate` performs a bounded tail read (`<= 256 KiB`, `<= 64 KiB` per JSONL line) and avoids double-counting or stale trend drift:
- `usage_scope`: `single_turn`, `cumulative`, or `unknown` (only `single_turn` yields an active occupancy reading).
- `cache_semantics`: `included_in_input`, `excluded_from_input`, or `unknown`. For `excluded_from_input`, whenever any cache field is present, occupancy sums `input_tokens + (cached_tokens or 0) + (cache_creation_tokens or 0)` (supporting nested `message.usage` and `context_window.current_usage`).
- **Claude transcript tail sampling**: `read_claude_transcript_observations` scans up to `256 KiB` from the tail of `transcript_path` (`max_points=8`), skips sidechains and subagents (`isSidechain`, `parentConversationId`, `nesting_depth >= 1`), deduplicates by `requestId` / `message.id` / `uuid` (keeping latest), and resets on `compact_boundary`, `isCompactSummary`, or model change.
- **Window reset & lookahead**: Occupancy drop `>= 10,000` tokens resets the growth trend window. Above `lookahead_start`, unrounded `H = (soft_limit - current) / avg_growth <= 3.0` emits `soft_warn`; `>= soft_limit` emits `soft_handoff`; `>= hard_limit` emits `hard_stop`.
- **Estimation guardrails & T0 structural fallback**: Subagents (`parentConversationId` or `nesting_depth >= 1`) return `skip_subagent`. Raw `transcript_bytes` / `char_count` values are demoted to advisory (`value: null`, `confidence: "unknown"`, `advisory_read_bytes`) and never drive numeric token gates; `confidence: "context_estimated"` is capped at `soft_handoff` and never triggers `hard_stop`. When telemetry is unavailable (`unknown`), T0 hosts fall back to packing at stage `exit_gate` OR after `12` top-level tool rounds OR `128 KiB` of delivered tool output.

## 8. Stable Exit Codes

| Code | Constant | Meaning |
| --- | --- | --- |
| `0` | `EXIT_OK` | Operation succeeded |
| `1` | `EXIT_ERROR` | General or unexpected runtime error |
| `2` | `EXIT_VALIDATION` | Schema, empty snapshot, bounds, or not-found error |
| `3` | `EXIT_AMBIGUOUS` | Multiple `ready` handoffs/lanes exist; pass `--id`, `--chain-id`, or `--ref` explicitly |
| `4` | `EXIT_DRIFT` | `ARTIFACT_DRIFT`, `GIT_HEAD_DRIFT`, or `GIT_WORKTREE_DRIFT` |
| `5` | `EXIT_LEASE_CONFLICT` | Driver mutex, lease contention, or clock regression |
| `6` | `EXIT_UNKNOWN_EFFECT` | Pending/ambiguous dispatch intent requires reconciliation |
| `7` | `EXIT_ALREADY_CLAIMED` | Handoff was already claimed by another session or left `ready` state |
| `20` | `EXIT_SUPERSEDED_REVOKED` | Handoff was superseded (`--supersede-prev`) or revoked before claim |
| `21` | `EXIT_SUPERSEDE_ALREADY_CLAIMED` | Cannot supersede a handoff that has already been claimed |
