# Baton Relay Benchmarks & Latency Methodology

This document reports the paired synthetic SWE benchmark suite, ablation breakdown, independent four-tier latency profile, and privacy-gated production summary policy.

## 1. Synthetic SWE Benchmark Design

All public per-event benchmark data is strictly synthetic (`origin="synthetic"`, `execution_mode="synthetic_harness"`, `usage_kind="synthetic_token_model"`). Each trial runs inside an isolated `tempfile.TemporaryDirectory()` Git repository evaluated by an external task verifier (`bench/tasks.py`, `bench/harness.py`, `bench/stats.py`).

### Three Zero-Pollution Synthetic SWE Tasks

1. **`cache-refactor`**: Migrates legacy unversioned cache keys to a versioned prefix while preserving frozen compatibility tests, single-fire legacy invalidation, and opening constraints across a session boundary.
2. **`journal-migration`**: Migrates a line-oriented log format to a versioned JSONL schema while injecting an interruption and an out-of-band cross-worktree file mutation to verify zero-duplicate replay, worktree binding, and `ARTIFACT_DRIFT` blocking.
3. **`build-log-triage`**: Embeds a deterministic error code inside a `~225 KiB` noisy build log, freezes the diagnostic test, and checks whether a fresh session locates the failure via bounded `--focus` slicing without re-reading the full log.

### Paired Experimental Arms (`N = 12` per task, `252` events total)

Every task is executed across `12` deterministic paired seeds (`base_seed = 20261126`) under a fixed `120,000`-token budget and identical `synthetic-swe-v1` profile across **4 main arms** and **3 ablations**:

- **Main arms**: `relay` (full Baton Relay: plan + lookahead + focus + digest verification), `manual_relay` (late manual cut without plan or focus), `native_compact` (single thread with in-thread compaction), `continuous` (single thread without compaction or reset).
- **Ablation arms**: `ablation_no_plan` (removes stage plan & terminal review gate), `ablation_no_lookahead` (removes slope lookahead, hitting `120k` hard stop), `ablation_no_focus` (removes `--focus` bounded slicing).

> **Methodological Note (`legacy-120k` Programmed Scenario)**: The synthetic benchmark suite uses the `legacy-120k` programmed scenario (`75,000 / 100,000 / 120,000` deterministic token trajectory) to stress-test clean-window relay against in-thread compaction under a controlled quality budget. That ceiling matches the default `Q = 120,000` cognitive budget in the unified `Q / I / C / M` gate policy across modern large-context hosts (`U >= 132,001` tokens, such as `claude-200k`, `claude-1m`, `codex-272k`, `codex-400k`, `codex-1m`, `gemini-1m`, and provisional `antigravity-1m`), while tighter shared-window hosts (`shared-128k`, `shared-64k`) scale thresholds downward automatically. All historical `bench/results/*` logs and summary figures remain strictly unaltered.

## 2. Aggregate Results (`bench/results/summary_v1.json`)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-benchmark-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-benchmark-light.svg">
    <img alt="Synthetic SWE Benchmark Summary" src="docs/assets/fig-benchmark-light.svg" width="920">
  </picture>
</div>

| Arm | Group | `n` | Pass Rate | Constraint Retention | Drift Block | Terminal Gate | Snapshot `<=4096 B` | Snapshot `p50` (B) | Emitted Fenced `p50` (B) | Mean Re-Read (B) | Mean Peak Context (tok) | Mean Billed (tok) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `relay` | Main | 36 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 972 | 2,007 | 613.7 | 92,024.2 | 110,189.4 |
| `manual_relay` | Main | 36 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 1.0000 | 859 | 1,047 | 75,410.7 | 112,080.5 | 156,933.2 |
| `native_compact` | Main | 36 | 0.3333 | 0.6667 | 0.0000 | 1.0000 | n/a | 0 | 0 | 75,410.7 | 115,008.8 | 217,861.4 |
| `continuous` | Main | 36 | 0.3056 | 0.6389 | 0.0000 | 0.0000 | n/a | 0 | 0 | 75,410.7 | 154,765.4 | 206,765.4 |
| `ablation_no_plan` | Ablation | 36 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 1.0000 | 972 | 2,007 | 613.7 | 92,069.2 | 110,256.9 |
| `ablation_no_lookahead` | Ablation | 36 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 972 | 2,007 | 613.7 | 121,383.4 | 141,536.8 |
| `ablation_no_focus` | Ablation | 36 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 859 | 1,047 | 75,410.7 | 91,891.1 | 128,689.1 |

All `252/252` trials verified `repo_clean_rate = 1.0` (zero state files left in target repositories). Note that `emitted_fenced_bytes_p50` reports the actual post-escaping, randomly fenced payload bytes emitted on `resume`, separately from raw canonical `snapshot_bytes_p50`.

### Per-Task Breakdown (`n = 12` per arm per task)

| Task | Arm | Pass Rate | Mean Re-Read (B) | Mean Peak Context (tok) | Mean Billed (tok) |
| --- | --- | ---: | ---: | ---: | ---: |
| `cache-refactor` | `relay` | 1.0000 | 500 | 92,070.2 | 110,230.2 |
| `cache-refactor` | `manual_relay` | 1.0000 | 500 | 112,081.8 | 138,206.8 |
| `cache-refactor` | `native_compact` | 0.5833 | 500 | 114,863.8 | 198,988.8 |
| `cache-refactor` | `continuous` | 0.3333 | 500 | 135,840.2 | 187,840.2 |
| `journal-migration` | `relay` | 1.0000 | 120 | 91,965.0 | 109,977.3 |
| `journal-migration` | `manual_relay` | 1.0000 | 120 | 112,107.8 | 138,137.8 |
| `journal-migration` | `native_compact` | 0.0000 | 120 | 115,174.3 | 199,204.3 |
| `journal-migration` | `continuous` | 0.0000 | 120 | 135,907.5 | 187,907.5 |
| `build-log-triage` | `relay` | 1.0000 | 1,221 | 92,037.4 | 110,360.8 |
| `build-log-triage` | `manual_relay` | 1.0000 | 225,612 | 112,051.9 | 194,454.9 |
| `build-log-triage` | `native_compact` | 0.4167 | 225,612 | 114,988.3 | 255,391.3 |
| `build-log-triage` | `continuous` | 0.5833 | 225,612 | 192,548.5 | 244,548.5 |
| `build-log-triage` | `ablation_no_focus` | 1.0000 | 225,612 | 91,940.4 | 166,313.5 |

### Key Mechanism Findings

- **Artifact drift & interruption safety (`journal-migration`)**: `native_compact` and `continuous` fail `12/12` trials because they lack cryptographic verification against out-of-band file mutations; `relay` blocks drift deterministically (`drift_block_rate = 1.0`).
- **Lookahead window control (`ablation_no_lookahead`)**: Removing slope lookahead raises mean peak occupancy from `92,024` to `121,383` tokens (`+29,359` tokens) and mean billed tokens from `110,189` to `141,537` tokens.
- **Bounded `--focus` slicing (`ablation_no_focus` on `build-log-triage`)**: Dropping `--focus` increases mean re-read volume from `1,221 B` to `225,612 B` and total billed tokens on that task from `110,361` to `166,314`.
- **Terminal review gate (`ablation_no_plan` / `manual_relay`)**: Dropping the baton plan reduces `terminal_gate_rate` from `1.0` to `0.0`.

## 3. Independent Four-Tier Latency Profile

Latency is measured separately from synthetic task timings via `python3 -B scripts/bench_latency.py` (`Python 3.12.10`, `Windows-11-10.0.26300-SP0`, `AMD64`, `65,536 B` artifact, `30`-line focus slice, `858 B` snapshot):

| Tier | Scope | `n` | `min` (ms) | `p50` (ms) | `p95` (ms) | `max` (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `tier1_pure_core_inspect` | In-process `resume_handoff(..., inspect_only=True)` | 30 | 139.61 | 148.55 | 160.20 | 168.67 |
| `tier2_in_process_cli_inspect` | In-process `cli.main(["resume", "--inspect"])` | 30 | 132.81 | 149.43 | 163.70 | 184.22 |
| `tier3a_cold_subprocess_source_tree` | Cold subprocess `baton.py resume --inspect` | 30 | 262.10 | 275.00 | 306.88 | 325.36 |
| `tier3b_cold_subprocess_baton_pyz` | Cold subprocess `baton.pyz resume --inspect` | 30 | 272.43 | 302.76 | 381.21 | 544.12 |
| `tier4a_offline_demo_source_tree` | End-to-end `baton.py demo` (temp Git repo) | 5 | 1030.48 | 1068.58 | 1096.98 | 1101.97 |
| `tier4b_offline_demo_baton_pyz` | End-to-end `baton.pyz demo` (temp Git repo) | 5 | 1034.70 | 1059.88 | 1074.93 | 1077.56 |

Policy assertions verified in the latency report: `cold_cli_p95_under_80ms: false` (never claim `< 80 ms` cold CLI startup) and `demo_p95_under_3000ms: true` (offline demo finishes in `~1.1 s`).

## 4. Live Dual-Engine Real-Agent Benchmarks (P2 / P3A / P3B)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-live-benchmarks-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-live-benchmarks-light.svg">
    <img alt="Live Multi-Engine Agent Benchmarks" src="docs/assets/fig-live-benchmarks-light.svg" width="920">
  </picture>
</div>

To complement the offline synthetic harness, we ran three paired live-agent studies across two production coding CLIs -- **Codex CLI** (`codex-cli 0.171.0-alpha.13.2`) and **DeepSeek CLI** (`dsh 0.2.2-rc.5`) -- plus full parity runs on **Codex Desktop** (`OpenAI.Codex 26.1120.6357.0`) and **DeepSeek Harness Desktop** (`dsh-desktop 0.2.2-rc.5`) on isolated Git worktrees of `cache-refactor` and `journal-migration` (backed by `bench/results/live_summary_v1.json`). Every completed trial was graded externally by five held-out tests plus `test_frozen_public_files` (compatibility invariant check), with 11 harmonized telemetry fields verified for zero missing values.

Across **120 scheduled study slots** (**108 unique live executions**, since Study P3A reuses 12 paired `C = 96,000` trials from P2), **106/108 unique trials passed 5/5 held-out tests with zero frozen-file regressions and zero missing telemetry fields**. The only two non-passing trials were expected baseline failures: Codex `C0` under a tight `C = 64,000` host ceiling entered 38-40 repeated native compaction cycles and expired at the `900 s` trial deadline.

### 4.1 Study P2: Four-Arm Paired Comparison (`C = 96,000`, `Q = 120,000`, `48/48` Passed)

Arms: `C0` (host native auto-compaction, no relay), `C1` (static low-waterline relay), `T1` (fixed `Q = 120,000` relay unaware of host ceiling), and `T2` (ceiling-adaptive `Q / I / C / M` relay). Each cell averages `3` paired seeds (`100%` held-out pass rate across all `48` trials).

| Engine | Task | Arm | Done | Peak Context | Billed Input | Uncached Input | Cache Hit | Compactions | Elapsed (s) | Relay Overhead (s) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `codex` | `cache-refactor` | `C0` | 3/3 | 116,931 | 3,713,998 | 1,367,374 | 63.2% | 15.00 | 398.6 | 0.0 |
| `codex` | `cache-refactor` | `C1` | 3/3 | 60,119 | 1,406,669 | 271,864 | 80.7% | 0.00 | 255.8 | 78.4 |
| `codex` | `cache-refactor` | `T1` | 3/3 | 89,507 | 1,615,573 | 251,349 | 84.4% | 0.00 | 239.0 | 61.0 |
| `codex` | `cache-refactor` | `T2` | 3/3 | 62,068 | 1,462,829 | 276,824 | 81.1% | 0.00 | 291.4 | 106.7 |
| `codex` | `journal-migration` | `C0` | 3/3 | 117,111 | 4,447,315 | 1,403,305 | 68.4% | 18.33 | 548.1 | 0.0 |
| `codex` | `journal-migration` | `C1` | 3/3 | 61,230 | 1,465,243 | 272,283 | 81.4% | 0.00 | 271.3 | 79.9 |
| `codex` | `journal-migration` | `T1` | 3/3 | 89,449 | 1,546,526 | 250,910 | 83.8% | 0.00 | 245.7 | 54.6 |
| `codex` | `journal-migration` | `T2` | 3/3 | 62,742 | 1,550,670 | 279,118 | 82.0% | 0.00 | 286.7 | 88.5 |
| `dsh` | `cache-refactor` | `C0` | 3/3 | 111,255 | 3,311,484 | 389,415 | 88.2% | 3.00 | 281.0 | 0.0 |
| `dsh` | `cache-refactor` | `C1` | 3/3 | 90,728 | 4,413,804 | 314,391 | 92.9% | 0.00 | 476.8 | 75.8 |
| `dsh` | `cache-refactor` | `T1` | 3/3 | 99,451 | 3,614,470 | 311,472 | 91.4% | 1.33 | 340.1 | 26.0 |
| `dsh` | `cache-refactor` | `T2` | 3/3 | 80,693 | 3,557,185 | 321,302 | 91.0% | 0.00 | 443.7 | 53.3 |
| `dsh` | `journal-migration` | `C0` | 3/3 | 111,425 | 4,089,732 | 413,401 | 89.9% | 3.00 | 259.4 | 0.0 |
| `dsh` | `journal-migration` | `C1` | 3/3 | 81,012 | 3,665,682 | 290,877 | 92.1% | 0.00 | 364.0 | 57.0 |
| `dsh` | `journal-migration` | `T1` | 3/3 | 101,685 | 4,407,403 | 380,864 | 91.4% | 2.00 | 338.6 | 22.5 |
| `dsh` | `journal-migration` | `T2` | 3/3 | 71,004 | 2,824,870 | 255,782 | 90.9% | 0.00 | 337.0 | 41.3 |

- On **Codex**, `T2` eliminates all `15.0-18.3` native compactions, cuts billed input tokens by `60.6%-65.1%`, cuts uncached input tokens by `79.8%-80.1%`, and shortens wall-clock latency by `26.9%-47.7%`.
- On **DeepSeek CLI (`dsh`)**, fixed-budget `T1` still collides with the `96k` host ceiling (`1.33-2.00` compactions), whereas ceiling-adaptive `T2` eliminates compaction completely (`0.00`) and lowers uncached input tokens by `17.5%-38.1%` (with `30.9%` lower billed input on `journal-migration`).

### 4.2 Study P3A: Host Compaction Ceiling Sweep (`C in {64k, 96k, 128k}`, `Q = 120k`, `journal-migration`)

Each cell runs `2` paired seeds (`36` slots total: `34` completed at `100%` held-out pass rate, `2` expected `C0` timeouts at `C = 64,000` on Codex).

| Engine | Arm | Ceiling `C` | Done | Peak Context | Billed Input | Uncached Input | Cache Hit | Compactions | Elapsed (s) | Relay Overhead (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `codex` | `C0` | 64,000 | 0/2* | n/a | n/a | n/a | n/a | 39.00* | >900* | 0.0 |
| `codex` | `C0` | 96,000 | 2/2 | 117,030 | 4,058,233 | 1,385,209 | 65.9% | 16.50 | 480.5 | 0.0 |
| `codex` | `C0` | 128,000 | 2/2 | 139,339 | 2,704,728 | 526,552 | 80.5% | 3.50 | 253.9 | 0.0 |
| `codex` | `T1` | 64,000 | 2/2 | 106,573 | 3,493,315 | 742,531 | 78.7% | 15.50 | 465.0 | 78.8 |
| `codex` | `T1` | 96,000 | 2/2 | 89,455 | 1,527,023 | 251,887 | 83.5% | 0.00 | 241.9 | 54.9 |
| `codex` | `T1` | 128,000 | 2/2 | 89,541 | 1,547,825 | 272,049 | 82.4% | 0.00 | 244.7 | 55.2 |
| `codex` | `T2` | 64,000 | 2/2 | 56,065 | 1,433,075 | 299,891 | 79.1% | 0.00 | 312.1 | 109.7 |
| `codex` | `T2` | 96,000 | 2/2 | 62,905 | 1,548,018 | 268,722 | 82.6% | 0.00 | 272.5 | 81.3 |
| `codex` | `T2` | 128,000 | 2/2 | 78,908 | 1,836,835 | 246,691 | 86.6% | 0.00 | 251.2 | 57.0 |
| `dsh` | `C0` | 64,000 | 2/2 | 79,743 | 3,524,856 | 568,376 | 83.9% | 7.00 | 309.9 | 0.0 |
| `dsh` | `C0` | 96,000 | 2/2 | 110,824 | 4,335,033 | 396,409 | 90.9% | 3.00 | 288.0 | 0.0 |
| `dsh` | `C0` | 128,000 | 2/2 | 139,602 | 4,746,518 | 386,390 | 91.9% | 2.00 | 285.9 | 0.0 |
| `dsh` | `T1` | 64,000 | 2/2 | 79,089 | 3,190,129 | 525,105 | 83.5% | 6.50 | 267.3 | 5.3 |
| `dsh` | `T1` | 96,000 | 2/2 | 98,682 | 4,365,537 | 339,361 | 92.2% | 1.00 | 326.5 | 30.6 |
| `dsh` | `T1` | 128,000 | 2/2 | 100,576 | 3,771,390 | 255,678 | 93.2% | 0.00 | 304.1 | 26.2 |
| `dsh` | `T2` | 64,000 | 2/2 | 55,103 | 2,201,591 | 300,471 | 86.4% | 0.00 | 327.3 | 62.1 |
| `dsh` | `T2` | 96,000 | 2/2 | 73,093 | 2,535,869 | 248,573 | 90.2% | 0.00 | 336.7 | 40.9 |
| `dsh` | `T2` | 128,000 | 2/2 | 99,246 | 3,712,332 | 270,028 | 92.7% | 0.00 | 354.1 | 35.0 |

`*` Both Codex `C0` trials at `C = 64,000` exhausted the `900 s` trial deadline after `38` and `40` native compactions (`8.15M` and `8.50M` billed input tokens before timeout). At `C = 64,000`, ceiling-blind `T1` still triggers `15.5` (Codex) and `6.5` (`dsh`) compactions, whereas ceiling-adaptive `T2` stays strictly below `64k` (`56.1k` / `55.1k` peak), achieves `0.00` compactions on both engines, and cuts billed input by `59.0%` vs `T1` on Codex and `37.5%` vs `C0` on `dsh`.

### 4.3 Study P3B: Quality Budget `Q` Pareto Sweep (`journal-migration`, `36/36` Passed)

Compares unconstrained `continuous` (`C = 400,000`, `0` compactions), matched-budget `host-auto` (`C = Q`), and `baton` (`T2`, `C = 400,000`, quality budget `Q in {50k, 90k, 120k, 160k}`). Each cell averages `2` paired seeds (`100%` held-out pass rate across all `36` trials).

| Engine | Strategy | Ceiling `C` | Budget `Q` | Peak Context | Billed Input | Uncached Input | Cache Hit | Compactions | Elapsed (s) | Relay Overhead (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `codex` | `continuous` | 400,000 | n/a | 237,120 | 3,493,565 | 234,045 | 93.3% | 0.00 | 186.0 | 0.0 |
| `codex` | `host-auto` | 50,000 | 50,000 | 117,214 | 5,514,376 | 1,533,768 | 72.2% | 25.50 | 699.8 | 0.0 |
| `codex` | `host-auto` | 90,000 | 90,000 | 117,182 | 4,258,078 | 1,430,686 | 66.4% | 18.00 | 533.7 | 0.0 |
| `codex` | `host-auto` | 120,000 | 120,000 | 134,197 | 2,844,196 | 574,180 | 79.8% | 4.00 | 263.9 | 0.0 |
| `codex` | `host-auto` | 160,000 | 160,000 | 167,706 | 2,850,094 | 395,630 | 86.1% | 2.00 | 258.6 | 0.0 |
| `codex` | `baton (T2)` | 400,000 | 50,000 | 57,829 | 1,368,804 | 284,900 | 79.2% | 0.00 | 299.6 | 109.7 |
| `codex` | `baton (T2)` | 400,000 | 90,000 | 68,079 | 1,728,180 | 280,948 | 83.7% | 0.00 | 308.2 | 87.7 |
| `codex` | `baton (T2)` | 400,000 | 120,000 | 89,595 | 1,698,249 | 265,609 | 84.4% | 0.00 | 249.9 | 54.2 |
| `codex` | `baton (T2)` | 400,000 | 160,000 | 112,184 | 1,779,939 | 243,747 | 86.3% | 0.00 | 226.6 | 38.5 |
| `dsh` | `continuous` | 400,000 | n/a | 270,820 | 6,596,930 | 240,706 | 96.4% | 0.00 | 235.4 | 0.0 |
| `dsh` | `host-auto` | 50,000 | 50,000 | 63,765 | 3,097,919 | 808,831 | 73.9% | 14.50 | 389.6 | 0.0 |
| `dsh` | `host-auto` | 90,000 | 90,000 | 100,050 | 3,329,506 | 411,490 | 87.6% | 4.00 | 333.8 | 0.0 |
| `dsh` | `host-auto` | 120,000 | 120,000 | 135,870 | 4,460,718 | 413,166 | 90.7% | 2.00 | 264.0 | 0.0 |
| `dsh` | `host-auto` | 160,000 | 160,000 | 170,148 | 5,762,051 | 376,323 | 93.5% | 1.50 | 356.1 | 0.0 |
| `dsh` | `baton (T2)` | 400,000 | 50,000 | 69,678 | 2,643,507 | 279,411 | 89.4% | 0.00 | 353.5 | 59.5 |
| `dsh` | `baton (T2)` | 400,000 | 90,000 | 106,993 | 4,538,731 | 292,971 | 93.5% | 0.00 | 408.4 | 42.1 |
| `dsh` | `baton (T2)` | 400,000 | 120,000 | 102,290 | 4,337,823 | 311,135 | 92.8% | 0.00 | 388.5 | 41.4 |
| `dsh` | `baton (T2)` | 400,000 | 160,000 | 128,435 | 3,322,646 | 233,942 | 93.0% | 0.00 | 333.4 | 26.2 |

- **vs. unconstrained `continuous` (`C = 400k`)**: Across all four `Q` settings on both engines, `baton (T2)` cuts peak context occupancy by `52.6%-75.6%` and total billed input by `31.2%-60.8%` with `0` compactions and `100%` held-out pass rate.
- **vs. matched-budget `host-auto` (`C = Q`)**: `baton (T2)` eliminates every native compaction (`0.00` vs. `1.50-25.50`) and slashes uncached input tokens across all eight engine-budget cells (`-38.4%` to `-81.4%` on Codex; `-24.7%` to `-65.5%` on `dsh`).
- **Pareto knee & cross-engine nuance**: On Codex, `Q = 120,000` forms a sharp knee (`89.6k` peak, `1.70M` billed input, `249.9 s` total -- faster and `40.3%` cheaper in billed input than matched `host-auto`), whereas tighter `Q` inflates relay overhead (`87.7-109.7 s`) and `Q = 160,000` pushes peak past `112k`. On `dsh` (high-output reasoning CLI with `~90%+` prefix cache hit rate), `baton (T2)` wins on both token cost and wall-clock latency at tight (`Q = 50k`, `-65.5%` uncached input, `-36.1 s`) and wide (`Q = 160k`, `-42.3%` billed input, `-37.8%` uncached input, `-22.7 s`) budgets, while mid-range `Q = 90k/120k` trades `+75-125 s` of fresh-session startup overhead for `0` compactions and `24.7%-28.8%` lower uncached input.

### 4.4 Desktop Client Parity & Quadratic Prefix Tax (`live_summary_v1.json`)

To verify whether GUI desktop clients behave like unconstrained `continuous` threads and suffer the same quadratic prefix tax, we executed single-thread `journal-migration` parity runs (`seed = 20261126`, `108` shards / `653,760 B`) on **Codex Desktop** (`OpenAI.Codex 26.1120.6357.0` / `codex 0.171.0-alpha.13.2`, `475k` window) and **DeepSeek Harness Desktop** (`@deepseek-ai/dsh-desktop 0.2.2-rc.5`, `1,048,576` window / `727,040` compaction threshold) against the same external `5`-test verifier (`HOLDOUT_SEED=9001`). Both desktop runs passed `5/5` held-out tests with zero `tests/` edits and produced **byte-identical `routes.json` SHA-256** (`da958daf5c68e8a8a6dc6f1a4bff159f0ff3243234e936f66858f43a9988f7ac`). Because both sessions continued in-thread to audit logs and write a post-task report, we report **Task Window** (through `pytest` / `ALL_TURNS_DONE`) separately from **Full Session** alongside P3B CLI baselines:

| Cohort / Strategy | Steps | Held-Out | Compactions | Peak Context | Billed Input | Cached Input | Uncached Input | Output | Cache Hit | Elapsed (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Codex Desktop (Task Window)** | 54 | 5/5 | 0 | **244,055** | **6,985,307** | 6,727,936 | 257,371 | 5,547 | 96.32% | 208.1 |
| Codex Desktop (Full Session) | 63 | 5/5 | 0 | 254,341 | 9,234,775 | 8,965,760 | 269,015 | 12,273 | 97.09% | 370.7 |
| Codex CLI P3B `continuous` (`C=400k`) | n/a | 5/5 | 0 | 237,120 | 3,493,565 | 3,259,520 | 234,045 | n/a | 93.30% | 186.0 |
| Codex CLI P3B `baton T2` (`Q=120k`) | n/a | 5/5 | 0 | **89,595** | **1,698,249** | 1,432,640 | 265,609 | n/a | 84.40% | 249.9 |
| **DSH Desktop (Task Window)** | 60 | 5/5 | 0 | **265,377** | **8,776,707** | 8,533,120 | 243,587 | 19,821 | 97.22% | 142.3 |
| DSH Desktop (Full Session) | 130 | 5/5 | 0 | 352,118 | 29,711,936 | 29,409,152 | 302,784 | 54,967 | 98.98% | 597.4 |
| DSH CLI P3B `continuous` (`C=400k`) | n/a | 5/5 | 0 | 270,820 | 6,596,930 | 6,356,224 | 240,706 | n/a | 96.40% | 235.4 |
| DSH CLI P3B `baton T2` (`Q=120k`) | n/a | 5/5 | 0 | **102,290** | **4,337,823** | 4,026,688 | 311,135 | n/a | 92.80% | 388.5 |
| DSH CLI P3B `baton T2` (`Q=160k`) | n/a | 5/5 | 0 | **128,435** | **3,322,646** | 3,088,704 | 233,942 | n/a | 93.00% | 333.4 |

- **Default desktop behavior mirrors unconstrained `continuous`**: Both desktop clients stayed far below their compaction limits (`0` compactions), with task-window peak occupancy (`244.1k` / `265.4k`) within `3%` of CLI `continuous` (`237.1k` / `270.8k`).
- **Quadratic prefix tax & post-task tail explosion**: Even at `96.32%-97.22%` cache hit rate, task-window billed input is **`4.11x` CLI `baton T2` (`Q=120k`)** on Codex Desktop and **`2.02x-2.64x` CLI `baton T2`** on DSH Desktop. Continuing follow-up steps at `250k+` waterline compounds cost sharply: `9` post-task steps on Codex Desktop add **`+2,249,468`** billed input (`9.23M` full), and `70` post-task steps on DSH Desktop add **`+20,935,229`** billed input (`2.39x` the coding task itself; `29.71M` full at `352.1k` peak). `antigravity_desktop` parity runs remain pending (`Antigravity` CLI/plugin is verified via `agy 1.5.15`).

### 4.5 Worst-Case vs. Auto-Compaction Analysis (36 Paired Live Seeds & Offline Bounds)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-worst-case-vs-auto-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-worst-case-vs-auto-light.svg">
    <img alt="Worst-Case vs Auto-Compaction Across 36 Paired Live Seeds" src="docs/assets/fig-worst-case-vs-auto-light.svg" width="920">
  </picture>
</div>

To report downside risk transparently rather than averages alone, `bench/results/live_summary_v1.json["worst_case_vs_auto"]` audits all **36 unique paired live seeds** (`T2` vs. `C0` / `host-auto` across P2, P3A, and P3B: `34` both-ok pairs plus `2` expected Codex `C = 64k` `C0` timeouts counted as `T2` wins) alongside effective API cost `eff(alpha) = uncached + alpha * (billed - uncached)` for `alpha in {0.10, 0.25}` (reflecting typical `90%` and `75%` prompt-cache discounts) and the `252`-event offline synthetic suite.

#### Paired Live Win Rates (`36` Unique Pairs = `18` Codex + `18` `dsh`)

| Metric (`T2 < Auto`) | Overall | Codex | DeepSeek (`dsh`) | Downside / Inversion Summary |
| --- | ---: | ---: | ---: | --- |
| Zero Compactions | 36/36 (`100.0%`) | 18/18 | 18/18 | `T2` `0` vs. Auto `1-40` (`2` Codex `64k` timeouts) |
| Uncached Input | 36/36 (`100.0%`) | 18/18 | 18/18 | Worst cell mean `-17.5%`; worst single seed `-10.8%` |
| Effective Cost (`alpha = 0.10`) | 34/36 (`94.4%`) | 18/18 | 16/18 | Only `2` `dsh` seeds higher (`+5.8%`, `+14.8%`) |
| Peak Context | 34/36 (`94.4%`) | 18/18 | 16/18 | Only `2` `dsh` P3B seeds higher (`+21.2%`, `+24.0%`) |
| Effective Cost (`alpha = 0.25`) | 32/36 (`88.9%`) | 18/18 | 14/18 | Only `4` `dsh` seeds higher (max `+32.3%`) |
| Raw Billed Input | 30/36 (`83.3%`) | 18/18 | 12/18 | Codex `18/18`; all `6` inversions are `dsh`-only |
| Wall-Clock Time | 21/36 (`58.3%`) | 16/18 | 5/18 | Codex `16/18` faster; `dsh` `5/18` (hop cold-start) |

#### Worst Mean Cells & Extreme Single Seeds (`T2` vs. `C0` / `host-auto`)

| Slice | Engine & Condition | Peak (`T2`/`Auto`, `Delta`) | Raw Billed (`T2`/`Auto`, `Delta`) | Uncached (`Delta`) | Eff `@0.10x` (`Delta`) | Eff `@0.25x` (`Delta`) | Elapsed (`Delta`) | Compactions |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Codex worst mean** (`n=2`) | `codex` P3A `C=128k` `journal` | `78.9k/139.3k` (`-43.4%`) | `1.84M/2.70M` (`-32.1%`) | `-53.1%` | `-45.5%` | `-39.9%` | `-1.1%` | `0.0` vs `3.5` |
| **dsh worst billed mean** (`n=2`) | `dsh` P3B `Q=90k` `journal` | `107.0k/100.1k` (`+6.9%`) | `4.54M/3.33M` (`+36.3%`) | `-28.8%` | `+2.0%` | `+18.7%` | `+22.4%` | `0.0` vs `4.0` |
| **dsh worst latency mean** (`n=3`) | `dsh` P2 `C=96k` `cache` | `80.7k/111.3k` (`-27.5%`) | `3.56M/3.31M` (`+7.4%`) | `-17.5%` | `-5.4%` | `+0.9%` | `+57.9%` | `0.0` vs `3.0` |
| Codex worst single seed | `codex` P3A `C=128k` `s20261127` | `78.5k/144.7k` (`-45.8%`) | `1.86M/2.77M` (`-32.7%`) | `-50.0%` | `-43.3%` | `-38.7%` | `+7.3%` | `0` vs `3` |
| dsh worst billed single seed | `dsh` P3B `Q=90k` `s20261127` | `126.0k/104.0k` (`+21.2%`) | `4.98M/3.32M` (`+50.1%`) | `-19.1%` | `+14.8%` | `+32.3%` | `+10.9%` | `0` vs `4` |
| dsh worst latency single seed | `dsh` P2 `C=96k` `s20261127` | `80.5k/110.6k` (`-27.2%`) | `4.48M/3.14M` (`+42.6%`) | `-23.9%` | `+5.8%` | `+23.2%` | `+172.0%` | `0` vs `3` |
| dsh worst peak single seed | `dsh` P3B `Q=50k` `s20261126` | `77.8k/62.7k` (`+24.0%`) | `3.01M/2.56M` (`+17.6%`) | `-63.0%` | `-42.3%` | `-21.9%` | `-10.5%` | `0` vs `16` |
| dsh worst uncached single seed | `dsh` P2 `C=96k` `s20261128` | `93.5k/112.2k` (`-16.7%`) | `3.39M/3.37M` (`+0.7%`) | `-10.8%` | `-5.2%` | `-2.3%` | `+28.5%` | `0` vs `3` |

- **Degraded ceiling-blind `T1` (`P3A C = 64k`)**: Even when `T1` omits the host ceiling parameter, Codex `T1` completes `2/2` (`106.6k` peak, `3.49M` billed, `15.5` compactions, `465.0s`) whereas `C0` times out `2/2` (`>900s`, `>8.15M` billed, `39.0` compactions); on `dsh`, `T1` still beats `C0` across every metric (`-0.8%` peak, `-9.5%` billed, `-7.6%` uncached, `-8.4%` eff `@0.10x`, `-13.7%` elapsed).
- **Offline synthetic worst-vs-best floor (`n = 36` per arm vs. best `native_compact` = `197,949` billed)**: Even the single worst `relay` trial (`112,037` billed, `93.2k` peak, `36/36` pass) stays **`-43.4%`** below the best `native_compact` trial (`197,949-256,472` billed, max `+29.6%` above its own best, `12/36` pass); `ablation_no_lookahead` worst is `-27.9%` (`142,774` billed, `36/36` pass) and `ablation_no_focus` worst is `-15.5%` (`167,198` billed, `36/36` pass).

## 5. Privacy-Gated Historical Summary (`bench/telemetry/production_summary_v1.jsonl`)

Only a single coarse-binned summary row is published for cohorts passing all three privacy gates (`>= 10` observations, `>= 5` distinct projects, `<= 50%` single-project share, and non-differentiable across releases):

- `observation_count_band`: `[200, 225)`
- `snapshot_bytes_limit_check`: `all_within_limit (4096 B)`
- `snapshot_bytes_p50_band`: `[2560, 3072) B`
- `source_waterline_p50_band`: `[130000, 140000) tokens`

Sub-threshold recent windows (`< 5` projects), per-event production logs, timestamps, and HMAC-pseudonymized rows are permanently withheld.

## 6. Reproduction Commands

```bash
# 1. Verify committed summary_v1.json deterministically against handoff_events_v1.jsonl (offline)
python3 -B bench/harness.py --mode replay

# 2. Re-execute all 252 synthetic trials into temporary output files
python3 -B bench/harness.py --mode run --repeats 12 --seed 20261126 \
  --events /tmp/baton_events.jsonl --summary /tmp/baton_summary.json

# 3. Re-measure four-tier local latency on your host
python3 -B scripts/bench_latency.py --out /tmp/baton_latency.json

# 4. Verify published SVG figures match summary_v1.json byte-for-byte
python3 -B scripts/render_figures.py --check
```

`--mode live` refuses to fabricate provider metrics and requires an explicit `--runner-cmd` pointing at a user-configured external agent CLI.
