# RFC: Native Clean-Window Session Handoff Primitives for Antigravity

- **Status**: Proposed (`v0.1.0` public release at `db781f5`, Apache-2.0; `v0.1.1` adapter hardening & live `agy 1.5.21` verification prepared)
- **Target**: Antigravity Platform, Plugin SDK & `ConversationService` Teams
- **Repository & Release**: `https://github.com/baton-relay/baton-relay` (`v0.1.0` at `db781f5`, SLSA Build Provenance attested; 5-host live-verification matrix in `INSTALL.md` Section 4)
- **Reference Plugin & Validation History**:
  - **`v0.1.0` / `agy 1.5.15` (Historical Release Baseline)**: `agy plugin install https://github.com/baton-relay/baton-relay` or extract `antigravity-plugin.zip` and run `agy plugin install ./antigravity-plugin` (`agy plugin validate --strict --json`: `0` errors, `0` warnings).
  - **`v0.1.1` / `agy 1.5.21` (Live Field & Packaging Verification)**: Live 5-hook round-trip verified across `17/17` unmodified `launch_hook.cmd` invocations (`exit 0`, empty `stderr`, strict `protojson` compliance); `dist/antigravity-plugin` passes bare `agy plugin validate --strict --json` (`0` errors, `0` warnings), while the multi-tool repository root filters only the single non-blocking root `AGENTS.md` warning via `scripts/validate_plugin.py --mode source`.
- **Benchmarks**: `bench/results/handoff_events_v1.jsonl` (`python3 -B bench/harness.py --mode replay`) and `bench/results/live_summary_v1.json`

## 1. Problem Statement & Empirical Evidence

Long-horizon software engineering tasks routinely exceed a single comfortable context horizon. Relying solely on passive in-thread `/compact` summarization introduces three structural failure modes across multi-stage workflows:

1. **Constraint & artifact decay**: Repeated lossy summaries drop early invariants, line-level diagnostic pointers, and exact file revisions.
2. **Silent workspace drift**: Neither `/compact` nor manual `/clear` verifies whether tracked artifacts or Git `HEAD` mutated out of band before the next turn resumes.
3. **Unnecessary context bloat**: Re-reading large logs or source files after compaction inflates peak context occupancy and billed input tokens.

We propose complementing in-thread compaction with an explicit **Clean-Window Handoff ("Baton Relay")** primitive: freeze working state at a stage boundary or ceiling-adaptive lookahead horizon into an immutable checkpoint (canonical six-section Markdown body `<= 4096 B`) paired with full SHA-256 artifact digests, bounded `focus` slices supplied via `pack --input-json`, and 128-bit random untrusted-data fencing, then dispatch a fresh top-level conversation initialized only from the checkpoint and verified workspace state.

- **Seeded synthetic fault injection with programmed token trajectories (`252` paired events)**: Across `36` matched blocks x `7` arms (`origin="synthetic"`, `usage_kind="synthetic_token_model"`), structured clean-window relay achieves `1.000` pass rate (`36/36`), `1.000` drift block rate (`12/12` injected-drift cases), `614 B` mean re-read, and `92,024` mean peak context tokens. By comparison, `native_compact` achieves `0.333` pass rate (`12/36`), `75,411 B` re-read, and `115,009` peak tokens, while `continuous` achieves `0.306` (`11/36`), `75,411 B` re-read, and `154,765` peak tokens.
- **Live dual-engine studies (`108` distinct scored trials)**: Across `Codex CLI` and `DeepSeek CLI`, `120` scheduled study slots map to `108` distinct scored trial IDs (`12` `96k` slots reused across six engine/arm cells; `118` raw ledger attempts on `cache-refactor` and `journal-migration`, graded by `5` held-out tests and frozen-file checks; full tables in `BENCHMARKS.md` Section 4). Overall `106/108` trials pass; both failures are `Codex C0` runs at `C = 64,000` that hit the `900 s` limit after `38` and `40` native compactions.
  - Under `C = 96,000` (Study P2, `48/48` passed), ceiling-adaptive `T2` eliminates all `15.0-18.3` Codex and `3.0` DeepSeek compactions, cutting Codex billed input by `60.6%-65.1%` and uncached input by `79.8%-80.1%`.
  - Sweeping ceilings `C in {64k, 96k, 128k}` (Study P3A), fixed `120k` relay (`T1`) still triggers `15.5` Codex and `6.5` DeepSeek compactions at `C = 64k`, whereas `T2` achieves `0.00` compactions with 2-seed means of `56.1k` (Codex) and `55.1k` (DeepSeek) and single-trial maxima of `56,068` and `63,898`, all below `64,000`.
  - Across `36` matched live pairs formed from `3` seeds across conditions (`34` pairs finished on both arms plus `2` Codex `C0` `64k` timeouts), `T2` reduced uncached input in `34/34` finished pairs, peak context occupancy in `32/34`, and `weighted input` (cached tokens at `0.10x`, output excluded) in `32/34`. Scoring the two `C0` timeouts as baseline losses per `BENCHMARKS.md` Section 4 gives `T2` `36/36` wins on zero compactions (`0` vs. `1-40`) and uncached input (worst single pair `-10.8%`), and `34/36` each on peak occupancy and weighted input (only two DeepSeek pairs rose: peak `+21.2%`/`+24.0%`, weighted input `+5.8%`/`+14.8%`); the same scoring yields `30/36` wins on raw billed input and `21/36` on elapsed time (including relay overhead). Against unconstrained `continuous` (`C = 400k`), P3B cell means show `T2` cuts peak occupancy by `52.6%-75.6%`.
- **Cross-ecosystem parity (`4` ecosystems, `5` apps, `6` client/model configurations)**: On one `journal-migration` seed (`20261126`, `5/5` tests, byte-identical `routes.json` SHA-256 across all six configurations), all three Google configurations reached `124.3k-127.6k` task-window peak input tokens with per-tool output capped at `10,318 B`. Full 5-host live-verification boundaries (`Antigravity`, `Codex`, `DeepSeek`, `Claude Code 2.1.330`, `Gemini CLI 0.71.1`) are documented in `INSTALL.md` Section 4.

## 2. Four Concrete Platform Gaps Identified While Building the Reference Plugin

Building the `v0.1.0` reference plugin over Antigravity's `product.v1.ConversationService` RPCs and lifecycle hooks—and re-verifying every live hook payload, strict `protojson` schema check, and dropped-response failure path on `agy 1.5.21` in `v0.1.1`—identified four platform gaps. **Gaps 1-3 remain open platform requests** (with Gap 1 proposed as the first standalone MVP); **Gap 4 is resolved for plugin adoption**. Beyond the standard hook payload, automatic dispatch on `Stop` requires an explicit opt-in signal and verified manifest rather than firing on default turns.

### Gap 1: Server-Side `request_id` Idempotency on `CreateConversation`

- **Priority**: Proposed first standalone MVP.
- **Current limitation**: `CreateConversation` has no idempotency field. If a local HTTP+JSON RPC times out or drops the response after server-side creation (`commit_then_drop`), the caller cannot distinguish an uncreated session from a lost response. In `v0.1.1`, the plugin persists a SQLite WAL intent row (`unknown` on ambiguous transport failure), blocks duplicate `CreateConversation` calls across DB reopens (`UnknownEffectError`), and exposes explicit CLI recovery (`adapters/antigravity/run_hook.py --reconcile <handoff_id>`) that attaches an immutable `metadata.tags` token and paginates `ListConversations(parentConversationId="", includeArchived=true)`. However, tag scanning still leaves an ambiguity window if reconciliation is interrupted or returns multiple matches.
- **Proposal**: Add an optional Google AIP-155 `string request_id` (`requestId` on the wire, UUID4 persisted client-side prior to the first RPC) to `CreateConversationRequest`, deduplicated server-side per authorized caller. Candidate retention window (subject to platform decision): deduplicated for `0 <= t < 24 h` from commit, no guarantee for `t >= 24 h`. An identical authorized retry returns the original `conversation.id` with `created_count == 1` and `initial_prompt_enqueued_count == 1`; conflicting payloads under the same `request_id` are rejected with zero side effects.

### Gap 2: Deferred Post-`Stop` Dispatch Contract & `PLUGIN_DATA` Concurrency Semantics

- **Current limitation**: `Stop` hooks run synchronously in the host lifecycle (with `terminationReason`, `fullyIdle`, `continuationActive`, and `error` delivered in the `Stop` payload). While the adapter bounds each individual RPC transport timeout to `0.05-2.0 s`, a synchronous `Stop` flow may still chain `GetConversation` and `CreateConversation` plus up to `3 s` of SQLite lock wait (`busy_timeout`), risking UI stalls or hook timeouts. Meanwhile, concurrent hook invocations coordinate via four-domain SQLite WAL CAS leases under `PLUGIN_DATA` (or `BATON_STATE_DIR`) without documented host-level concurrency or serialization guarantees for `PLUGIN_DATA`.
- **Proposal**: For explicitly opted-in handoffs only, allow `Stop` to return a deferred handoff request whose source turn is bound by the host and committed only after all `Stop` hooks return. Because `Stop` stdout is one-way, expose a queryable durable operation ID and terminal state keyed by `request_id`. Make the final source check (`RUN_STATE_IDLE`, uncanceled, and no newer turn) atomic with dispatch commitment, recheck authorization against the target project and environment at commitment time, and exclude one-time source UI approvals from authorizing target actions. Document `PLUGIN_DATA` sharing scope, parallel invocation rules, and serialization guarantees.

### Gap 3: Programmatic Context Occupancy & Nullable Effective Compaction Threshold

- **Current limitation**: Live `agy 1.5.21` inspection confirms that standard `PostInvocation` stdin delivers only the 8 common hook fields (`artifactDirectoryPath`, `conversationId`, `cwd`, `hookEventName`, `lastUserInput`, `modelName`, `transcriptPath`, `workspacePaths`) plus `initialNumSteps` and `invocationNum`, with **zero token or compaction telemetry fields**. Plugins cannot read top-level input occupancy or the resolved auto-compaction threshold (including `AGY_CLI_AUTO_COMPACT_OVERRIDE`), nor distinguish compaction disabled from threshold unavailable, forcing numeric gating to remain `unknown` and fall back to structural thresholds (`exit_gate`, `12` tool rounds, or `128 KiB` output).
- **Proposal**: Emit a minimal read-only `ContextPressure` snapshot on confirmed top-level `PostInvocation` turns only: `input_occupancy_tokens` (defined as actual single-turn input occupancy with in-context cached tokens included exactly once, avoiding cross-provider `usageScope`/`cacheSemantics`/`windowMode` fields in v1), nullable `compaction_threshold_tokens` (reflecting effective overrides), and `compaction_state` (`ENABLED` | `DISABLED` | `UNAVAILABLE`). Subagent turns and cumulative billing totals must never emit top-level exact samples. Handoff threshold policy (`Q/I/C/M`) remains in the plugin layer.

### Gap 4: Scoped `validate --strict` Suppression for Root `AGENTS.md`

- **Status**: **Resolved for adoption.** Antigravity confirms that root `AGENTS.md` warnings in multi-tool repositories do not block `agy plugin install`, and effective plugin rules continue to load from `rules/`. On `agy 1.5.21`, `v0.1.1` adopts a shared validator (`scripts/validate_plugin.py`) that filters only `severity == "warning" && file == "AGENTS.md"` in source-repository mode while keeping bare `agy plugin validate --strict --json` (`0` errors, `0` warnings) enforced on packaged `dist/antigravity-plugin`.
- **Addendum (low priority)**: Current `agy plugin validate --json` findings expose only `severity`, `file`, and `message`; adding a stable machine-readable warning `code` field would allow future filters to disambiguate multiple warning classes on the same file path.

### Proposed Minimal Protobuf Sketch (Illustrative Field Numbers)

Field numbers `101` below are placeholders for existing Antigravity messages; production numbers are assigned by Google per descriptor.

```proto
// Gap 1: Add to CreateConversationRequest.
string request_id = 101 [(google.api.field_info).format = UUID4];

// Gap 2: Add to Stop hook output. The host binds the source turn and exposes
// durable operation status queryable by request_id after Stop returns.
CreateConversationRequest deferred_handoff = 101;

// Gap 3: Add to PostInvocation hook input for confirmed top-level turns only.
ContextPressure context_pressure = 101;

message ContextPressure {
  enum CompactionState {
    COMPACTION_STATE_UNSPECIFIED = 0;
    COMPACTION_STATE_ENABLED = 1;
    COMPACTION_STATE_DISABLED = 2;
    COMPACTION_STATE_UNAVAILABLE = 3;
  }
  optional uint32 input_occupancy_tokens = 1;
  optional uint32 compaction_threshold_tokens = 2;
  CompactionState compaction_state = 3;
}
```

**Compatibility**: Deferred dispatch requires an advertised host capability and explicit opt-in; older hosts continue to support manual resume.  
**Non-goals**: Plugin handoff thresholds, cross-provider token pricing, and general-purpose transactional storage are outside this proposal.

### Platform Conformance Contract (Proposed)

- **Lost response (Gap 1).** Record the committed `conversation.id` and drop the `CreateConversation` response. Within the documented retention window, retry the identical authorized request with the same `request_id`. The retry returns the recorded ID. Exactly one conversation exists for that request (`created_count == 1`) and its initial prompt is enqueued once (`initial_prompt_enqueued_count == 1`). A different prompt under that `request_id` is rejected with zero additional side effects.
- **Deferred handoff (Gap 2).** After `Stop` returns and before dispatch commits, separately cancel the source turn, start a newer turn, or revoke target authorization. Each operation reaches a terminal outcome without creating a target conversation (`0` targets). The uninterrupted, authorized control creates one target (`1` target). An unused one-time UI approval from the source cannot authorize a protected action in the target.
- **Context pressure (Gap 3).** On confirmed top-level `PostInvocation` turns: when compaction is enabled and known, return positive integer `input_occupancy_tokens` and `compaction_threshold_tokens` reflecting active overrides; when disabled, return `COMPACTION_STATE_DISABLED` with null threshold; when unavailable, return `COMPACTION_STATE_UNAVAILABLE` with null threshold. Missing fields remain `unknown`, and subagent turns or cumulative billing totals never produce top-level exact samples.

### Live & Fault-Injection Micro-Experiments (`v0.1.1`, `agy 1.5.21`)

1. **Micro-Experiment 1 — Live `agy 1.5.21` 5-Hook Round-Trip**: Loading the unpacked `dist/antigravity-plugin.zip` in an isolated Windows x64 workspace verified all `17/17` unmodified `launch_hook.cmd` invocations (`python.exe 3.12.10`, exit `0`, empty `stderr`, `PLUGIN_ROOT` present on `17/17`, `PLUGIN_DATA` absent for workspace-local unpacks, `0` spurious `dispatch_intents` across all cases).
   - *Live schema fix*: `agy 1.5.21` strictly validates hook stdout via `protojson` (rejecting unknown keys such as `hookSpecificOutput`/`advisory` with `TOOL_ERROR`) and delivers `read_file` with `toolCall.args.Path` (capitalized). Trimming `PreToolUse` stdout strictly to `{"decision": "allow", "reason": ...}` and reading `Path` restored clean `read_file` execution (`620` lines -> advisory emitted, `tool_errors=0`).
   - *Injection & stop boundaries*: `injectSteps[].systemMessage.systemMessage` is live-verified to steer the model (`MODEL_INJECT_OK`); empty `systemMessage` with `metadata.user_markdown` passes strict `protojson` without leaking to the model (`MARKER_ACK`, inline visual rendering remains a documented Antigravity UI contract not emitted in headless `stream-json`). Controlled cancellation (`--print-timeout 2s`) and normal turns created `0` conversations. `PostInvocation` stdin confirmed `0` token/compaction fields (only 8 common fields + `initialNumSteps` + `invocationNum`).
2. **Micro-Experiment 2 — `commit_then_drop` Recovery vs. Host Idempotency** (`tests/contract/test_antigravity_adapter.py::test_12_micro_exp2_commit_then_drop_and_reconcile_cli`):

| Responsibility | Verified in Adapter (`v0.1.1`) | Requires Antigravity Host (Gap 1) |
| --- | --- | --- |
| Ambiguous transport failure after server commit (`commit_then_drop`) | Persists `unknown` intent (`RPC_TRANSPORT_ERROR`), keeps pending lease, and raises `UnknownEffectError` across SQLite DB reopens to block blind duplicate `CreateConversation` (`created_count == 1`). | `CreateConversationRequest.request_id` (UUID4) persisted client-side before first RPC and deduplicated server-side per authorized caller. |
| Target session binding after lost response | Explicit CLI `adapters/antigravity/run_hook.py --reconcile <handoff_id>` scans paginated `ListConversations(tags=[creation_tag], parentConversationId="", includeArchived=True)` with explicit `0` (`not_found`/`pending`, exit `1`), `1` (`reconciled`/`bound`, exit `0`), and `>=2` (`ambiguous`/`pending`, exit `2`) branches. | Direct retry with identical `request_id` deterministically returns the original `conversation.id` with zero tag-scanning or pagination latency. |
| Single-create & single-prompt-enqueue invariant | Adapter issues at most `1` `CreateConversation` per logical handoff unless explicitly reset after confirmed non-creation. | Server guarantees `created_count == 1` and `initial_prompt_enqueued_count == 1` across `commit_then_drop` + retry, and rejects payload mismatches on reused `request_id` with `0` side effects. |

## 3. Reproducible Verification

- **Public Release & Supply-Chain Attestation (`v0.1.0`, commit `db781f5`)**: Release `https://github.com/baton-relay/baton-relay/releases/tag/v0.1.0` (CI run `46798683589`, 6-matrix Ubuntu/macOS/Windows x Python 3.10/3.12; Release run `46799121857`) publishes `antigravity-plugin.zip`, `baton-relay.zip`, `baton.pyz`, and `SHA256SUMS` with SLSA Build Provenance. From the repository root: `gh attestation verify dist/antigravity-plugin.zip --repo baton-relay/baton-relay`, `python3 -B scripts/build_pyz.py --verify dist/baton.pyz`, and `python3 -B scripts/build_dist.py --verify`.
- **Install, Dual-Mode Validation & Contract Suite (`v0.1.1`)**: Native install via `agy plugin install https://github.com/baton-relay/baton-relay` (or unpack `antigravity-plugin.zip`, run `python3 -B scripts/validate_plugin.py --mode dist --json ./antigravity-plugin` [bare `agy plugin validate --strict --json`, `0` errors, `0` warnings], and `agy plugin install ./antigravity-plugin`; from the multi-tool repository root run `python3 -B scripts/validate_plugin.py --mode source --json .`); cross-host setup across `6` named hosts (`antigravity`, `claude`, `codex`, `gemini`, `dsh`, `cursor`) plus `generic`/`auto` via `python3 -B scripts/install.py --host <host> --dry-run --json`, `--json`, and `--verify --json`; `95` contract tests (including OS-shell `hooks.json` bootstrap and `commit_then_drop` reconcile CLI coverage) pass cleanly.
- **Offline Tamper & Drift Demo**: From the repository root run `python3 -B dist/baton.pyz demo` (or beside the standalone release asset run `python3 -B baton.pyz demo`): offline temp Git repo, `~1.1 s`, demonstrating `ARTIFACT_DRIFT` SHA-256 interception and 128-bit untrusted-data fencing.
- **Benchmark Replay & Audit Trail**: From the repository root run `python3 -B bench/harness.py --mode replay` (`252` synthetic events); full P2/P3A/P3B (`108` distinct scored trials), `36`-pair downside tables, and 4-ecosystem parity data are in `BENCHMARKS.md` Section 4 and `bench/results/live_summary_v1.json`, with live host boundaries in `INSTALL.md` Section 4.
- **License**: Apache-2.0 (`LICENSE`, `NOTICE`).
