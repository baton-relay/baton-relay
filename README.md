**English** | [简体中文](README.zh-CN.md)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg">
    <img alt="Baton Relay - Adaptive Clean-Window Handoff" src="docs/assets/banner-light.svg" width="680">
  </picture>
</div>

Deterministic session handoff, full SHA-256 artifact verification, and bounded context-horizon relay for long-running software engineering agents.

Baton Relay pairs two-tier lookahead -- proactive strategic stage cuts via `baton_plan` `exit_gate` (`~70k` below monitor bands) plus adaptive `Q/I/C/M` tactical slope lookahead (`H <= 3` in the `75k-100k` band) -- to replace lossy in-thread compaction with immutable `<= 4096 B` checkpoints handed off into a fresh top-level window. All SQLite leases, plans, and snapshots remain outside target repositories in `BATON_STATE_DIR` or `PLUGIN_DATA` (zero `.pyz` binaries in Git).

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-clean-window-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-clean-window-light.svg">
    <img alt="Clean-Window Two-Tier Lookahead Relay vs Auto-Compaction" src="docs/assets/fig-clean-window-light.svg" width="900">
  </picture>
</div>

## 60-Second Offline Tamper-Guard Demo

**Prerequisites**: `Python 3.10+` (standard library only; zero third-party runtime dependencies) and `Git 2.30+` on `PATH`.

```bash
python3 -B skills/baton-relay/scripts/baton.py demo   # From source checkout
python3 -B baton.pyz demo                             # From release zipapp (py -3 on Windows)
```

In an isolated temporary Git worktree (zero API keys, zero repo mutations), the demo packs a `<= 4096 B` six-section snapshot with a full artifact SHA-256 and `src/cache_keys.py#L1-L10` focus slice, mutates the file **without moving `HEAD`** to verify `ARTIFACT_DRIFT` rejection (`exit 4`) while staying unclaimed (`ready`), then restores the bytes to verify a fresh 128-bit random fence, atomic single claim (`ready -> in_progress`), and duplicate-claim blocking (`ALREADY_CLAIMED`, `exit 7`). See [SECURITY.md](SECURITY.md#3-integrity-verification--anti-tamper-controls) for the step diagram and representative `baton.py demo` JSON output.

## Why Baton Relay vs. `/clear` & `/compact`

| Dimension | `/clear` (Manual Reset) | `/compact` (In-Thread Summary) | Baton Relay (`plan` + `pack` + `resume`) |
| --- | --- | --- | --- |
| **Window Freshness** | Fresh empty window | Growing thread with lossy summary | Fresh top-level window from bounded `<= 4096 B` snapshot |
| **Constraint Retention** | Manual re-prompting only | Early rules decay across turns | Deterministic `Decisions` + `Next actions` + SQLite CAS lease |
| **Silent Drift Detection** | None | None | Blocks claim (`exit 4`) on SHA-256, `HEAD`, or worktree drift |
| **Bounded Re-Read** | Full file re-read | Re-reads after summary loses lines | Streaming `--focus` slice (`<= 60` lines) verified by SHA-256 |
| **Repo Hygiene** | Clean | Clean | Zero repo files written (`BATON_STATE_DIR` / `PLUGIN_DATA`) |

## Headline Benchmark Highlights

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-four-ai-robustness-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-four-ai-robustness-light.svg">
    <img alt="Cross-Ecosystem Robustness: 4 AI Families (6 Clients) vs Baton Relay" src="docs/assets/fig-four-ai-robustness-light.svg" width="920">
  </picture>
</div>

| Benchmark Cohort | Scope & Verification | Key Headline Result | Honest Trade-Off / Caveat |
| --- | --- | --- | --- |
| **4 AI Families / 6 Clients** (`journal-migration`) | DeepSeek, OpenAI, Anthropic*, Google vs. `Codex/DSH T2` (`5/5` pass, identical `routes.json` SHA-256) | **`-27.9%` to `-66.2%` peak** (`89.6k` vs `124k-265k`); **`-19.9%` to `-80.6%` billed** (`1.70M` vs `2.12M-8.78M`) | Tool truncation only delays growth; `*Claude Desktop Code` is an unassisted baseline only |
| **108 Live CLI Trials** (`P2/P3A/P3B`, Codex + `dsh`) | `106/108` pass `5/5` held-out tests (`0` regressions; `2` expected Codex `C=64k C0` timeouts) | **`36/36` paired seeds `0` compactions**; **`-52.6%` to `-75.6%` peak** & `-31.2%` to `-60.8%` billed vs `continuous` | Codex Pareto knee at `Q=120k` (`249.9s`); `dsh` cuts uncached `-24.7%..-65.5%` |
| **252 Synthetic SWE Trials** (`summary_v1.json`) | 3 tasks x 12 seeds (`cache-refactor`, `journal-migration`, `build-log-triage`), offline replayable | **`100%` (`36/36`) pass** vs `33.3%` `native_compact`; `--focus` cuts re-read **`75.4 KiB -> 614 B`** | Programmed `legacy-120k` synthetic trajectory (`bench/harness.py --mode replay`) |
| **4-Tier Latency & Speed** (`bench_latency.py`) | In-process vs cold CLI (`Python 3.12.10` Windows) + `36` live paired wall-clock checks | In-process `148.6 ms` p50; cold CLI **`275.0 / 306.9 ms`** (`baton.py`) & **`302.8 / 381.2 ms`** (`baton.pyz`) | **Never `< 80 ms` cold CLI**; `dsh` trades hop cold-start (`21/36` speed wins: Codex `16/18`, `dsh` `5/18`) |

### Best-Case vs. Worst-Case Optimization Bounds (`live_summary_v1.json`)

| Metric | Best-Case Gain (`T2` vs. Baseline) | Worst-Case Mean Cell (`T2` vs. `C0`/`host-auto`) | Worst Single Live Seed (`36` Paired Seeds) |
| --- | --- | --- | --- |
| **Peak Context** | **`-75.6%`** vs `continuous` (Codex `Q=50k`); **`-66.2%`** vs `dsh-desktop`; **`-50.7%`** vs `host-auto` | Codex **`-33.1%`** (`Q=160k`); `dsh` **`+9.3%`** (`Q=50k`, `0` vs `14.5` comp.) | `34/36` win (Codex `18/18`); `dsh` max **`+24.0%`** (`Q=50k`, uncached `-63.0%`) |
| **Billed & Uncached Input** | Billed **`-80.6%`** vs `dsh-desktop` & **`-75.2%`** vs `host-auto`; uncached **`-81.4%`** (Codex `Q=50k`) | Uncached **`-17.5%`** (`dsh P2 cache`, all win; Codex `-38.4%`); billed Codex **`-32.1%`**, `dsh` **`+36.3%`** (`Q=90k`) | Uncached **`36/36` win** (worst **`-10.8%`**); billed `30/36` win (Codex `18/18`; `dsh` max **`+50.1%`**) |
| **Eff. API Cost (`@0.10x` cache)** | **`-79.6%`** vs `host-auto` (Codex `Q=50k`); offline worst `relay` still **`-43.4%`** vs best `native_compact` | Codex **`-38.0%`** (`Q=160k`, `C=128k -45.5%`); `dsh` **`+2.0%`** (`Q=90k`, `@0.25x +18.7%`) | `34/36` win (Codex `18/18`); only `2` `dsh` seeds higher (**`+5.8%`**, **`+14.8%`**) |
| **Wall-Clock & Failure Floor** | **`-57.2%`** vs `host-auto` (`299.6s` vs `699.8s`); averts `2/2` Codex `C=64k C0` timeouts (`>900s`, `39` comp.) | Codex **`-1.1%`** (`C=128k`); `dsh` **`+57.9%`** (`P2 cache`); vs `continuous` `+21.8%..+73.5%` | `21/36` faster (Codex `16/18`, max `+7.3%`; `dsh` `5/18`, max **`+172.0%`** hop cold-start); **`36/36` `0` comp.** |

> [!NOTE]
> **Online Appendix: Full Data & Audit Trail**: See **[BENCHMARKS.md](BENCHMARKS.md)** for all four benchmark figures (`fig-live-benchmarks`, `fig-four-ai-robustness`, `fig-worst-case-vs-auto`, `fig-benchmark`), full P2 / P3A / P3B / 6-client tables, 36-seed worst-case & inversion audit, 4-tier latency methodology, synthetic ablations, and privacy-gated summary bins.

## Quick Start & Two Suites

From one zero-dependency core (`src/baton_core/`), Baton Relay builds an **Antigravity Native Plugin** (`dist/antigravity-plugin.zip`, 5 lifecycle hooks + Connect RPC) and a **Universal Skill** (`dist/universal-skill/baton-relay.zip`, T0 CLI / T1 hooks / T2 watchdog loop):

```bash
# Antigravity Native Plugin (live-verified on agy 1.5.15)
agy plugin install ./antigravity-plugin && agy plugin validate --strict --json ./antigravity-plugin
# Universal Skill (offline zipapp or SHA-pinned npx skills template; zero .pyz in Git)
unzip dist/universal-skill/baton-relay.zip -d ./baton-relay-skill
npx skills@<VER> add https://github.com/baton-relay/baton-relay/tree/<SHA>/skills/baton-relay --skill baton-relay --global
# Core 4-command workflow (plan -> pack -> resume -> adaptive gate)
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json plan init --input-json '{"goal":"Migrate cache","batons":[{"id":"B1","title":"Keys","exit_gate":"Tests pass"}]}'
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json pack --input-json '{"goal":"Migrate cache","checkpoint":"Updated encoder","decisions":["Keep v2 prefix"],"artifacts":["src/cache_keys.py"],"open_issues":["Fallback test"],"next_actions":["Run contract suite"],"focus":"src/cache_keys.py#L1-L40"}'
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json resume --id <handoff_id> --claimer-id session_2
python3 -B skills/baton-relay/scripts/baton.py --json gate --profile codex-272k --log-file usage.jsonl --cache-semantics inclusive --usage-scope single_turn
```

> [!NOTE]
> **Honest Live Verification Scope (`v0.1.0`):** End-to-end live-host verification covers **Antigravity (`agy 1.5.15`, Desktop & AGY CLI)**, **Codex (CLI & Desktop)**, **DeepSeek (`dsh` CLI & Desktop)**, and **Claude Code (`2.1.330`, Windows 11 Plan OAuth, `C0-C4` 5/5 + `R3` 2-hop T2 telemetry/cost PASS)**. Three Claude Code boundaries: (1) live `C2` `Read(limit=60)` passed through without hitting the large-read cap (non-empty `additionalContext` injection covered by offline `C0` contracts); (2) `Stop` extension keys (`action`/`advisory`/`usage`) returned `outcome=success` on `2.1.330`; (3) `1M/128K` models (e.g., `claude-fable-5-2`, `U=872K >> 132K`) still lock the `75K/100K/120K` quality ceiling (`Q=120K`). `R3` (`claude-opus-5-5`) confirmed 2-hop T2 `stream-json` telemetry/cost (`peak_context_tokens=47,595`, `total_cost_usd=$0.7131`, exact T1/T2 parity `40,804`/`47,595`) and Windows `MAX_PATH` (`>240`-char) safety; Windows Claude Desktop bundled CLI lives under `%LOCALAPPDATA%\Claude-Data\...\claude.exe`. `Claude Desktop Code` in the benchmark figure remains an unassisted single-session parity baseline.

## Host Support Matrix

| Host | Tier & Default Profile | `v0.1.0` Status |
| --- | --- | --- |
| **Antigravity (`agy 1.5.15`)** | Native 5-hook + Connect RPC (`antigravity-1m`, provisional `75K/100K/120K`) | **Live-Verified** (`agy plugin validate` 0 err/warn; Desktop & AGY CLI parity) |
| **Codex (CLI & Desktop)** | T0 + T2 (`codex-272k` / `codex-400k` / `codex-1m`, `inclusive`) | **Live-Verified** (CLI P2/P3A/P3B `0` compactions & Desktop parity) |
| **DeepSeek (`dsh` CLI & Desktop)** | T0 + T1 + T2 (`default`, `exclusive`, `--compact-limit`) | **Live-Verified** (CLI P2/P3A/P3B & Desktop parity) |
| **Claude Code (`2.1.330`)** | T0 + T1 + T2 (`claude-200k` / `claude-1m`, 3-part cache; `75K/100K/120K` ceiling) | **Live-Verified (Plan OAuth, `C0-C4` + `R3` PASS)** (`C2` `Read(limit=60)` passthrough; `Stop` ext keys `outcome=success`; 2-hop T2 stream telemetry/cost & exact T1/T2 token parity verified) |
| **Gemini CLI** | T0 + T1 + T2 (`gemini-1m`, `AfterModel` token capture) | **Offline Contracts** (`Live Pending`) |
| **Cursor / OpenCode / Cline** | T0 CLI + Structural Fallback (`shared-128k` `51K/69K/83K`, `shared-64k` `21K/29K/35K`) | **T0 Structural Fallback** (`exit_gate`, `12` rounds, or `128 KiB` tool output) |

See [INSTALL.md](INSTALL.md#5-host-verification--github-topics-policy) for the full 5-column telemetry matrix, `fig-cross-platform` architecture diagram, dual-install deduplication, and `t2_loop.py` flags; see [ARCHITECTURE.md](ARCHITECTURE.md) for `Q/I/C/M` formulas and SQLite WAL four-domain leasing.

## Security & Online Appendix Map

Baton Relay treats every cross-session string as **passive untrusted data** wrapped in a fresh per-render 128-bit random fence (`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`) stored strictly outside repositories in `BATON_STATE_DIR`; verify release bundles locally without executing downloads via `python3 -B scripts/build_pyz.py --verify dist/baton.pyz`, `python3 -B scripts/build_dist.py --verify`, and `gh attestation verify dist/baton.pyz --owner baton-relay`.

| Appendix / Reference | Contents |
| --- | --- |
| [BENCHMARKS.md](BENCHMARKS.md) | 4 benchmark figures, P2/P3A/P3B/Desktop tables, 36-seed worst-case audit, 4-tier latency, replay guide |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Single-core layout, four-domain SQLite CAS mutex, Antigravity RPC & hooks, T0/T1/T2 & `Q/I/C/M` gate |
| [INSTALL.md](INSTALL.md) | Supply-chain checks, Antigravity & Universal installs, `fig-cross-platform`, full 5-col host matrix |
| [SECURITY.md](SECURITY.md) | Threat model, `fig-tamper-demo` & `baton.py demo` JSON, 128-bit fencing, loopback RPC & leak sentinel |
| [RFC.md](RFC.md) | One-page technical RFC proposing four native platform primitives for Antigravity |
| [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) | Immutable snapshot/manifest schemas, deterministic trimming order, and exit codes (`0..7`) |

Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE).
