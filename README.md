**English** | [简体中文](README.zh-CN.md)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg">
    <img alt="Baton Relay - Proactive Clean-Window Handoff" src="docs/assets/banner-light.svg" width="680">
  </picture>
  <p>Created by <a href="https://github.com/yts8885">@yts8885</a> &middot; Official Bilibili: <a href="https://space.bilibili.com/163160">yts8885 (UID: 163160)</a> &middot; <a href="https://www.bilibili.com/video/BV1wakvz4EtA/">Walkthrough Video (BV1wakvz4EtA)</a></p>
</div>

**Keep long-running AI coding agents sharp and amnesia-free by handing off into a fresh window every time.**

Long coding sessions slow down, lose details, and pile up token costs, while auto-compaction often drops key progress. Baton Relay steps in before quality fades, moves your task cleanly into a fresh session with no manual copy-paste or repo clutter, and keeps agents as sharp, accurate, and lean as turn one.

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-clean-window-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-clean-window-light.svg">
    <img alt="Clean-Window Two-Tier Lookahead Relay vs Auto-Compaction" src="docs/assets/fig-clean-window-light.svg" width="900">
  </picture>
</div>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-three-pillars-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-three-pillars-light.svg">
    <img alt="Baton Relay Three Core Pillars" src="docs/assets/fig-three-pillars-light.svg" width="920">
  </picture>
</div>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-vs-comparison-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-vs-comparison-light.svg">
    <img alt="Why Baton Relay vs. /clear and /compact" src="docs/assets/fig-vs-comparison-light.svg" width="920">
  </picture>
</div>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-token-savings-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-token-savings-light.svg">
    <img alt="Baton Relay Measured Token Savings Summary" src="docs/assets/fig-token-savings-light.svg" width="920">
  </picture>
</div>

## Quick Install

- **Ask Your AI Agent (Recommended):** Paste into your AI coding assistant: *"Install Baton Relay from https://github.com/baton-relay/baton-relay following INSTALL.md §1 (`scripts/install.py --dry-run` -> install -> `--verify`)."*
- **Antigravity (Native Plugin):** Run `agy plugin install https://github.com/baton-relay/baton-relay` (or extract `antigravity-plugin.zip` from Releases and run `agy plugin install ./antigravity-plugin`) for native 5-hook integration (`launch_hook.cmd`), large-read advisories, and guarded opt-in relay (with T0 structural fallback when token telemetry is absent).
- **Other AI Clients (Claude Code, Codex, Gemini CLI, DeepSeek, Cursor):** Run `python3 -B scripts/install.py --host <host> [--with-hooks]` or copy `skills/baton-relay/` into `skills/`; see [INSTALL.md](INSTALL.md).

## How It Works

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-mechanism-flow-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-mechanism-flow-light.svg">
    <img alt="Baton Relay 4-Step Closed-Loop Runtime Mechanism" src="docs/assets/fig-mechanism-flow-light.svg" width="920">
  </picture>
</div>

## Headline Benchmark Highlights

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-four-ai-robustness-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-four-ai-robustness-light.svg">
    <img alt="Cross-Ecosystem Robustness: 4 AI Families (6 Clients) vs Baton Relay" src="docs/assets/fig-four-ai-robustness-light.svg" width="920">
  </picture>
</div>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-benchmark-highlights-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-benchmark-highlights-light.svg">
    <img alt="Headline Benchmark Highlights across 4 Cohorts" src="docs/assets/fig-benchmark-highlights-light.svg" width="920">
  </picture>
</div>

### Best-Case vs. Worst-Case Optimization Bounds (`live_summary_v1.json`)

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-optimization-bounds-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-optimization-bounds-light.svg">
    <img alt="Best-Case vs. Worst-Case Optimization Bounds across 36 Live Paired Seeds" src="docs/assets/fig-optimization-bounds-light.svg" width="920">
  </picture>
</div>

> [!NOTE]
> **Full Data & Audit Trail:** See **[BENCHMARKS.md](BENCHMARKS.md)** for all 6 benchmark figures, full P2 / P3A / P3B / 6-client tables, 36-seed worst-case & inversion audit, 4-tier latency methodology, synthetic ablations, and privacy-gated bins.

## Supported Models & AI Clients

| Model / AI Client | Tier & Default Profile | Verification Status |
| --- | --- | --- |
| **Antigravity (`agy 1.5.15` / `1.5.21`)** | Native 5-hook (`launch_hook.cmd`) + Connect RPC (`antigravity-1m`, provisional `75K/100K/120K`; T0 fallback without token telemetry) | **Live-Verified** (`agy 1.5.21` 17/17 hook round-trip & strict `protojson`; `dist` bare `--strict` 0 err/warn; Desktop & AGY CLI parity; opt-in `Stop` dispatch + `--reconcile`) |
| **Codex (CLI & Desktop)** | T0 + T2 (`codex-272k` / `codex-400k` / `codex-1m`, `inclusive`) | **Live-Verified** (CLI P2/P3A/P3B `0` compactions & Desktop parity) |
| **DeepSeek (`dsh` CLI & Desktop)** | T0 + T1 + T2 (`default`, `exclusive`, `--compact-limit`) | **Live-Verified** (CLI P2/P3A/P3B & Desktop parity) |
| **Claude Code (`2.1.330`)** | T0 + T1 + T2 (`claude-200k` / `claude-1m`, 3-part cache; `75K/100K/120K` ceiling) | **Live-Verified (Plan OAuth, `C0-C4` + `R3` PASS)** (`C2` `Read(limit=60)` passthrough; `Stop` ext keys `outcome=success`; 2-hop T2 stream telemetry/cost & exact T1/T2 token parity verified) |
| **Gemini CLI (`0.71.1`)** | T0 + T1 + T2 (`gemini-1m` `separate_input` window; `AfterModel` `included_in_input` capture) | **Live-Verified (`G1-G4` PASS)** (Skill discovery, `AfterModel` `10,605 -> 22,823` + dual advisory, 2-hop T2 & `2.69s` watchdog; excludes 108-trial CLI benchmark) |
| **Cursor / OpenCode / Cline** | T0 CLI + Structural Fallback (`shared-128k` `51K/69K/83K`, `shared-64k` `21K/29K/35K`) | **T0 Structural Fallback** (`exit_gate`, `12` rounds, or `128 KiB` tool output) |

Scope & references: Gemini CLI live verification covers `G1-G4` (excluding the 108-trial CLI benchmark) and `*Claude Desktop Code` in the benchmark chart is an unassisted parity baseline ([BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json)); full 5-column matrix, Claude Code boundaries, and `t2_loop.py` flags live in [INSTALL.md](INSTALL.md#4-host-verification--github-topics-policy), and `Q/I/C/M` formulas with SQLite WAL leasing in [ARCHITECTURE.md](ARCHITECTURE.md).

## Security & Online Appendix Map

Baton Relay treats every cross-session string as **passive untrusted data** wrapped in a fresh per-render 128-bit random fence (`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`) stored strictly outside repositories in `BATON_STATE_DIR`; verify release bundles locally without executing downloads via `python3 -B scripts/build_pyz.py --verify dist/baton.pyz`, `python3 -B scripts/build_dist.py --verify`, and `gh attestation verify dist/baton.pyz --owner baton-relay`.

| Appendix / Reference | Contents |
| --- | --- |
| [BENCHMARKS.md](BENCHMARKS.md) | 6 benchmark figures, P2/P3A/P3B/Desktop tables, 36-seed worst-case audit, 4-tier latency, replay guide |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Single-core layout, four-domain SQLite CAS mutex, Antigravity RPC & hooks, T0/T1/T2 & `Q/I/C/M` gate |
| [INSTALL.md](INSTALL.md) | AI-assisted installer (`scripts/install.py`), host paths, `fig-cross-platform`, 5-col matrix, supply-chain checks |
| [SECURITY.md](SECURITY.md) | Threat model, `fig-tamper-demo` & `baton.py demo` JSON, 128-bit fencing, loopback RPC & leak sentinel |
| [RFC.md](RFC.md) | Technical RFC proposing four native platform primitives for Antigravity |
| [CHANGELOG.md](CHANGELOG.md) | Release notes for `v0.1.2` (multi-lane `L<n>#<s>` refs & orthogonal SQLite WAL schema `v2`), `v0.1.1`, and `v0.1.0` |
| [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) | Immutable snapshot/manifest schemas, multi-lane refs, deterministic trimming order, and exit codes (`0..7`, `20`, `21`) |

## Author & Official Channels

Baton Relay is originally designed, built, and maintained by [@yts8885](https://github.com/yts8885). Watch the official Chinese walkthrough and benchmark demo video on Bilibili: [BV1wakvz4EtA](https://www.bilibili.com/video/BV1wakvz4EtA/) (channel: [yts8885, UID: 163160](https://space.bilibili.com/163160)).

## Acknowledgments

Special thanks to GitHub user [@YimingYang23](https://github.com/YimingYang23) for their valuable help and support.

Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE).
