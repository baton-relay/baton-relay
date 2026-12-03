# RFC: Native Clean-Window Session Handoff Primitives for Antigravity

- **Status**: Proposed (Reference Implementation `v0.1.0` at `db781f5`, Apache-2.0)
- **Target**: Antigravity Platform & Plugin SDK Team
- **Repository & Release**: `https://github.com/baton-relay/baton-relay` (`v0.1.0`, SLSA Build Provenance attested; 5-host live-verification matrix in `INSTALL.md` Section 4)
- **Reference Plugin**: `agy plugin install https://github.com/baton-relay/baton-relay`, or extract `antigravity-plugin.zip` and run `agy plugin install ./antigravity-plugin` (`agy plugin validate --strict --json`: `0` errors, `0` warnings on `agy 1.5.15`)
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

Building the `v0.1.0` reference plugin over Antigravity's `product.v1.ConversationService` RPCs and lifecycle hooks (verified via strict plugin validation, adapter contract tests, and unassisted single-session parity) exposed four concrete platform gaps; our `Stop` adapter also reads extension fields `autoRelayEnabled` and `model` beyond the minimal documented hook payload:

### Gap 1: Server-Side `request_id` Idempotency on `CreateConversation`

- **Current limitation**: `CreateConversation` has no idempotency field. If a local HTTP+JSON RPC times out or drops the response after server-side creation, the caller cannot distinguish an uncreated session from a lost response. The plugin currently writes a SQLite WAL intent row and uses a tested tag-based recovery helper that attaches an immutable `metadata.tags` token and paginates `ListConversations(parentConversationId="", includeArchived=true)`, leaving an ambiguity window if reconciliation is interrupted.
- **Proposal**: Add an optional Google AIP-155 `string request_id` (`requestId` on the wire) to `CreateConversationRequest`. Within a documented retention window (candidate: 24 hours), an identical authorized retry returns the same `conversation.id` and enqueues the initial prompt at most once; conflicting payloads under the same `request_id` are rejected.

### Gap 2: Deferred Post-`Stop` Dispatch Contract & `PLUGIN_DATA` Concurrency Semantics

- **Current limitation**: `Stop` hooks run synchronously in the host lifecycle (with `terminationReason` and `fullyIdle` already documented in the `Stop` payload). Waiting inside `Stop` for target creation risks UI stalls or hook timeouts, so the adapter bounds per-RPC transport timeouts to `0.05-2.0 s` and maintains four-domain SQLite WAL CAS leases across concurrent hook processes over `PLUGIN_DATA` (separate from the external `HopWatchdog` process-tree guard used by generic headless runners).
- **Proposal**: Allow `Stop` to return a deferred handoff request that yields a durable operation ID with an observable outcome, bound to the source turn. Make the final source check (`RUN_STATE_IDLE`, uncanceled, and no newer turn) atomic with dispatch commitment, recheck authorization against the target project and environment at commitment time, and carry only delegable permissions (excluding one-time source approvals). Document concurrency guarantees for `PLUGIN_DATA` across parallel hook invocations.

### Gap 3: Programmatic Context Occupancy & Nullable Effective Compaction Threshold

- **Current limitation**: On `agy 1.5.15`, `/context` thresholds and `AGY_CLI_AUTO_COMPACT_OVERRIDE` are documented in release notes, but `PostInvocation` token telemetry is optional and gives plugins no programmatic top-level input occupancy or resolved compaction threshold, nor can plugins distinguish compaction disabled from threshold unavailable. Host conventions also vary across Codex (`inclusive`), DeepSeek (`exclusive`), Claude Code (`input + cached + cache_creation`), and Gemini CLI (`promptTokenCount`, `included_in_input`, `separate_input`), with step indices split across `stepIdx` and `step_index`.
- **Proposal**: Emit minimal standardized `PostInvocation` fields: `inputOccupancyTokens`, `usageScope` (`SINGLE_TURN` | `CUMULATIVE`), `cacheSemantics` (`INCLUDED_IN_INPUT` | `EXCLUDED_FROM_INPUT`), nullable `compactionThresholdTokens` paired with `compactionState` (`ENABLED` | `DISABLED` | `UNAVAILABLE`) and `windowMode`, canonical `stepIdx`, `parentConversationId`, and `nestingDepth`. Handoff threshold policy (`Q/I/C/M`) remains in the plugin layer.

### Gap 4: Scoped `validate --strict` Suppression for Root `AGENTS.md`

- **Current limitation**: Antigravity documents manifest precedence (`.antigravity-plugin/plugin.json` over root `plugin.json`) and exposes `agy plugin validate --json`, yet on `agy 1.5.15` a root-level `AGENTS.md` produces a warning under `agy plugin validate --strict` and prevents a `0`-error, `0`-warning check.
- **Proposal**: Expose a stable warning code for recognized cross-tool root files and support opt-in warning suppression scoped solely to root `AGENTS.md` under `agy plugin validate --strict`, keeping strict behavior unchanged for all other warnings and all errors.

**Compatibility**: Deferred dispatch requires an advertised host capability and explicit opt-in; older hosts continue to support manual resume.  
**Non-goals**: Plugin handoff thresholds, cross-provider token pricing, and general-purpose transactional storage are outside this proposal.

### Platform Conformance Contract (Proposed)

- **Lost response (Gap 1).** Record the committed `conversation.id` and drop the `CreateConversation` response. Within the documented retention window, retry the identical authorized request with the same `request_id`. The retry returns the recorded ID. Exactly one conversation exists for that request and its initial prompt is enqueued once. A different prompt under that `request_id` is rejected without further effects.
- **Deferred handoff (Gap 2).** After `Stop` returns and before dispatch commits, separately cancel the source turn, start a newer turn, or revoke target authorization. Each operation reaches a terminal outcome without creating a target conversation. The uninterrupted, authorized control creates one target. An unused one-time UI approval from the source cannot authorize the protected action there.

## 3. Reproducible Verification

- **Public Release & Supply-Chain Attestation (`v0.1.0`, commit `db781f5`)**: Release `https://github.com/baton-relay/baton-relay/releases/tag/v0.1.0` (CI run `46798683589`, 6-matrix Ubuntu/macOS/Windows x Python 3.10/3.12; Release run `46799121857`) publishes `antigravity-plugin.zip`, `baton-relay.zip`, `baton.pyz`, and `SHA256SUMS` with SLSA Build Provenance. From the repository root: `gh attestation verify dist/antigravity-plugin.zip --repo baton-relay/baton-relay`, `python3 -B scripts/build_pyz.py --verify dist/baton.pyz`, and `python3 -B scripts/build_dist.py --verify`.
- **Install, Validation & Contract Suite**: Native install via `agy plugin install https://github.com/baton-relay/baton-relay` (or unpack `antigravity-plugin.zip` then run `agy plugin validate --strict --json ./antigravity-plugin` and `agy plugin install ./antigravity-plugin`); cross-host setup across `6` named hosts (`antigravity`, `claude`, `codex`, `gemini`, `dsh`, `cursor`) plus `generic`/`auto` via `python3 -B scripts/install.py --host <host> --dry-run --json`, `--json`, and `--verify --json`; `85` contract tests pass across all 6 CI matrices.
- **Offline Tamper & Drift Demo**: From the repository root run `python3 -B dist/baton.pyz demo` (or beside the standalone release asset run `python3 -B baton.pyz demo`): offline temp Git repo, `~1.1 s`, demonstrating `ARTIFACT_DRIFT` SHA-256 interception and 128-bit untrusted-data fencing.
- **Benchmark Replay & Audit Trail**: From the repository root run `python3 -B bench/harness.py --mode replay` (`252` synthetic events); full P2/P3A/P3B (`108` distinct scored trials), `36`-pair downside tables, and 4-ecosystem parity data are in `BENCHMARKS.md` Section 4 and `bench/results/live_summary_v1.json`, with live host boundaries in `INSTALL.md` Section 4.
- **License**: Apache-2.0 (`LICENSE`, `NOTICE`).
