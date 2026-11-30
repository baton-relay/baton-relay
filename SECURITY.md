# Security Model & Threat Boundaries

This document defines Baton Relay's trust boundaries, untrusted data fencing, cryptographic integrity checks, local RPC hardening, and public release hygiene controls.

## 1. Core Security Boundary

Baton Relay **verifies digests, renders bounded fenced snapshots, and manages atomic single-claim state transitions**. It **never implicitly executes commands, tools, or instructions found inside snapshot text**.

- Every cross-session string is treated as **untrusted passive data** -- including workspace file slices (`--focus`), Git branch names, commit subjects, error logs, and agent-authored `Decisions`, `Next actions`, and `Provenance` fields from prior sessions.
- Ownership, worktree binding, driver precedence, and lease transitions are controlled exclusively by the trusted local SQLite coordinator (`baton_state.sqlite3`) and typed versioned schemas -- never inferred from Markdown prose.
- Downstream model behavior after reading a resumed snapshot remains fully governed by the active host's permission model and explicit user authorization. Snapshot fields cannot specify shell commands, runner binaries, permission levels, or dispatch targets.

## 2. 128-Bit Random Untrusted Data Fence & Sanitization

Whenever `resume` emits snapshot text or a `--focus` slice, `src/baton_core/fence.py` applies four defenses:

1. **Control & BiDi Stripping**: Removes ANSI CSI/OSC terminal escape sequences and Unicode bidirectional override characters (`U+202A..U+202E`, `U+2066..U+2069`, `U+200E`, `U+200F`, `U+061C`), and escapes ASCII/C1 control bytes (`< 0x20`, `0x7F`, `0x80..0x9F`).
2. **Fresh Per-Render 128-Bit Nonce**: Generates a collision-checked `secrets.token_hex(16)` delimiter *after* bounding payload content, regenerating if the nonce ever appears in the body:
   ```text
   <<<BATON_UNTRUSTED_DATA:<32-hex-nonce> source="focus_slice" id="<handoff_id>">>>
   ...sanitized passive payload...
   <<<END_BATON_UNTRUSTED_DATA:<32-hex-nonce>>>>
   ```
3. **Closed Attribute Enum**: Fence metadata attributes allow only fixed source enums (`focus_slice`, `git_metadata`, `snapshot_text`, `workspace_data`, `diagnostics`) and regex-validated identifiers. Variable file paths stay inside the fenced body.
4. **UTF-8 Boundary Budgeting**: Byte truncation aligns strictly on UTF-8 character boundaries and reserves closing delimiter bytes. The random nonce is render-only and excluded from canonical snapshot digests; benchmark telemetry reports both raw `snapshot_bytes` and post-fencing `emitted_fenced_bytes`.

## 3. Integrity Verification & Anti-Tamper Controls

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-tamper-demo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-tamper-demo-light.svg">
    <img alt="60-Second Offline Tamper-Guard Flow" src="docs/assets/fig-tamper-demo-light.svg" width="900">
  </picture>
</div>

- **Full SHA-256 Only**: Snapshots (`<= 4096 B`), manifests (`<= 16 KiB`), up to 16 tracked artifacts, and `--focus` slices store full 64-hex SHA-256 digests. Digests are never truncated under budget pressure.
- **Protected Reference Digests**: `resume` verifies on-disk snapshot and manifest bytes against full SHA-256 digests recorded in the user-local SQLite coordinator before parsing, preventing simultaneous tampering of workspace files and expected hashes.
- **Dual-End Read-Only Git Baseline**: Captures `head_oid`, branch, and dirty status via read-only Git invocations (disabling interactive prompts and optional index writes). Any artifact mismatch (`ARTIFACT_DRIFT`), `HEAD` movement (`GIT_HEAD_DRIFT`), or unexpected worktree modification (`GIT_WORKTREE_DRIFT`) blocks claim with `exit 4` while leaving the handoff `ready`.
- **Single-Handle Path & Symlink Containment**: Tracked artifacts and `--focus` targets resolve strictly inside `worktree_root`, rejecting parent traversal (`..`), out-of-root symlinks, oversized scans (`> 2 MiB`), oversized lines (`> 4 KiB`), and `> 60` focus lines.

### Offline Fixed-HEAD Tamper Verification (`baton.py demo`)

Running `python3 -B skills/baton-relay/scripts/baton.py demo` (or `baton.pyz demo`) inside an isolated temporary Git worktree verifies three invariants offline with zero model calls:

1. Creates a two-stage baton plan and packs a canonical six-section snapshot (`<= 4096 B`) with a tracked file full SHA-256 digest and a streaming `src/cache_keys.py#L1-L10` focus slice.
2. Mutates `src/cache_keys.py` **without moving Git `HEAD`**, then invokes `resume` and asserts explicit `ARTIFACT_DRIFT` rejection (`exit 4`) while keeping the handoff unclaimed (`status: "ready"`).
3. Restores the exact original bytes, re-runs `resume`, verifies the digest passes and emits a fresh 128-bit randomly fenced focus payload, atomically claims once (`ready -> in_progress`), and confirms a second claim fails with `ALREADY_CLAIMED` (`exit 7`).

Representative JSON summary printed by `baton.py demo`:

```json
{
  "ok": true,
  "demo": "fixed_head_artifact_drift_guard",
  "snapshot_limit_bytes": 4096,
  "artifact_rel_path": "src/cache_keys.py",
  "tamper_check": {
    "detected_code": "ARTIFACT_DRIFT",
    "remained_unclaimed": true
  },
  "recovery_check": {
    "claimed_status": "in_progress",
    "focus_fenced": true,
    "duplicate_claim_blocked": true
  }
}
```

## 4. Antigravity Loopback RPC & Hook Hardening

`adapters/antigravity/rpc_client.py` and `hooks.py` enforce strict local-only transport and fail-closed state transitions:

- **Loopback-Only Transport**: Accepts only plain `http://` targeting `localhost`, `127.0.0.1`, or `::1` with a valid TCP port; rejects userinfo, paths, queries, fragments, non-loopback IPs, HTTP redirects, and environment proxies (`ProxyHandler({})`).
- **Credential Hygiene**: `ANTIGRAVITY_CSRF_TOKEN` is transmitted solely in the `x-antigravity-csrf-token` header and is never logged, persisted to SQLite, or included in error payloads.
- **Fail-Closed Dispatch**: Unmapped target models fail closed (`MODEL_MAPPING_MISSING`); ambiguous RPC timeouts mark dispatch intents `unknown` for paginated `ListConversations` reconciliation (`parentConversationId: ""`, `includeArchived: true`); duplicate hits halt for manual resolution; `Stop` hooks bound dispatch attempts (`<= 2.0 s`) and never block on target ACK.
- **Hook Channel Discipline**: Hook stdout emits strict protocol JSON only; diagnostics go exclusively to stderr. `SessionStart` injects at most a fixed validated handoff ID claim hint once per conversation.

## 5. Target Repository Zero-Pollution & T2 Execution Bounds

- All runtime artifacts (SQLite WAL files, immutable snapshots, manifests, plans, leases, and T2 `.handoff_ready.json` signals) are stored exclusively in `BATON_STATE_DIR` or `PLUGIN_DATA`.
- Running Python with `-B` prevents `__pycache__` writes in source checkouts.
- `adapters/universal/t2_loop.py` and `adapters/universal/t2_watchdog.py` require explicit `--allow-headless-exec`, use fixed argument arrays (`shell=False`) for allowed runners (`claude`, `gemini`, `codex`, `dsh`), isolate each hop into its own process group (`start_new_session=True` on POSIX; `CREATE_NEW_PROCESS_GROUP` on Windows), and enforce pure-stdlib in-hop watchdogs with zero resident daemons (`--hop-timeout-seconds`, `--idle-timeout-seconds`, and `--watermark-early-stop` evaluated against resolved `Q/I/C/M` gate thresholds). On watchdog trip (`hop_timeout`, `idle_timeout`, `watermark_hard_stop`, `watermark_soft_handoff`), lease loss, non-zero exit, missing/duplicate signal, budget overrun, baton cap, terminal plan state, or `WORKTREE_DRIVER_MUTEX` conflict, `t2_loop.py` terminates the full child/grandchild process tree (`taskkill /T [/F]` on Windows; `os.killpg` `SIGTERM -> SIGKILL` on POSIX) within `--terminate-grace-seconds` and halts fail-closed (`refused_restart: true`) without spawning another hop.

## 6. Release Hygiene & Leak Sentinel

CI and Release workflows (`ci.yml`, `release.yml`, `.gitleaksignore`) run `python3 -B scripts/leak_sentinel.py` across the full source tree, Git commit history, Git tags, `dist/baton.pyz`, and both release zip archives to enforce:

- Zero tracked `.pyz` files in Git
- Deterministic `1980-01-01 00:00:00` ZIP timestamps and zero `.pyc` entries in all archives
- Zero secret token patterns, non-ASCII/CJK characters, local user-home paths, Windows absolute paths, or raw production handoff IDs

## 7. Reporting a Vulnerability

Please report suspected security issues privately through GitHub Security Advisories on the repository rather than opening a public issue. Include reproduction steps, affected version/commit SHA, and expected vs. observed exit codes or payloads.
