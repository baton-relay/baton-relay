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

## 4. Privacy-Gated Historical Summary (`bench/telemetry/production_summary_v1.jsonl`)

Only a single coarse-binned summary row is published for cohorts passing all three privacy gates (`>= 10` observations, `>= 5` distinct projects, `<= 50%` single-project share, and non-differentiable across releases):

- `observation_count_band`: `[200, 225)`
- `snapshot_bytes_limit_check`: `all_within_limit (4096 B)`
- `snapshot_bytes_p50_band`: `[2560, 3072) B`
- `source_waterline_p50_band`: `[130000, 140000) tokens`

Sub-threshold recent windows (`< 5` projects), per-event production logs, timestamps, and HMAC-pseudonymized rows are permanently withheld.

## 5. Reproduction Commands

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
