# RFC: Native Clean-Window Session Handoff Primitives for Antigravity

- **Status**: Proposed (Public Reference Implementation `v0.1.0` Live)
- **Target**: Antigravity Platform & Plugin SDK Team
- **Repository & Release**: `https://github.com/baton-relay/baton-relay` (`v0.1.0`, Apache-2.0, 6-matrix CI green on Ubuntu/macOS/Windows x Python 3.10/3.12, SLSA Build Provenance attested)
- **Reference Plugin**: `agy plugin install https://github.com/baton-relay/baton-relay` or `antigravity-plugin.zip` (`agy plugin validate --strict --json`: `0` errors, `0` warnings on `agy 1.5.15`)
- **Offline Reproducible Benchmark**: `bench/results/handoff_events_v1.jsonl` (`python3 -B bench/harness.py --mode replay`) & `bench/results/live_summary_v1.json`

## 1. Problem Statement, Paradigm Shift & Live Evidence

Long-horizon software engineering tasks routinely exceed a single comfortable context horizon. Relying solely on passive in-thread `/compact` summarization introduces three structural failure modes observed across multi-stage engineering workflows:

1. **Constraint & artifact decay**: Repeated lossy summaries drop early invariants, line-level diagnostic pointers, and exact file revisions.
2. **Silent workspace drift**: Neither `/compact` nor manual `/clear` verifies whether tracked artifacts or Git `HEAD` mutated out of band before the next turn resumes.
3. **Unnecessary context bloat**: Re-reading large logs or source files after compaction inflates both peak context occupancy and total billed tokens.

We propose complementing in-thread compaction with an explicit **Clean-Window Handoff ("Baton Relay")** primitive: freeze working state at a stage boundary or ceiling-adaptive lookahead horizon into a strict, immutable `<= 4096 B` six-section checkpoint paired with full SHA-256 artifact digests, bounded `--focus` slices, and 128-bit random untrusted-data fencing, then dispatch a clean top-level conversation with zero prior transcript baggage.

- **Synthetic SWE benchmark (`252` paired events)**: Across `3` tasks x `12` seeds x `7` arms (`origin="synthetic"`, `usage_kind="synthetic_token_model"`), structured clean-window relay achieves `1.000` pass rate (`36/36`), `1.000` drift block rate, `614 B` mean re-read (vs. `75,411 B` for `native_compact` and `continuous`), and `92,024` mean peak context tokens (vs. `115,009` for `native_compact` and `154,765` for `continuous`), while `native_compact` achieves `0.333` (`12/36`) and `continuous` achieves `0.306` (`11/36`).
- **Live dual-engine studies (`108` unique executions) & 36-seed downside audit**: Across `Codex CLI` and `DeepSeek CLI` (`120` scheduled slots / `108` unique runs on `cache-refactor` and `journal-migration`, graded by 5 held-out tests and frozen-file checks; full tables in `BENCHMARKS.md` Section 4), `106/108` runs pass (the only `2` failures are expected `900 s` timeouts of baseline `C0` on Codex at `C = 64,000` after `38-40` native compactions):
  - Under `C = 96,000` (Study P2, `48/48`), ceiling-adaptive `T2` eliminates all `15.0-18.3` Codex and `3.0` DeepSeek compactions while cutting Codex billed input by `60.6%-65.1%` and uncached input by `79.8%-80.1%`.
  - Sweeping ceilings `C in {64k, 96k, 128k}` (Study P3A), fixed `120k` relay (`T1`) still collides with `C = 64k` (`15.5` Codex / `6.5` DeepSeek compactions), whereas `T2` stays strictly inside `64k` (`56.1k` / `55.1k` peak) with `0.00` compactions.
  - Across all `36` unique paired live seeds (`T2` vs. `C0`/`host-auto`), `T2` wins `36/36` on zero compactions (`0` vs. `1-40`), `36/36` on uncached input (worst single seed `-10.8%`, up to `-81.4%`), `34/36` on peak context (`-52.6%` to `-75.6%` vs. `continuous`), and `34/36` on effective API cost at `0.10x` cache discount (up to `-79.6%`).
- **4-ecosystem (6-client) parity including Antigravity Desktop & `AGY CLI`**: Single-session `journal-migration` parity runs (`seed = 20261126`, `5/5` tests, byte-identical `routes.json` SHA-256 across all 6 clients) show that even Antigravity Desktop and `AGY CLI` (`~10.3 KB` moderate truncation from `20.8k-22.3k` base) still reach `124.3k-127.6k` task peak (`127.6k-141.1k` full session) and `2.12M-2.30M` billed input (`1.25x-1.36x` vs. full-output `Codex baton T2 Q=120k` at `89.6k` peak / `1.70M` billed), confirming truncation is orthogonal to clean-window resets.
- **5-host live-verification footprint (`v0.1.0`)**: Beyond Antigravity (`agy 1.5.15`, Desktop & AGY CLI parity), Codex (CLI & Desktop), and DeepSeek (`dsh` CLI & Desktop), `v0.1.0` completed live-host verification on **Claude Code (`2.1.330`, Plan OAuth, `C0-C4` + `R3` 2-hop T2 & exact T1/T2 3-part cache parity)** and **Gemini CLI (`0.71.1`, `G1-G4` PASS: skill discovery, `AfterModel` `promptTokenCount` persistence, 2-hop T2 relay, and `2.69s` watchdog kill-tree; excludes the 108-trial CLI benchmark)**.

## 2. Four Concrete Platform Gaps Identified While Building the Reference Plugin

Implementing `baton-relay` strictly over Antigravity's documented `product.v1.ConversationService` RPCs and five lifecycle hooks exposed four concrete platform gaps that currently require complex client-side workarounds:

### Gap 1: Server-Side `idempotencyKey` on `CreateConversation`

- **Current limitation**: `CreateConversation` has no `idempotencyKey` field. If a local HTTP+JSON RPC times out or drops the response after server-side creation, the plugin cannot distinguish "never created" from "created but response lost." Today our adapter must persist a SQLite WAL intent row, attach an immutable `metadata.tags` correlation token, and paginate `ListConversations(parentConversationId="", includeArchived=true)` to reconcile, leaving a fragile ambiguity window if reconciliation is interrupted.
- **Proposal**: Add an optional `string idempotency_key` (scoped per workspace/user with bounded TTL, e.g., 24 hours) to `CreateConversationRequest` so retries return the existing `conversation_id` deterministically with zero duplicate sessions.

### Gap 2: Non-Blocking Cross-Session Dispatch Contract & Transactional `PLUGIN_DATA`

- **Current limitation**: `Stop` and `PreInvocation` hooks run synchronously in the host lifecycle. Attempting to wait for source `RUN_STATE_IDLE` or target session acknowledgment inside `Stop` risks blocking the host UI or hitting hook timeouts; meanwhile concurrent hook invocations share `PLUGIN_DATA` without host-level locking primitives, forcing plugins to build custom four-domain SQLite WAL CAS leases, short-timeout (`<= 2.0 s`) best-effort spawns, and external zero-daemon `HopWatchdog` process-tree guards for headless runners.
- **Proposal**: Provide (a) an explicit host-managed asynchronous handoff action returned from `Stop` (executed by the host once the source session transitions cleanly to `RUN_STATE_IDLE` with `terminationReason == "NO_TOOL_CALL"` and `fullyIdle == true`), and (b) documented concurrency guarantees for `PLUGIN_DATA` across parallel hook processes.

### Gap 3: Unambiguous Context Waterline Semantics & Compaction Ceiling Metadata

- **Current limitation**: On `agy 1.5.15`, `PostInvocation` token telemetry is optional and the internal auto-compact ceiling `C` is undocumented (`antigravity-1m` remains provisional). Across live-verified hosts, payload semantics diverge sharply: Codex (`inclusive`), DeepSeek (`exclusive`), Claude Code (3-part `input + cached + cache_creation`), and Gemini CLI (`0.71.1` `AfterModel` `promptTokenCount` with `cache_semantics="included_in_input"` and `window_mode="separate_input"`), while tool events split between `stepIdx` and `step_index`. Ambiguous accounting causes false early handoffs or silent ceiling collisions.
- **Proposal**: Standardize hook telemetry fields with explicit `usageScope` (`SINGLE_TURN` | `CUMULATIVE`), `cacheSemantics` (`INCLUDED_IN_INPUT` | `EXCLUDED_FROM_INPUT`), host compaction ceiling (`compactionCeilingTokens` and `windowMode`), canonical `stepIdx`, and top-level/subagent `parentConversationId` + `nestingDepth` metadata so ceiling-adaptive `Q/I/C/M` lookahead runs without provisional heuristics.

### Gap 4: Multi-Tool Repository Discovery & Open Agent Skills Alignment

- **Current limitation**: `.antigravity-plugin/plugin.json` shadows root `plugin.json`, while multi-host Agent Skills repositories also carry `skills/<name>/SKILL.md`, companion host manifests (e.g., `.claude-plugin/`), and cross-tool root guidance files. Live validation on `agy 1.5.15` further showed that even a root-level `AGENTS.md` triggers strict validation warnings under `agy plugin validate --strict`, forcing removal from the repository root to preserve `0` errors and `0` warnings.
- **Proposal**: Document canonical root discovery precedence across `plugin.json`, `hooks.json`, `skills/*/SKILL.md`, and `AGENTS.md`, and support an explicit allowlist or warning-scoping mechanism in `agy plugin validate --strict` for verified companion cross-tool manifests and Agent Skills layouts.

## 3. Verification Artifacts Ready for Evaluation

- **Public Release & Supply-Chain Attestation (`v0.1.0`)**: `https://github.com/baton-relay/baton-relay/releases/tag/v0.1.0` ships `antigravity-plugin.zip`, `baton-relay.zip`, `baton.pyz`, and `SHA256SUMS` with SLSA Build Provenance (`gh attestation verify dist/antigravity-plugin.zip --owner baton-relay`) and zero-execution local rebuild checks (`python3 -B scripts/build_pyz.py --verify dist/baton.pyz` and `python3 -B scripts/build_dist.py --verify`).
- **One-Command Install & Contract Suite**: Install natively via `agy plugin install https://github.com/baton-relay/baton-relay` or across 8 hosts via zero-dependency `python3 -B scripts/install.py --host <host> --dry-run` / `--verify` (`85` contract tests passing across 6 CI matrices).
- **60-Second Tamper Demo**: `python3 -B baton.pyz demo` (offline, isolated temp Git repo, `~1.1 s`, demonstrating `ARTIFACT_DRIFT` SHA-256 interception and 128-bit untrusted-data fencing).
- **Benchmark Replay & Live Audit Trail**: `python3 -B bench/harness.py --mode replay` (`252` synthetic SWE events), plus full P2/P3A/P3B (`108` live runs), `36`-seed worst-case bounds, and `4`-ecosystem / `6`-client parity tables in `BENCHMARKS.md` Section 4 and live Claude Code / Gemini CLI boundaries in `INSTALL.md` Section 4.
- **License**: Apache-2.0 (`LICENSE`, `NOTICE`), compatible with upstream adoption and reference packaging.
