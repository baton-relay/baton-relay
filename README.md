<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg">
    <img alt="Baton Relay - Deterministic Clean-Window Handoff" src="docs/assets/banner-light.svg" width="760">
  </picture>
</div>

Deterministic session handoff, full SHA-256 artifact verification, and bounded context-horizon relay for long-running software engineering agents.

Baton Relay combines two-tier lookahead (proactive strategic stage handoffs via `baton_plan` `exit_gate` around `~70k` below the monitor band, plus adaptive tactical slope lookahead in the `75k-100k` band when `H <= 3`) to replace lossy in-thread summarization with explicit, immutable checkpoints (`<= 4096 B`) handed off into a clean top-level context window. All state, leases, and snapshots stay outside target repositories in a user-local state directory (`BATON_STATE_DIR` or `PLUGIN_DATA`).

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-clean-window-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-clean-window-light.svg">
    <img alt="Clean-Window Two-Tier Lookahead Relay (Strategic Plan and Tactical Slope) vs Auto-Compaction" src="docs/assets/fig-clean-window-light.svg" width="900">
  </picture>
</div>

## Prerequisites

- Python `3.10+` (standard library only; zero third-party runtime dependencies)
- Git `2.30+` available on `PATH`

## 60-Second Offline Tamper-Guard Demo

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-tamper-demo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-tamper-demo-light.svg">
    <img alt="60-Second Offline Tamper-Guard Flow" src="docs/assets/fig-tamper-demo-light.svg" width="900">
  </picture>
</div>

Run the self-contained verification demo inside an isolated temporary directory (zero API keys, zero model calls, zero edits to your current repository):

```bash
# From a source checkout
python3 -B skills/baton-relay/scripts/baton.py demo

# From a release zipapp bundle (Linux / macOS)
python3 -B baton.pyz demo

# From a release zipapp bundle (Windows)
py -3 -B baton.pyz demo
```

What this verifies end to end:

1. Initializes an isolated Git worktree, creates a two-stage baton plan, and packs a canonical six-section snapshot (`<= 4096 B`) with a tracked file full SHA-256 digest and a streaming `src/cache_keys.py#L1-L10` focus slice.
2. Mutates `src/cache_keys.py` **without moving Git `HEAD`**, then runs `resume` and asserts explicit `ARTIFACT_DRIFT` rejection (`exit 4`) while keeping the handoff unclaimed (`status: "ready"`).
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

## Two Suites, One Deterministic Core

Baton Relay publishes two host-ready packages built from the same zero-dependency core (`src/baton_core/`):

- **Antigravity Native Plugin (`dist/antigravity-plugin.zip`)**: Integrates official Connect HTTP+JSON `product.v1.ConversationService` RPCs and five lifecycle hooks (`SessionStart`, `PreToolUse`, `PreInvocation`, `PostInvocation`, `Stop`) with strict loopback transport, four-domain SQLite leasing, and fail-closed reconciliation.
- **Universal Cross-Platform Skill (`dist/universal-skill/baton-relay.zip`)**: Follows the open Agent Skills specification (`skills/baton-relay/SKILL.md`) with progressive T0 (CLI), T1 (non-blocking lifecycle hooks), and T2 (explicit headless outer loop) adapters.

Git keeps zero `.pyz` binaries. Source checkouts sync readable standard-library modules into `skills/baton-relay/scripts/baton_core/` under CI byte-equality checks, while GitHub Releases embed the byte-identical deterministic `baton.pyz` across both archives and the standalone zipapp.

## Installation (Verified & Locked Paths)

Verify checksums and GitHub Artifact Attestations before running release downloads (see [INSTALL.md](INSTALL.md) for full instructions and dual-install deduplication).

### Antigravity Native Plugin (Verified on `agy 1.5.15`)

```bash
# Offline verified local bundle install (after extracting dist/antigravity-plugin.zip)
agy plugin install ./antigravity-plugin

# Repository URL template (enable once published to your GitHub org/repo)
agy plugin install https://github.com/baton-relay/baton-relay
```

Validate the unpacked plugin bundle strictly with zero errors and zero warnings:

```bash
agy plugin validate --strict --json ./dist/antigravity-plugin
```

### Universal Skill & Multi-Host Templates

```bash
# Offline verified universal skill bundle (extracts baton-relay/SKILL.md + scripts/baton.pyz)
unzip dist/universal-skill/baton-relay.zip -d ./baton-relay-skill
python3 -B ./baton-relay-skill/baton-relay/scripts/baton.pyz --json version

# Version-pinned open skills CLI template (pin CLI_VERSION and FULL_COMMIT_SHA)
npx skills@<CLI_VERSION> add \
  https://github.com/baton-relay/baton-relay/tree/<FULL_COMMIT_SHA>/skills/baton-relay \
  --skill baton-relay --global
```

> [!WARNING]
> **Claude Code — Experimental / Not Live-Tested — Use with Caution:** The Claude Code plugin template (`.claude-plugin/`), T1 hooks (`PreToolUse`, `Stop`), and T2 headless adapter (`--runner claude`) have **not** undergone end-to-end live-host verification in a real Claude Code environment; they pass offline contract tests only. Live host hook payloads, `transcript_path` tail schemas, or permission interactions may exhibit uncovered differences; use with caution in production environments. In `v0.1.0`, end-to-end live-host verification covers only **Antigravity**, **Codex CLI**, and **DeepSeek CLI (`dsh`)**.

```bash
# Claude Code plugin marketplace template (Experimental / Not Live-Tested — offline manifest verified only)
claude plugin marketplace add "baton-relay/baton-relay#v0.1.0"
claude plugin install baton-relay@baton-relay-tools
```

> Never pipe remote scripts into a shell. Always verify `SHA256SUMS` or rebuild `baton.pyz` locally from the tagged commit.

## Core Commands

```bash
# 1. Optional multi-stage baton plan (terminal states override auto-relay)
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json plan init --input-json '{
  "goal": "Migrate storage serializer safely",
  "batons": [
    {"id": "B1", "title": "Encoder", "exit_gate": "Unit tests green"},
    {"id": "B2", "title": "Rollout", "exit_gate": "Contract tests green"}
  ]
}'

# 2. Pack an immutable <= 4096 B six-section checkpoint snapshot
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json pack --input-json '{
  "goal": "Migrate cache keys to v2 prefix",
  "checkpoint": "Updated key builder and verified baseline unit tests",
  "decisions": ["Keep v2 prefix immutable across batons"],
  "artifacts": ["src/cache_keys.py"],
  "open_issues": ["Add fallback decoder edge test"],
  "next_actions": ["Run contract suite and verify digests"],
  "focus": "src/cache_keys.py#L1-L40"
}'

# 3. Inspect without claiming, or verify + atomically claim once
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json resume --inspect --id <handoff_id>
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json resume --id <handoff_id> --claimer-id session_2

# 4. Adaptive context-gate evaluation (Q / I / C / M unified policy)
python3 -B skills/baton-relay/scripts/baton.py --json gate \
  --profile codex-272k \
  --log-file usage.jsonl --cache-semantics inclusive --usage-scope single_turn
```

`gate --profile ... --json` emits `{"ok": true, "gate": ..., "policy": ...}` using `Q = 120,000` default quality budget, `M = 12,000` pack headroom, and `U = min(I, C)` (`hard = min(Q, K(U - M - 1))`, `soft = K((5 * hard) // 6)`, `lookahead = K((5 * hard) // 8)`), resolving CLI flags > `BATON_GATE_*` env > `<state_dir>/gate_policy.json` > trusted session metadata > `GATE_PROFILES`. Large-context hosts (`U >= 132,001`) keep `75K / 100K / 120K`, while tighter shared windows scale down (`shared-128k -> 51K / 69K / 83K`, `shared-64k -> 21K / 29K / 35K`). The example above uses the live-tested `codex-272k` profile (`--cache-semantics inclusive`); `--profile claude-200k` and `--profile claude-1m` (with `--cache-semantics excluded_from_input`) remain available as experimental optional profiles pending live-host verification. Under `t2_loop.py` (`BATON_T2_RUN_ID`), `pack --emit-t2-signal` writes `<state_dir>/signals/<workspace_key>/.handoff_ready.json` (`baton-signal/v1`) and returns `t2_signal_path` / `t2_signal_id`; optional in-hop watchdog flags (`--hop-timeout-seconds`, `--idle-timeout-seconds`, `--watermark-early-stop {off,hard_stop,soft_handoff}`, `--watermark-grace-seconds`, `--terminate-grace-seconds`, plus `--gate-profile` / `Q/I/C/M` overrides) bound hung or runaway headless hops with process-tree cleanup and zero background daemons.

## Comparison: Baton Relay vs. `/clear` and `/compact`

| Dimension | `/clear` (Manual Reset) | `/compact` (In-Thread Summary) | Baton Relay (`plan` + `pack` + `resume`) |
| --- | --- | --- | --- |
| Context window freshness | Fresh empty window | Same growing thread with lossy summary | Fresh top-level window from bounded `<= 4096 B` snapshot |
| Constraint retention | Relies on manual re-prompting | Early constraints decay across compactions | Explicit `Decisions` + `Next actions` carried deterministically |
| Silent file / Git drift detection | None | None | Blocks claim (`exit 4`) on full SHA-256, `HEAD`, or worktree drift |
| Large-file re-read overhead | Full file re-read in new session | Re-reads after summary drops line detail | Streaming `--focus` slice (`<= 60` lines) verified by slice SHA-256 |
| Duplicate dispatch prevention | None | N/A | Four-domain SQLite CAS lease + `ready -> in_progress` single claim |
| Repository hygiene | Clean | Clean | Zero files written inside target repository (`BATON_STATE_DIR`) |

## Snapshot Contract & Stable Exit Codes

Every packed handoff freezes two immutable files inside `$BATON_STATE_DIR/snapshots/<workspace_key>/`:

- **`<handoff_id>.md` (`<= 4096` UTF-8 bytes)**: Canonical six-section order (`Goal and checkpoint`, `Decisions`, `Artifacts`, `Open issues`, `Next actions`, `Provenance`). Deterministic trimming drops lower-priority tails first while guaranteeing `next_actions[0]` remains substantive and full 64-hex SHA-256 digests are never truncated.
- **`<handoff_id>.manifest.json` (`<= 16 KiB`, `baton-manifest/v1`)**: Records Git `HEAD` OID, branch, worktree dirty status, up to `16` tracked artifact digests, optional `--focus` slice digest (`<= 60` lines, `<= 2 MiB` scan cap), and plan terminal flags (`complete`, `awaiting_review`, `cancelled` always force `auto_relay_allowed: false`).

| Exit Code | Constant | Trigger Condition |
| ---: | --- | --- |
| `0` | `EXIT_OK` | Command completed and all verification gates passed |
| `1` | `EXIT_ERROR` | Unexpected runtime or transport failure |
| `2` | `EXIT_VALIDATION` | Schema violation, empty-shell snapshot, path escape, or missing record |
| `3` | `EXIT_AMBIGUOUS` | Multiple `ready` handoffs exist for the worktree; pass `--id` explicitly |
| `4` | `EXIT_DRIFT` | `ARTIFACT_DRIFT`, `GIT_HEAD_DRIFT`, or `GIT_WORKTREE_DRIFT` blocked claim |
| `5` | `EXIT_LEASE_CONFLICT` | `WORKTREE_DRIVER_MUTEX`, active lease contention, or clock regression |
| `6` | `EXIT_UNKNOWN_EFFECT` | Ambiguous external dispatch intent requires reconciliation |
| `7` | `EXIT_ALREADY_CLAIMED` | Handoff was already claimed (`in_progress`) or superseded |

## Four-Domain Coordination & Failure Degradation

| Ownership Domain | Guarantee & Fail-Closed Behavior |
| --- | --- |
| **Worktree** | Maps canonical resolved worktree path 1:1 to a random `workspace_key`; globally forbids concurrent `native` plugin automation and `t2` outer loop execution on the same worktree (`exit 5`). |
| **Session** | Binds `(workspace_key, host_namespace, host_profile, host_session_id)` with trusted-config precedence `native > t1 > t2`; never preempts an in-flight dispatch. |
| **Lease** | Uses short-transaction SQLite WAL CAS locks (`owner_token`, monotonic `generation`, `expires_at`); never holds DB locks across RPCs or child processes. Clock regression or expired pending intents halt for inspection rather than auto-spawning duplicates. |
| **Handoff Effect** | Persists an immutable `creation_tag` before calling `CreateConversation`, reconciles timeouts via paginated `ListConversations(parentConversationId="", includeArchived=true)`, and halts if multiple matches occur. |

## Performance & Latency Tiers

Cold subprocess Python startup and in-process verification are measured and reported separately. Baton Relay **does not claim `< 80 ms` cold CLI startup**.

Measured on Python `3.12.10` (`Windows-11-10.0.26300-SP0`, `AMD64`, fixture: `65,536 B` tracked artifact, `30`-line focus slice, `858 B` canonical snapshot) via `python3 -B scripts/bench_latency.py`:

| Tier | Measurement Scope | Samples (`n`) | `p50` (ms) | `p95` (ms) | `max` (ms) |
| --- | --- | ---: | ---: | ---: | ---: |
| Tier 1 | Pure core `resume_handoff(..., inspect_only=True)` | 30 | 148.55 | 160.20 | 168.67 |
| Tier 2 | In-process CLI `baton_core.cli.main(["resume", "--inspect"])` | 30 | 149.43 | 163.70 | 184.22 |
| Tier 3a | Cold Python subprocess (`skills/baton-relay/scripts/baton.py`) | 30 | 275.00 | 306.88 | 325.36 |
| Tier 3b | Cold Python subprocess (`dist/baton.pyz`) | 30 | 302.76 | 381.21 | 544.12 |
| Tier 4a | Full offline tamper demo (`baton.py demo`, temp Git repo) | 5 | 1068.58 | 1096.98 | 1101.97 |
| Tier 4b | Full offline tamper demo (`baton.pyz demo`, temp Git repo) | 5 | 1059.88 | 1074.93 | 1077.56 |

## Live Multi-Engine Benchmarks

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-live-benchmarks-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-live-benchmarks-light.svg">
    <img alt="Live Multi-Engine Agent Benchmarks" src="docs/assets/fig-live-benchmarks-light.svg" width="920">
  </picture>
</div>

Real coding-agent evaluations across **108 unique live CLI trials** (`120` scheduled slots, `106/108` passed `5/5` held-out tests with `0` frozen regressions and `0` missing telemetry fields; the only `2` non-passing trials were expected Codex `C0` timeouts under `C = 64k`) plus **6 unassisted Desktop/CLI parity runs across 4 AI families** (`journal-migration`, identical `routes.json` SHA-256 `da958daf...`, `5/5` held-out pass):

- **Tight-Ceiling Zero-Compaction Invariant (Study P3A, `C in {64k, 96k, 128k}`)**: Ceiling-adaptive `T2` holds `0.00` compactions across every ceiling on both **Codex CLI** and **DeepSeek CLI (`dsh`)**, keeping `C = 64k` peak context strictly below ceiling (`56.1k` / `55.1k`) and cutting billed input `-59.0%` vs `T1` on Codex and `-37.5%` vs `C0` on `dsh` (while Codex `C0` hits `38-40` compactions and times out past `900s`).
- **Quality Budget Pareto (Study P3B, `Q in {50k..160k}`)**: Across both engines, `baton (T2)` cuts peak occupancy `-52.6%` to `-75.6%` and billed input `-31.2%` to `-60.8%` vs unconstrained `continuous`, with `0` compactions and `-24.7%` to `-81.4%` uncached input vs matched `host-auto` (sharp Pareto knee at `Q = 120k` on Codex: `89.6k` peak, `1.70M` billed, `249.9s`).
- **Desktop / Client Parity & Quadratic Prefix Tax**: Across all 6 unassisted single-session runs (DeepSeek `dsh-desktop`, `OpenAI.Codex` Desktop, Anthropic `Claude Desktop Code`, Google `Antigravity Desktop`, and `AGY CLI`), full-window clients (`dsh-desktop`, `Codex Desktop`) match CLI `continuous` peak within `3%` (`265.4k`, `244.1k`) while billing `6.99M-8.78M` in-task (`9.23M` / `29.71M` full session after `+2.25M` / `+20.94M` post-task tail turns), and even output-truncating hosts exceed `120k` (`124.3k-130.9k`).

### Cross-Ecosystem Robustness: 4 AI Families (6 Clients) vs. Baton Relay

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-four-ai-robustness-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-four-ai-robustness-light.svg">
    <img alt="Cross-Ecosystem Robustness: 4 AI Families (6 Unassisted Clients) vs. Baton Relay" src="docs/assets/fig-four-ai-robustness-light.svg" width="920">
  </picture>
</div>

Client-side tool-output truncation and clean-window lookahead relay are **strictly orthogonal**: on identical `journal-migration` runs (`seed=20261126`, `24` batches / `108` shards / `653,760 B`, `5/5` held-out pass, `0` compactions), even aggressive `>30KB -> ~2KB` spill (`Claude Desktop Code`) or `~10.3KB` output caps (`Antigravity Desktop`, `AGY CLI`) only slow intra-thread growth, so every single-session client still crosses `120k` (`124.3k-265.4k` peak) and bills `1.25x-5.17x` (`2.12M-8.78M`) more input tokens than zero-truncation `Codex baton T2 (Q=120k)` (`89.6k` peak, `1.70M` billed). Baton Relay enforces a host-agnostic bounded horizon (`-27.9%` to `-66.2%` peak; `-19.9%` to `-80.6%` billed vs. all 6 cohorts) independent of model family, cache discount, or truncation policy.

| AI Family & Client (Model) | Output Truncation | Task Steps | Peak Context | Task Billed (vs. Codex T2) | Cache Hit | Elapsed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| DeepSeek `dsh-desktop 0.2.2-rc.5` (`deepseek-flash (high)`) | `None` (full in-window) | 60 (`130` full) | `265,377` (`352,118` full) | `8,776,707` (**`5.17x`**) | 97.22% | 142.3s |
| OpenAI `OpenAI.Codex` Desktop (`gpt-6.2-sol (high)`) | `None` (full in-window) | 54 (`63` full) | `244,055` (`254,341` full) | `6,985,307` (**`4.11x`**) | 96.32% | 208.1s |
| Anthropic `Claude Desktop Code` (`claude-opus-5-5`)* | `Aggressive` (`>30KB -> ~2KB` spill) | 32 (`34` full) | `130,897` (`132,727` full) | `3,334,005` (**`1.96x`**) | 97.31% | 717.2s |
| Google `Antigravity Desktop` (`gemini-4-neon-high`) | `Moderate` (`~10.3KB` cap) | 30 (`33` full) | `124,431` (`127,625` full) | `2,304,531` (**`1.36x`**) | 94.17% | 338.0s |
| Google `AGY CLI` (`gemini-4-neon-high`) | `Moderate` (`~10.3KB` cap) | 29 (`34` full) | `124,260` (`131,364` full) | `2,153,818` (**`1.27x`**) | 93.85% | 313.0s |
| Google `Antigravity Desktop` (`gemini-4-hydrogen-tiered-xhigh`) | `Moderate` (`~10.3KB` cap) | 29 (`36` full) | `127,614` (`141,114` full) | `2,119,959` (**`1.25x`**) | 93.55% | 188.0s |
| **Codex CLI `baton T2` (`Q=120k`)** | `None` (`0` truncation) | n/a | **`89,595`** | **`1,698,249`** (`1.00x`) | 84.40% | 249.9s |
| **DSH CLI `baton T2` (`Q=160k`)** | `None` (`0` truncation) | n/a | **`128,435`** | **`3,322,646`** (`-62.1%` vs DSH Desk) | 93.00% | 333.4s |

*`*` `Claude Desktop Code` (`claude-opus-5-5`) is measured strictly as an **unassisted single-session parity baseline only**; the Claude Code plugin template (`.claude-plugin/`), T1 hooks, and T2 headless adapter (`--runner claude`) remain **Experimental / Not Live-Tested (Offline Only) — Use with Caution**.*

### Worst-Case vs. Auto-Compaction (36 Paired Live Seeds & Offline Bounds)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-worst-case-vs-auto-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-worst-case-vs-auto-light.svg">
    <img alt="Worst-Case vs Auto-Compaction Across 36 Paired Live Seeds" src="docs/assets/fig-worst-case-vs-auto-light.svg" width="920">
  </picture>
</div>

Auditing every one of the **36 unique paired live seeds** (`18` Codex + `18` `dsh` across P2, P3A, and P3B; counting the `2` expected Codex `C = 64k` `C0` timeouts as `T2` wins) in `bench/results/live_summary_v1.json["worst_case_vs_auto"]` shows both the unconditional floor and the exact worst-case trade-offs (`effective_cost = uncached + alpha * (billed - uncached)`):

| Metric (`T2 < Auto`) | Overall Win Rate | Codex | DeepSeek (`dsh`) | Exact Worst-Case Bound |
| --- | ---: | ---: | ---: | --- |
| **Zero Compactions** | **36/36 (100.0%)** | 18/18 | 18/18 | `T2` `0` vs. Auto `1-40` (`2` Codex `64k` timeouts) |
| **Uncached Input** | **36/36 (100.0%)** | 18/18 | 18/18 | Worst cell mean `-17.5%`; worst seed `-10.8%` |
| **Eff. Cost `@0.10x` cache** | **34/36 (94.4%)** | 18/18 | 16/18 | Only `2` `dsh` seeds higher (`+5.8%`, `+14.8%`) |
| **Peak Context** | **34/36 (94.4%)** | 18/18 | 16/18 | Only `2` `dsh` P3B seeds higher (`+21.2%`, `+24.0%`) |
| **Eff. Cost `@0.25x` cache** | **32/36 (88.9%)** | 18/18 | 14/18 | Only `4` `dsh` seeds higher (max `+32.3%`) |
| **Raw Billed Input** | **30/36 (83.3%)** | 18/18 | 12/18 | Codex `18/18`; all `6` inversions are `dsh`-only (max `+50.1%`) |
| **Wall-Clock Time** | **21/36 (58.3%)** | 16/18 | 5/18 | Codex `16/18` faster; `dsh` trades hop cold-start (worst mean `+57.9%`) |

- **Codex worst mean cell (`P3A C=128k journal-migration`)**: `T2` still beats `C0` on every metric (`-43.4%` peak, `-32.1%` billed, `-53.1%` uncached, `-45.5%` eff `@0.10x`, `-1.1%` time; worst single seed `s27` still `-45.8%` peak, `-32.7%` billed, `-43.3%` eff `@0.10x`, `+7.3%` time).
- **DeepSeek (`dsh`) worst inversions**: Worst billed mean cell (`P3B Q=90k journal-migration`) bills `+36.3%` raw (`+2.0%` eff `@0.10x`, `+6.9%` peak, `+22.4%` time) while cutting uncached input `-28.8%` with `0` vs `4.0` compactions; worst latency mean cell (`P2 C=96k cache-refactor`) adds `+57.9%` wall time (`443.7s` vs `281.0s`, `+7.4%` raw billed) while cutting peak `-27.5%`, uncached `-17.5%`, and eff `@0.10x` `-5.4%`. See [BENCHMARKS.md](BENCHMARKS.md#45-worst-case-vs-auto-compaction-analysis-36-paired-live-seeds--offline-bounds) for extreme single-seed, degraded `T1 @ C=64k`, and offline worst-vs-best bounds.

## Offline Synthetic SWE Benchmark Summary

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-benchmark-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-benchmark-light.svg">
    <img alt="Offline Synthetic SWE Benchmark Summary" src="docs/assets/fig-benchmark-light.svg" width="920">
  </picture>
</div>

Paired evaluation across 3 zero-pollution synthetic SWE tasks (`cache-refactor`, `journal-migration`, `build-log-triage`), `N = 12` paired repeats per task (`36` trials per arm, `252` total events in `bench/results/handoff_events_v1.jsonl`, `origin="synthetic"`, `execution_mode="synthetic_harness"`, `usage_kind="synthetic_token_model"`):

| Arm | Group | Pass Rate | Constraint Retention | Drift Block | Terminal Gate | Mean Re-Read (B) | Mean Peak Context (tok) | Mean Billed (tok) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `relay` | Main | `1.000` (36/36) | `1.000` | `1.000` | `1.000` | `614` | `92,024` | `110,189` |
| `manual_relay` | Main | `1.000` (36/36) | `1.000` | `1.000` | `0.000` | `75,411` | `112,081` | `156,933` |
| `native_compact` | Main | `0.333` (12/36) | `0.667` | `0.000` | `1.000` | `75,411` | `115,009` | `217,861` |
| `continuous` | Main | `0.306` (11/36) | `0.639` | `0.000` | `0.000` | `75,411` | `154,765` | `206,765` |
| `ablation_no_plan` | Ablation | `1.000` (36/36) | `1.000` | `1.000` | `0.000` | `614` | `92,069` | `110,257` |
| `ablation_no_lookahead` | Ablation | `1.000` (36/36) | `1.000` | `1.000` | `1.000` | `614` | `121,383` | `141,537` |
| `ablation_no_focus` | Ablation | `1.000` (36/36) | `1.000` | `1.000` | `1.000` | `75,411` | `91,891` | `128,689` |

Re-verify every published summary figure offline in seconds from the committed event log:

```bash
python3 -B bench/harness.py --mode replay
```

In addition, `bench/telemetry/production_summary_v1.jsonl` publishes only three coarse-binned historical cohort indicators meeting strict privacy gates (`>= 10` observations, `>= 5` projects, `<= 50%` single-project share): observation count `[200, 225)`, snapshot size median `[2560, 3072) B` (`100% <= 4096 B`), and source waterline median `[130000, 140000) tokens`. No per-event production rows or pseudonymous HMAC rows are published. See [BENCHMARKS.md](BENCHMARKS.md) for task breakdowns and methodology.

## Host Compatibility & Capability Matrix

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-cross-platform-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-cross-platform-light.svg">
    <img alt="Cross-Platform Architecture and v0.1.0 Honest Verification Matrix" src="docs/assets/fig-cross-platform-light.svg" width="920">
  </picture>
</div>

> [!WARNING]
> **v0.1.0 Live-Test Coverage & Claude Code Caution:** End-to-end live-host verification in `v0.1.0` covers only **Antigravity (`agy 1.5.15`, Desktop & AGY CLI parity)**, **Codex (CLI & Desktop)**, and **DeepSeek (`dsh` CLI & Desktop)**. **Claude Code** (plugin templates, T1 hooks, and T2 adapter) is **Experimental / Not Live-Tested (Offline Only) — Use with Caution**: it passes offline contract tests only and has never been run end-to-end against a live Claude Code host, so live hook payloads, transcript tail schemas, or permission interactions may differ in production (the `Claude Desktop Code` run above is an unassisted single-session parity baseline only). **Gemini CLI** passes offline contracts only (`Live Pending`), and **Cursor / OpenCode / Cline** use `T0 Structural Fallback`.

| Host / Client | Telemetry Accuracy & Hook Visibility | Relay Tier (`T0/T1/T2/Native`) | Default Gate Profile | Release Status & Known Caveats |
| --- | --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15`)** | Exact single-turn JSONL when emitted (`unknown` if omitted); visible `PreInvocation`/`PreToolUse`/`SessionStart` | Native 5-hook plugin + Connect RPC (T0 compatible) | `antigravity-1m` (provisional `1M/32K -> 75K/100K/120K`) | **Live-Verified (`agy 1.5.15`)**: strict `agy plugin validate` (`0` errors, `0` warnings) passed; `PostInvocation` token fields optional and auto-compact limit undocumented (Desktop `124.4k-127.6k` / `2.12M-2.30M` & `AGY CLI` `124.3k` / `2.15M` parity verified, `5/5` pass) |
| **Codex (CLI & Desktop)** | Single-turn `inclusive` occupancy via rollout `last_token_usage`, `app-server` `thread/tokenUsage/updated` (`last`), or `turn.completed.usage`; Desktop parity tested (`475k` window) | T0 + T2 (`codex exec -C <worktree>`) | `codex-272k` / `codex-400k` / `codex-1m` (`75K/100K/120K`) | **Live-Verified (CLI & Desktop end-to-end; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `244.1k` peak, `6.99M` task / `9.23M` full billed = `4.11x` CLI `baton T2 Q=120k`) |
| **DeepSeek (`dsh` CLI & Desktop)** | Single-turn `exclusive` occupancy (`inputTokens + cacheReadTokens + cacheWriteTokens`) from committed `assistant/message` (`data.usage`); Desktop parity tested (`1M / 727k` threshold) | T0 + T1 + T2 (`dsh --profile headless --json -`) | `default` (`1M` nominal -> `75K/100K/120K`; pass `--compact-limit` when capped) | **Live-Verified (CLI & Desktop end-to-end; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `265.4k` task / `352.1k` full peak, `8.78M` task / `29.71M` full billed = `2.02x-2.64x` CLI `baton T2`, `+20.94M` tail) |
| **Claude Code** | Exact 3-part occupancy (`input + cached + cache_creation`) via `message.usage` `256 KiB` tail or `context_window.current_usage`; permission-neutral `PreToolUse` (`additionalContext` only); `transcript_bytes` demoted to advisory | T0 + T1 (`PreToolUse`, `Stop`) + T2 (`claude -p`) | `claude-200k` / `claude-1m` (`75K/100K/120K`, experimental) | **Experimental / Not Live-Tested (Offline Only) — Use with Caution**: offline snippets & contract tests only (not live-tested on a real Claude Code host); `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` lowers `C` (`--compact-limit`) |
| **Gemini CLI** | Exact `promptTokenCount` persisted via `AfterModel` to `state_dir`; `AfterTool`/`BeforeAgent` emit model-visible `additionalContext`; compat `AfterAgent` has `model_visible_injection: false` | T0 + T1 + T2 (`gemini -p`) | `gemini-1m` (`1048576/0/C=524288`, `separate_input -> 75K/100K/120K`) | **Offline Contracts (Live Pending)**: offline snippets & contract tests green; legacy `BeforeTool`/`AfterAgent`-only layouts lack `promptTokenCount` persistence |
| **Cursor / OpenCode / Cline (T0 Hosts)** | No verified external single-turn token telemetry (`confidence: "unknown"`); no verified T1 hooks | T0 Manual CLI + Structural Fallback (`baton.py` / `baton.pyz`) | `shared-128k` (`51K/69K/83K`), `shared-64k` (`21K/29K/35K`), or `default` | **T0 Structural Fallback**: pack via T0 fallback at stage `exit_gate`, `12` top-level tool rounds, or `128 KiB` delivered tool output (`<state_dir>/plans/<workspace_key>.plan.json`) |

## Security Boundary & Supply-Chain Verification

- **Passive data only**: Baton Relay verifies digests, sanitizes ANSI/BiDi/control sequences, wraps snapshot and `--focus` payloads in a fresh per-render 128-bit random fence (`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`), and atomically claims handoffs. It **never implicitly executes commands or instructions found inside snapshot text**. Downstream model actions remain strictly governed by the host's permission model and user approval.
- **Zero repository pollution**: Snapshots, manifests, SQLite leases, and T2 signals live exclusively under `BATON_STATE_DIR` or `PLUGIN_DATA`.
- **Reproducible builds & provenance**: Rebuild and verify byte-exact release bundles without executing downloaded artifacts:

```bash
# Offline deterministic zipapp & dual-suite archive verification
python3 -B scripts/build_pyz.py --verify dist/baton.pyz
python3 -B scripts/build_dist.py --verify

# GitHub Artifact Attestations provenance check (for tagged GitHub Releases)
gh attestation verify dist/baton.pyz --owner baton-relay
```

## Documentation Map

- [ARCHITECTURE.md](ARCHITECTURE.md) -- Single-core design, four-domain coordination store, Antigravity RPC & hooks, T0/T1/T2 tiers
- [BENCHMARKS.md](BENCHMARKS.md) -- Synthetic SWE harness design, per-task tables, latency methodology, and offline replay
- [INSTALL.md](INSTALL.md) -- Host installation paths, dual-install deduplication, supply-chain checks, and release topics
- [SECURITY.md](SECURITY.md) -- Threat model, untrusted data fencing, loopback RPC hardening, and leak sentinel policy
- [RFC.md](RFC.md) -- One-page technical RFC proposing four native platform primitives for Antigravity
- [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) -- Wire schemas, trimming rules, and exit codes (`0..7`)

## License

Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE).
