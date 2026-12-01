# Installing & Verifying Baton Relay

Baton Relay ships as two host-specific release bundles plus a standalone deterministic zipapp (`baton.pyz`), all generated from one standard-library source tree (`Python 3.10+`, `Git 2.30+`).

## 1. Verify Before Executing (Supply-Chain Gate)

Every tagged GitHub Release publishes four artifacts built from an immutable commit with SHA-pinned GitHub Actions:

- `baton.pyz` (standalone zero-dependency zipapp)
- `antigravity-plugin.zip` (Antigravity native plugin bundle)
- `universal-skill/baton-relay.zip` (universal cross-platform skill bundle)
- `SHA256SUMS` (full SHA-256 digests of all three deliverables)

### Verify Checksums & Attestations

```bash
# 1. Verify SHA256SUMS locally
sha256sum -c SHA256SUMS

# 2. Verify GitHub Artifact Attestations provenance (requires GitHub CLI)
gh attestation verify dist/baton.pyz --owner baton-relay
gh attestation verify dist/antigravity-plugin.zip --owner baton-relay
gh attestation verify dist/universal-skill/baton-relay.zip --owner baton-relay
```

### Independent Local Rebuild Check (Zero Execution of Downloaded Binaries)

From the exact release tag checkout, rebuild and compare byte-for-byte without running the downloaded `.pyz`:

```bash
python3 -B scripts/build_pyz.py --verify dist/baton.pyz
python3 -B scripts/build_dist.py --verify
```

All three copies of `baton.pyz` (standalone `dist/baton.pyz`, `antigravity-plugin.zip:skills/baton-relay/scripts/baton.pyz`, and `universal-skill/baton-relay.zip:baton-relay/scripts/baton.pyz`) must match byte-for-byte.

## 2. Suite 1: Antigravity Native Plugin (`agy 1.5.15` Verified)

### Offline Verified Local Bundle Install

```bash
unzip antigravity-plugin.zip -d ./antigravity-plugin
agy plugin validate --strict --json ./antigravity-plugin
agy plugin install ./antigravity-plugin
```

Expected validation summary: `0` errors, `0` warnings (`1` skill, `1` rule, `1` hook).

### Direct Repository URL Template

```bash
agy plugin install https://github.com/baton-relay/baton-relay
```

### Runtime Environment Variables

- `ANTIGRAVITY_LS_ADDRESS` & `ANTIGRAVITY_CSRF_TOKEN`: Provided automatically by Antigravity for local loopback `product.v1.ConversationService` RPCs. Never write tokens to disk.
- `PLUGIN_DATA` (or `BATON_STATE_DIR`): User-local storage root for SQLite state, snapshots, manifests, and leases.
- `ANTIGRAVITY_MODEL_MAP` (optional JSON object): Maps alias names (`{"pro": "<valid-model-id>"}`) when forwarding target models explicitly. Unmapped models fail closed (`MODEL_MAPPING_MISSING`).

## 3. Suite 2: Universal Cross-Platform Skill

### Offline Verified Release Archive Install (All Hosts, T0 Ready)

```bash
unzip baton-relay.zip -d ./baton-relay-skill
python3 -B ./baton-relay-skill/baton-relay/scripts/baton.pyz demo
```

Place the extracted `baton-relay/` directory into your host's user-level skills directory (for example `~/.claude/skills/baton-relay` or `~/.gemini/skills/baton-relay`).

### Version-Pinned Open Skills CLI Template

Git tracks only readable standard-library modules (`skills/baton-relay/scripts/baton_core/`, zero `.pyz` files). Pin both CLI version and full commit SHA:

```bash
npx skills@<CLI_VERSION> add \
  https://github.com/baton-relay/baton-relay/tree/<FULL_COMMIT_SHA>/skills/baton-relay \
  --skill baton-relay --global
```

### Claude Code Marketplace Template (Live-Verified on Plan OAuth `2.1.330`)

> [!NOTE]
> **Live Verification Scope & Boundaries:** `.claude-plugin/marketplace.json`, `.claude-plugin/plugin.json`, T1 hooks (`PreToolUse`, `Stop`), and T2 `--runner claude` passed `C0-C4` (5/5 PASS) and `R3` 2-hop live telemetry verification on Windows 11 Plan OAuth (`claude 2.1.330`, `claude-fable-5-2` / `claude-opus-5-5`): (1) live `C2` `Read(limit=60)` passed through without hitting the large-read cap, so non-empty `additionalContext` injection is covered by offline `C0` contracts; (2) `Stop` hook extension keys (`action`/`advisory`/`usage`) returned `outcome=success` on `2.1.330`; (3) `1M/128K` models (`U=872K >> 132K`) still lock the `75K / 100K / 120K` quality ceiling (`Q=120K`). `R3` live verification confirmed 2-hop T2 `stream-json` telemetry/cost (`peak_context_tokens=47,595`, `total_cost_usd=$0.7131`, exact T1/T2 token parity `40,804`/`47,595`, `parent_tool_use_id` filtering) and Windows `MAX_PATH` (`>240`-char) safety. On Windows Claude Desktop, if `claude.exe` is not on `%PATH%`, locate the bundled CLI under `%LOCALAPPDATA%\Claude-Data\...\claude.exe`.

```bash
claude plugin marketplace add "baton-relay/baton-relay#v0.1.0"
claude plugin install baton-relay@baton-relay-tools
```

### Optional T1 Lifecycle Hooks & T2 Headless Loop

- **T1 (Claude Code [Live-Verified `2.1.330`] / Gemini CLI [Live-Verified `0.71.1`, `G1-G4` PASS])**: Merge the non-blocking hook definitions from `adapters/universal/claude_settings_snippet.json` or `adapters/universal/gemini_settings_snippet.json` into your host's user settings file. Hooks emit only advisory JSON on stdout and never block or mutate repositories. On Claude Code `2.1.330`, live `C2` and `R3` validated 3-part `transcript.jsonl` accounting (matching T2 `stream-json` occupancy bit-for-bit across hops) and `Stop` extension keys (`outcome=success`), while `Read(limit=60)` passed through (non-empty `additionalContext` covered by offline `C0`). On Gemini CLI `0.71.1` (`gemini-3.8-flash`), live `G2` validated `AfterModel` exact `promptTokenCount` persistence (`10,605 -> 22,823`; `cached: 0 -> 10,128`, `cache_semantics=included_in_input`) and model-visible dual advisories (large-read `> 48 KiB` + hard-stop context gate) via `BeforeTool`/`AfterTool`/`BeforeAgent` with `hook_stderr_error=false`.
- **T2 (Explicit Outer Headless Loop)**: Invoke `adapters/universal/t2_loop.py` with `--allow-headless-exec`, explicit `--runner` (`codex`, `dsh`, `claude`, and `gemini` are live-verified in `v0.1.0`; `claude` default template passes `--output-format stream-json --verbose` with stdin fallback for multiline/long prompts and live-verified `R3` `peak_context_tokens` / `total_cost_usd` streaming; `gemini` `0.71.1` live `G3`/`G4` verified 2-hop `terminal_complete` relay [`17,001 -> 23,737` peak, `73,132 -> 148,307` billing input, `included_in_input`] and `2.69s` `hop_timeout` watchdog kill-tree with `0` lingering processes, excluding 108-trial CLI benchmark runs), `--max-batons`, `--max-cost-usd`, and `--cooldown-seconds`. Signals are written solely under `$BATON_STATE_DIR/signals/<workspace_key>/.handoff_ready.json`.

## 4. Same-Machine Dual-Install Deduplication

Running multiple coding agents or plugin managers on the same workstation can register `baton-relay` twice or launch conflicting automation drivers:

1. **Prevent duplicate skill entries**: If you install via a plugin manager (`agy plugin install` or `claude plugin install`), remove any manual standalone copy of `baton-relay/` from that same host's local skills directory (or disable the duplicate registration in host settings).
2. **Prevent concurrent automation drivers**: Never enable the Antigravity native auto-dispatch hooks and the T2 `t2_loop.py` outer runner simultaneously on the same Git worktree. `BatonStore` enforces `WORKTREE_DRIVER_MUTEX` (`exit 5`) per canonical worktree path and refuses concurrent ownership.
3. **Cross-host state sharing**: Different T0 hosts on the same machine can explicitly share `BATON_STATE_DIR` (bound by canonical worktree root and `workspace_key`). Across different filesystems, transfer the immutable snapshot and manifest and verify full SHA-256 digests locally.

## 5. Host Verification & GitHub Topics Policy

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-cross-platform-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-cross-platform-light.svg">
    <img alt="Cross-Platform Architecture and v0.1.0 Honest Verification Matrix" src="docs/assets/fig-cross-platform-light.svg" width="920">
  </picture>
</div>

> [!NOTE]
> **v0.1.0 Live-Test Coverage:** End-to-end live-host verification in `v0.1.0` covers **Antigravity (`agy 1.5.15`, Desktop & AGY CLI parity)**, **Codex (CLI & Desktop)**, **DeepSeek (`dsh` CLI & Desktop)**, **Claude Code (`2.1.330`, Windows 11 Plan OAuth, `C0-C4` 5/5 PASS + `R3` 2-hop T2 streaming telemetry/cost & Windows `MAX_PATH` live PASS)**, and **Gemini CLI (`0.71.1`, `gemini-3.8-flash`, `G1-G4` PASS: skill discovery `baton-relay [Enabled]`, T1 `AfterModel` + dual advisories, 2-hop T2 relay, and `2.69s` watchdog kill-tree with `0` lingering processes; excludes the 108-trial CLI benchmark)**. Only **Cursor / OpenCode / Cline** use `T0 Structural Fallback`, and `*Claude Desktop Code` in the benchmark cohort ([BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json)) remains an unassisted single-session parity baseline only.

### Full Host Telemetry & Capability Matrix

| Host / Client | Telemetry Accuracy & Hook Visibility | Relay Tier (`T0/T1/T2/Native`) | Default Gate Profile | Release Status & Known Caveats |
| --- | --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15`)** | Exact single-turn JSONL when emitted (`unknown` if omitted); visible `PreInvocation`/`PreToolUse`/`SessionStart` | Native 5-hook plugin + Connect RPC (T0 compatible) | `antigravity-1m` (provisional `1M/32K -> 75K/100K/120K`) | **Live-Verified (`agy 1.5.15`)**: strict `agy plugin validate` (`0` errors, `0` warnings) passed; `PostInvocation` token fields optional and auto-compact limit undocumented (Desktop `124.4k-127.6k` / `2.12M-2.30M` & `AGY CLI` `124.3k` / `2.15M` parity verified, `5/5` pass) |
| **Codex (CLI & Desktop)** | Single-turn `inclusive` occupancy via rollout `last_token_usage`, `app-server` `thread/tokenUsage/updated` (`last`), or `turn.completed.usage`; Desktop parity tested (`475k` window) | T0 + T2 (`codex exec -C <worktree>`) | `codex-272k` / `codex-400k` / `codex-1m` (`75K/100K/120K`) | **Live-Verified (CLI & Desktop end-to-end; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `244.1k` peak, `6.99M` task / `9.23M` full billed = `4.11x` CLI `baton T2 Q=120k`) |
| **DeepSeek (`dsh` CLI & Desktop)** | Single-turn `exclusive` occupancy (`inputTokens + cacheReadTokens + cacheWriteTokens`) from committed `assistant/message` (`data.usage`); Desktop parity tested (`1M / 727k` threshold) | T0 + T1 + T2 (`dsh --profile headless --json -`) | `default` (`1M` nominal -> `75K/100K/120K`; pass `--compact-limit` when capped) | **Live-Verified (CLI & Desktop end-to-end; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `265.4k` task / `352.1k` full peak, `8.78M` task / `29.71M` full billed = `2.02x-2.64x` CLI `baton T2`, `+20.94M` tail) |
| **Claude Code (`2.1.330`)** | Exact 3-part occupancy (`input + cached + cache_creation`) via `stream-json` `assistant.message.usage` (filtering `parent_tool_use_id`), `transcript.jsonl` `256 KiB` tail, or `context_window.current_usage`; `result.total_cost_usd` billing; permission-neutral `PreToolUse` | T0 + T1 (`PreToolUse`, `Stop`) + T2 (`claude -p --output-format stream-json --verbose`) | `claude-200k` / `claude-1m` (`75K/100K/120K`; `1M/128K` models still lock `Q=120K`) | **Live-Verified (`2.1.330`, Plan OAuth, `C0-C4` + `R3` PASS)**: (1) `C2` `Read(limit=60)` passed through (non-empty `additionalContext` covered by `C0`); (2) `Stop` ext keys `outcome=success`; (3) `R3` live 2-hop T2 stream telemetry/cost (`47,595` peak, `$0.7131`, exact T1/T2 parity) & Windows `MAX_PATH` verified; Windows Desktop CLI path `%LOCALAPPDATA%\Claude-Data\...\claude.exe`; `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` lowers `C` |
| **Gemini CLI (`0.71.1`)** | Exact `promptTokenCount` (`cache_semantics="included_in_input"`) persisted via `AfterModel` to `state_dir`; `BeforeTool`/`AfterTool`/`BeforeAgent` emit model-visible `additionalContext` (large-read `> 48 KiB` + gate); compat `AfterAgent` has `model_visible_injection: false` | T0 + T1 + T2 (`gemini -p`) | `gemini-1m` (`1048576/0/C=524288`, `window_mode=separate_input -> 75K/100K/120K`) | **Live-Verified (`0.71.1`, `G1-G4` PASS)**: `G1` skill discovery (`baton-relay [Enabled]`); `G2` `AfterModel` (`10,605 -> 22,823`, `cached: 0 -> 10,128`) + dual advisory (`hook_stderr_error=false`); `G3` 2-hop T2 (`terminal_complete`, `17,001 -> 23,737` peak, `73,132 -> 148,307` billing input, `included_in_input`); `G4` `2.69s` `hop_timeout` kill-tree (`0` lingering); excludes 108-trial CLI benchmark; legacy `BeforeTool`/`AfterAgent`-only layouts lack `promptTokenCount` persistence |
| **Cursor / OpenCode / Cline (T0 Hosts)** | No verified external single-turn token telemetry (`confidence: "unknown"`); no verified T1 hooks | T0 Manual CLI + Structural Fallback (`baton.py` / `baton.pyz`) | `shared-128k` (`51K/69K/83K`), `shared-64k` (`21K/29K/35K`), or `default` | **T0 Structural Fallback**: pack via T0 fallback at stage `exit_gate`, `12` top-level tool rounds, or `128 KiB` delivered tool output (`<state_dir>/plans/<workspace_key>.plan.json`) |

### GitHub Topics Policy & Install Listing

| Host | Live Install Status | Direct Install Listed? | GitHub Topic Policy |
| --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15`)** | Isolated install + strict validate passed (live-verified) | Yes | Add `antigravity`, `antigravity-skills` |
| **Codex CLI** | Live end-to-end T0/T2 benchmark verified; T1 hooks version-dependent | Offline zip + T0/T2 | Add `codex` where T0/T2 workflow applies |
| **DeepSeek CLI (`dsh`)** | Live end-to-end T0/T2 benchmark verified; T1/T2 contracts green | Offline zip + T0/T2 | Add `deepseek` where T0/T2 workflow applies |
| **Claude Code (`2.1.330`)** | Live `C0-C4` (5/5 PASS) + `R3` 2-hop T2 streaming telemetry/cost & Windows `MAX_PATH` PASS on Plan OAuth (`plugin validate` 0 err/warn, T1 hooks, T2 relay, C4 watchdog) | Marketplace template + T1/T2 | Add `claude-code` |
| **Gemini CLI (`0.71.1`)** | Live `G1-G4` PASS (`0.71.1`, `gemini-3.8-flash`: Skill discovery `baton-relay [Enabled]`, T1 `AfterModel` + dual advisory, 2-hop T2 relay, `2.69s` watchdog kill-tree `0` lingering; excludes 108-trial CLI benchmark) | Skill dir + T1/T2 | Add `gemini-cli` |
| **Cursor / OpenCode / Cline** | T0 CLI only; T1/T2 unverified | Offline zip T0 only | Withhold `cursor` topic until live install passes |

Baseline repository topics always applied: `agent-skills`, `context-engineering`, `session-handoff`.
