# Baton Relay Protocol Specification (`baton/v1`)

This document defines the immutable snapshot contract, manifest schema, streaming focus limits, untrusted data fencing, four-domain coordination store, and stable exit codes.

## 1. Snapshot Contract (`<= 4096 B`)

Every packed handoff produces an immutable UTF-8 Markdown file under `<state_dir>/snapshots/<workspace_key>/<handoff_id>.md` bounded strictly to `MAX_SNAPSHOT_BYTES = 4096`.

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
4. **Handoff & Dispatch Effect (`handoffs`, `dispatch_intents`)**: `claim_handoff_atomic` uses `BEGIN IMMEDIATE` and `WHERE status = 'ready'` to transition `ready -> in_progress` exactly once (`ALREADY_CLAIMED`, `exit 7` on duplicates). `reserve_dispatch_intent` persists an immutable `creation_tag` prior to external spawn.

## 7. Context Gate Semantics

`gate` performs a bounded tail read (`<= 256 KiB`, `<= 64 KiB` per JSONL line) and avoids double-counting cached tokens:
- `usage_scope`: `single_turn`, `cumulative`, or `unknown` (only `single_turn` yields an exact occupancy reading).
- `cache_semantics`: `included_in_input`, `excluded_from_input` (`input + cached`), or `unknown`.
- Window reset: occupancy drop `>= 10,000` tokens resets the growth trend window.
- Lookahead: above `75,000` tokens, unrounded `H = (soft_limit - current) / avg_growth <= 3.0` emits `soft_warn`; `>= 100,000` emits `soft_handoff`; `>= 120,000` emits `hard_stop`.
- Subagents (`parentConversationId` or `nesting_depth >= 1`) return `skip_subagent`. Missing/ambiguous metrics return `unknown` and never hard-kill.

## 8. Stable Exit Codes

| Code | Constant | Meaning |
| --- | --- | --- |
| `0` | `EXIT_OK` | Operation succeeded |
| `1` | `EXIT_ERROR` | General or unexpected runtime error |
| `2` | `EXIT_VALIDATION` | Schema, empty snapshot, bounds, or not-found error |
| `3` | `EXIT_AMBIGUOUS` | Multiple `ready` handoffs exist; pass `--id` explicitly |
| `4` | `EXIT_DRIFT` | `ARTIFACT_DRIFT`, `GIT_HEAD_DRIFT`, or `GIT_WORKTREE_DRIFT` |
| `5` | `EXIT_LEASE_CONFLICT` | Driver mutex, lease contention, or clock regression |
| `6` | `EXIT_UNKNOWN_EFFECT` | Pending/ambiguous dispatch intent requires reconciliation |
| `7` | `EXIT_ALREADY_CLAIMED` | Handoff was already claimed or left `ready` state |
