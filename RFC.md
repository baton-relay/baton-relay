# RFC: Native Clean-Window Session Handoff Primitives for Antigravity

- **Status**: Proposed (External Reference Implementation Available)
- **Target**: Antigravity Platform & Plugin SDK Team
- **Reference Implementation**: `baton-relay` (`dist/antigravity-plugin.zip`, `agy plugin validate --strict --json`: 0 errors, 0 warnings)
- **Offline Reproducible Benchmark**: `bench/results/handoff_events_v1.jsonl` (`python3 -B bench/harness.py --mode replay`)

## 1. Problem Statement & Paradigm Shift

Long-horizon software engineering tasks routinely exceed a single comfortable context horizon. Relying solely on passive in-thread `/compact` summarization introduces three structural failure modes observed across multi-stage engineering workflows:

1. **Constraint & artifact decay**: Repeated lossy summaries drop early invariants, line-level diagnostic pointers, and exact file revisions.
2. **Silent workspace drift**: Neither `/compact` nor manual `/clear` verifies whether tracked artifacts or Git `HEAD` mutated out of band before the next turn resumes.
3. **Unnecessary context bloat**: Re-reading large logs or source files after compaction inflates both peak context occupancy and total billed tokens.

We propose complementing in-thread compaction with an explicit **Clean-Window Handoff ("Baton Relay")** primitive: freeze working state at a stage boundary or lookahead horizon into a strict, immutable `<= 4096 B` six-section checkpoint paired with full SHA-256 artifact digests and bounded `--focus` slices, then dispatch a clean top-level conversation with zero prior transcript baggage.

In our zero-pollution paired synthetic SWE benchmark (`3` tasks x `12` paired seeds x `7` arms = `252` events, `origin="synthetic"`, `usage_kind="synthetic_token_model"`), structured clean-window relay achieves `1.000` pass rate (`36/36`), `1.000` drift block rate, `614 B` mean re-read (vs. `75,411 B` for `native_compact` and `continuous`), and `92,024` mean peak context tokens (vs. `115,009` for `native_compact` and `154,765` for `continuous`), while `native_compact` achieves `0.333` (`12/36`) and `continuous` achieves `0.306` (`11/36`).

We further validated ceiling-adaptive clean-window relay (`T2`) in live dual-engine real-agent studies (`Codex CLI` and `DeepSeek CLI`, `120` scheduled slots / `108` unique live executions across `cache-refactor` and `journal-migration`, graded by 5 held-out tests and frozen-file checks; full tables in `BENCHMARKS.md` Section 4). Across all `106` passing unique runs (the only `2` non-passing runs were expected `900 s` timeouts of baseline `C0` on Codex at `C = 64,000` after `38-40` native compactions): (1) under `C = 96,000` (Study P2, `48/48`), `T2` eliminates all `15.0-18.3` Codex and `3.0` DeepSeek native compactions while cutting Codex billed input by `60.6%-65.1%` and uncached input by `79.8%-80.1%`; (2) sweeping host ceilings `C in {64k, 96k, 128k}` (Study P3A), ceiling-blind fixed `120k` relay (`T1`) still collides with `C = 64,000` (`15.5` Codex / `6.5` DeepSeek compactions), whereas `T2` stays strictly inside `64k` (`56.1k` / `55.1k` peak) with `0.00` compactions on both engines; and (3) sweeping quality budget `Q in {50k, 90k, 120k, 160k}` against unconstrained `400k` `continuous` and matched-budget `host-auto` (Study P3B, `36/36`), `T2` cuts peak context by `52.6%-75.6%` and billed input by `31.2%-60.8%` vs. `continuous`, eliminates compaction across every cell, and cuts uncached input by `24.7%-81.4%` vs. matched `host-auto`. These live findings directly motivate Gap 3 below: ceiling-adaptive lookahead depends on unambiguous single-turn occupancy telemetry from the host.

## 2. Four Concrete Platform Gaps Identified While Building the Reference Plugin

Implementing `baton-relay` strictly over Antigravity's documented `product.v1.ConversationService` RPCs and five lifecycle hooks exposed four concrete platform gaps that currently require complex client-side workarounds:

### Gap 1: Server-Side `idempotencyKey` on `CreateConversation`

- **Current limitation**: `CreateConversation` has no `idempotencyKey` field. If a local HTTP+JSON RPC times out or drops the response after server-side creation, the plugin cannot distinguish "never created" from "created but response lost." Today our adapter must persist an intent row, attach an immutable `metadata.tags` correlation token, and paginate `ListConversations(parentConversationId="", includeArchived=true)` to reconcile -- leaving a fragile ambiguity window if reconciliation is interrupted.
- **Proposal**: Add an optional `string idempotency_key` (scoped per workspace/user with bounded TTL, e.g., 24 hours) to `CreateConversationRequest` so retries return the existing `conversation_id` deterministically with zero duplicate sessions.

### Gap 2: Non-Blocking Cross-Session Dispatch Contract & Transactional `PLUGIN_DATA`

- **Current limitation**: `Stop` and `PreInvocation` hooks run synchronously in the host lifecycle. Attempting to wait for source `RUN_STATE_IDLE` or target session acknowledgment inside `Stop` risks blocking the host UI or hitting hook timeouts; meanwhile concurrent hook invocations share `PLUGIN_DATA` without host-level locking primitives, forcing plugins to build custom SQLite WAL leases and short-timeout (`<= 2.0 s`) best-effort spawns.
- **Proposal**: Provide (a) an explicit host-managed asynchronous handoff action returned from `Stop` (executed by the host once the source session transitions cleanly to `RUN_STATE_IDLE` with `terminationReason == "NO_TOOL_CALL"` and `fullyIdle == true`), and (b) documented concurrency guarantees for `PLUGIN_DATA` across parallel hook processes.

### Gap 3: Unambiguous Context Waterline Semantics & Unified Event Metadata

- **Current limitation**: Hook telemetry payloads across hosts and versions vary in whether `input_tokens` already includes `cached_tokens`, whether counts represent single-turn occupancy or cumulative session billing, and whether tool events expose `stepIdx` vs. `step_index`. Ambiguous accounting causes either false early handoffs or missed context limits.
- **Proposal**: Standardize hook telemetry fields with explicit `usageScope` (`SINGLE_TURN` | `CUMULATIVE`), `cacheSemantics` (`INCLUDED_IN_INPUT` | `EXCLUDED_FROM_INPUT`), canonical `stepIdx`, and top-level/subagent `parentConversationId` + `nestingDepth` metadata so plugins can run accurate slope lookahead without heuristics.

### Gap 4: Multi-Tool Repository Discovery & Open Agent Skills Alignment

- **Current limitation**: `.antigravity-plugin/plugin.json` shadows root `plugin.json`, while cross-tool repositories also carry `skills/<name>/SKILL.md` (Agent Skills standard) and companion host manifests (e.g., `.claude-plugin/`). Strict plugin validation benefits from explicit alignment with multi-host repository layouts and progressive T0/T1/T2 skill packaging.
- **Proposal**: Document canonical root discovery precedence between `plugin.json`, `hooks.json`, and `skills/*/SKILL.md`, and support an explicit allowlist or warning-scoping mechanism in `agy plugin validate --strict` for verified companion cross-tool manifests.

## 3. Verification Artifacts Ready for Evaluation

- **Installable Plugin Bundle**: `dist/antigravity-plugin.zip` (deterministic build, verified via `agy plugin validate --strict --json`, zero third-party dependencies).
- **60-Second Tamper Demo**: `python3 -B baton.pyz demo` (offline, isolated temp Git repo, `~1.1 s`).
- **Benchmark Replay**: `python3 -B bench/harness.py --mode replay` (deterministic verification of all `252` synthetic SWE events).
- **Live Dual-Engine Studies**: Full paired tables for Study P2 (`48/48`), Study P3A (`34/36` + `2` expected `C = 64k` baseline timeouts), and Study P3B (`36/36`) across Codex CLI and DeepSeek CLI are documented in `BENCHMARKS.md` Section 4.
- **License**: Apache-2.0 (`LICENSE`, `NOTICE`), compatible with upstream adoption and reference packaging.
