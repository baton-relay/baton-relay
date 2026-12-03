# Installing & Verifying Baton Relay

Baton Relay ships as a unified cross-host installer (`scripts/install.py`), two host-specific release bundles, and a standalone deterministic zipapp (`baton.pyz`), all generated from one standard-library source tree (`Python 3.10+`, `Git 2.30+`).

## 1. AI-Assisted Install Protocol

If you asked an AI coding assistant to "install Baton Relay for me," or want deterministic zero-guesswork setup from a terminal, follow this 4-step protocol (`scripts/install.py` runs purely offline using the Python standard library and creates a timestamped backup before modifying any settings JSON):

1. **Clone or unpack release**:
   `git clone https://github.com/baton-relay/baton-relay && cd baton-relay` (or extract `baton-relay.zip` from Releases; verify checksums and attestations in [Section 5](#5-supply-chain-verification-verify-before-executing) before running downloaded binaries).
2. **Dry-run host detection & plan preview**:
   ```bash
   python3 -B scripts/install.py --host auto --dry-run --json
   ```
   Inspects installed hosts, target skill/settings locations, and potential dual-install conflicts without writing any files.
3. **Execute install**:
   - **Antigravity**:
     ```bash
     agy plugin install https://github.com/baton-relay/baton-relay
     # Or via unified installer:
     python3 -B scripts/install.py --host antigravity --json
     ```
   - **Other hosts** (`claude`, `codex`, `gemini`, `dsh`, `cursor`, `generic`):
     ```bash
     python3 -B scripts/install.py --host <host> [--with-hooks] --json
     ```
     Pass `--with-hooks` for **Claude Code** (`claude`) or **Gemini CLI** (`gemini`) to merge absolute `sys.executable` + `t1_hooks.py` command paths safely with a timestamped backup into `settings.json` (never copy fragile relative `adapters/universal/t1_hooks.py` paths into user-level settings).
4. **Verify & check dual-install deduplication** (plus clean rollback):
   ```bash
   python3 -B scripts/install.py --host <host> --verify --json
   # Clean rollback if needed:
   python3 -B scripts/install.py --host <host> --uninstall --json
   ```

### Standard Host Paths & Automation Tier

| Host (`--host`) | Default Skill Path | Settings Path | `--with-hooks` & Automation Tier |
| --- | --- | --- | --- |
| `antigravity` | `~/.gemini/antigravity/skills/baton-relay` (or `agy` plugin store) | Plugin-managed (`hooks.json`) | **No** (Native 5-hook plugin + Connect RPC; prefer `agy plugin install`) |
| `claude` | `~/.claude/skills/baton-relay` | `~/.claude/settings.json` | **Yes** (`PreToolUse`, `Stop`; T0 + T1 + T2) |
| `gemini` | `~/.gemini/skills/baton-relay` | `~/.gemini/settings.json` | **Yes** (`BeforeTool`, `AfterModel`, `AfterTool`, `BeforeAgent`, `AfterAgent`; T0 + T1 + T2) |
| `codex` | `~/.codex/skills/baton-relay` | `~/.codex/config.toml` (N/A for T1) | **No** (T0 + T2 `codex exec`) |
| `dsh` | `~/.dsh/skills/baton-relay` | `~/.dsh/settings.json` (N/A for T1 hooks) | **No** (T0 + T1 contract + T2 `dsh`) |
| `cursor` | `~/.cursor/skills/baton-relay` | `~/.cursor/` (no verified T1 hooks) | **No** (T0 Structural Fallback) |
| `generic` | `~/.agents/skills/baton-relay` (or custom `--target`) | N/A | **No** (T0 Manual CLI / Structural Fallback) |

## 2. Host-Specific Suites & Manual Setup

### Suite 1: Antigravity Native Plugin (`agy 1.5.15` & `1.5.21` Verified)

#### Offline Verified Local Bundle Install

```bash
unzip antigravity-plugin.zip -d ./antigravity-plugin
python3 -B scripts/validate_plugin.py --mode dist --json ./antigravity-plugin
# Equivalent bare strict check on the packaged directory:
agy plugin validate --strict --json ./antigravity-plugin
agy plugin install ./antigravity-plugin
```

Expected validation summary on the packaged directory: `0` errors, `0` warnings (`1` skill, `1` rule, `1` hook, plus packaged `README.md` and `assets/logo.svg`). When validating directly against a multi-tool source checkout that includes a root `AGENTS.md`, run `python3 -B scripts/validate_plugin.py --mode source --json .` (also used by `scripts/install.py --host antigravity`), which filters **only** `severity == "warning"` on root `AGENTS.md` while keeping all other warnings and errors blocking.

#### Direct Repository URL Template

```bash
agy plugin install https://github.com/baton-relay/baton-relay
```

#### Cross-Platform Hook Launcher, Stop Boundaries & Reconcile CLI

- **Cross-platform bootstrap (`launch_hook.cmd`)**: All five entries in `hooks.json` invoke `./adapters/antigravity/launch_hook.cmd --event <Event>` (a Batch/POSIX polyglot launcher that resolves `BATON_PYTHON`, `python3`, `python`, or Windows `py -3` with Python `>= 3.10` before running `adapters/antigravity/run_hook.py`), avoiding Windows Microsoft Store `python3` alias (`9009`) failures.
- **Conservative `Stop` auto-dispatch**: Standard `Stop` hook payloads default to `allow` with `0` conversations created (use manual `pack`/`resume` by default). Automatic dispatch fires only when explicitly opted in, the turn ends cleanly (`NO_TOOL_CALL`, `fullyIdle == true`, `continuationActive == false`, empty `error`), a verified non-terminal manifest exists, and workspace (`cwd`/`workspacePaths[]`) plus target model (`modelName`) resolve unambiguously.
- **Explicit reconciliation (`--reconcile`)**: If an external `CreateConversation` RPC terminates with `unknown` transport status, run `python3 -B adapters/antigravity/run_hook.py --reconcile <handoff_id>` (exit `0` = `reconciled`/`bound` on 1 top-level match; exit `1` = `not_found`/`pending` on 0 matches; exit `2` = `ambiguous`/`pending` on `>= 2` matches).

#### Runtime Environment Variables

- `ANTIGRAVITY_LS_ADDRESS` & `ANTIGRAVITY_CSRF_TOKEN`: Provided automatically by Antigravity for local loopback `product.v1.ConversationService` RPCs. Never write tokens to disk.
- `PLUGIN_DATA` (or `BATON_STATE_DIR`): User-local storage root for SQLite state, snapshots, manifests, and leases. Note that `PLUGIN_DATA` is injected by Antigravity for globally installed plugins; workspace-local unpacked plugins fall back to `BATON_STATE_DIR` or the default user-local directory.
- `BATON_PYTHON` (optional): Explicit path to a Python `>= 3.10` executable preferred by `launch_hook.cmd`.
- `ANTIGRAVITY_MODEL_MAP` (optional JSON object): Maps alias names (`{"pro": "<valid-model-id>"}` or `{"auto": "<valid-model-id>"}`) when forwarding target models explicitly. Unmapped models fail closed (`MODEL_MAPPING_MISSING`).

### Suite 2: Universal Cross-Platform Skill

#### Offline Verified Release Archive Install (All Hosts, T0 Ready)

```bash
unzip baton-relay.zip -d ./baton-relay-skill
python3 -B ./baton-relay-skill/baton-relay/scripts/baton.pyz demo
```

Use `python3 -B scripts/install.py --host <host> --json`, or manually place the extracted `baton-relay/` directory into your host's user-level skills directory (for example `~/.claude/skills/baton-relay` or `~/.gemini/skills/baton-relay`).

#### Version-Pinned Open Skills CLI Template

Git tracks only readable standard-library modules (`skills/baton-relay/scripts/baton_core/`, zero `.pyz` files). Pin both CLI version and full commit SHA:

```bash
npx skills@<CLI_VERSION> add \
  https://github.com/baton-relay/baton-relay/tree/<FULL_COMMIT_SHA>/skills/baton-relay \
  --skill baton-relay --global
```

#### Claude Code Marketplace Template

```bash
claude plugin marketplace add "baton-relay/baton-relay#v0.1.0"
claude plugin install baton-relay@baton-relay-tools
```

See [Section 4](#4-host-verification--github-topics-policy) for live-verified `2.1.330` (`C0-C4`, `R3`) verification scope, boundaries, and Windows Claude Desktop CLI path notes.

#### Optional T1 Lifecycle Hooks & T2 Headless Loop

- **T1 (Claude Code / Gemini CLI)**: Recommended setup is `python3 -B scripts/install.py --host <claude|gemini> --with-hooks --json`, which resolves and writes the absolute `sys.executable` + `t1_hooks.py` command path with a timestamped backup into `settings.json` instead of fragile relative `adapters/universal/t1_hooks.py` paths from `adapters/universal/claude_settings_snippet.json` or `adapters/universal/gemini_settings_snippet.json`. Hooks emit only advisory JSON on stdout and never block or mutate repositories.
- **T2 (Explicit Outer Headless Loop)**: Invoke `adapters/universal/t2_loop.py` with `--allow-headless-exec`, explicit `--runner` (`codex`, `dsh`, `claude`, and `gemini` are live-verified in `v0.1.0`), `--max-batons`, `--max-cost-usd`, and `--cooldown-seconds`. Signals are written solely under `$BATON_STATE_DIR/signals/<workspace_key>/.handoff_ready.json`. See [Section 4](#4-host-verification--github-topics-policy) for Claude `stream-json` and Gemini `G3`/`G4` T2 details.

## 3. Same-Machine Dual-Install Deduplication

Running multiple coding agents or plugin managers on the same workstation can register `baton-relay` twice or launch conflicting automation drivers (`python3 -B scripts/install.py --host <host> --verify --json` automatically checks for dual-install conflicts):

1. **Prevent duplicate skill entries**: If you install via a plugin manager (`agy plugin install` or `claude plugin install`), remove any manual standalone copy of `baton-relay/` from that same host's local skills directory (or disable the duplicate registration in host settings).
2. **Prevent concurrent automation drivers**: Never enable the Antigravity native auto-dispatch hooks and the T2 `t2_loop.py` outer runner simultaneously on the same Git worktree. `BatonStore` enforces `WORKTREE_DRIVER_MUTEX` (`exit 5`) per canonical worktree path and refuses concurrent ownership.
3. **Cross-host state sharing**: Different T0 hosts on the same machine can explicitly share `BATON_STATE_DIR` (bound by canonical worktree root and `workspace_key`). Across different filesystems, transfer the immutable snapshot and manifest and verify full SHA-256 digests locally.

## 4. Host Verification & GitHub Topics Policy

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-cross-platform-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-cross-platform-light.svg">
    <img alt="Cross-Platform Architecture and v0.1.0 Honest Verification Matrix" src="docs/assets/fig-cross-platform-light.svg" width="920">
  </picture>
</div>

> [!NOTE]
> **Live-Test Coverage (`v0.1.0` & `v0.1.1`):** End-to-end live-host verification covers **Antigravity (`agy 1.5.15` Desktop/CLI parity in `v0.1.0`, plus `agy 1.5.21` 17/17 live 5-hook round-trip & strict `protojson` verification in `v0.1.1`)**, **Codex (CLI & Desktop)**, **DeepSeek (`dsh` CLI & Desktop)**, **Claude Code (`2.1.330`, Plan OAuth, `C0-C4` + `R3`)**, and **Gemini CLI (`0.71.1`, `G1-G4`, excluding the 108-trial CLI benchmark)**. **Cursor / OpenCode / Cline** use `T0 Structural Fallback`, and `*Claude Desktop Code` in [BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json) is an unassisted single-session parity baseline only.

### Full Host Telemetry & Capability Matrix

| Host / Client | Telemetry Accuracy & Hook Visibility | Relay Tier (`T0/T1/T2/Native`) | Default Gate Profile | Release Status & Summary |
| --- | --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15` / `1.5.21`)** | Standard `agy 1.5.21` `PostInvocation` stdin delivers `invocationNum`/`initialNumSteps` only (`0` token fields -> numeric gate stays `unknown`, falling back to T0 structural boundaries unless verified extended telemetry is supplied); `PreToolUse` emits strict `protojson` `reason` (`> 500` lines / `> 48 KiB`, `toolCall.args.Path`); `PreInvocation` emits `injectSteps[].systemMessage` (model steering live-verified; `metadata.user_markdown` passes strict `protojson` with inline UI rendering as documented host contract); `SessionStart` relies primarily on `CreateConversation.prompt` | Native 5-hook plugin (`launch_hook.cmd`) + Connect RPC (T0 compatible; opt-in `Stop` auto-dispatch + `--reconcile` CLI) | `antigravity-1m` (provisional `1M/32K -> 75K/100K/120K`; T0 fallback without token telemetry) | **Live-Verified (`agy 1.5.15` & `1.5.21`)**: `dist` bare `--strict` `0` err/`0` warn (`validate_plugin.py --mode source` filters root `AGENTS.md` warning only); `17/17` live `launch_hook.cmd` hook calls & strict `protojson` verified; Desktop `124.4k-127.6k` & `AGY CLI` `124.3k` parity (`5/5` pass) |
| **Codex (CLI & Desktop)** | Single-turn `inclusive` occupancy via rollout `last_token_usage`, `app-server` `thread/tokenUsage/updated` (`last`), or `turn.completed.usage` (`475k` Desktop window) | T0 + T2 (`codex exec -C <worktree>`) | `codex-272k` / `codex-400k` / `codex-1m` (`75K/100K/120K`) | **Live-Verified (CLI & Desktop; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `244.1k` peak, `6.99M` task / `9.23M` full billed = `4.11x` CLI `baton T2 Q=120k`) |
| **DeepSeek (`dsh` CLI & Desktop)** | Single-turn `exclusive` occupancy (`inputTokens + cacheReadTokens + cacheWriteTokens`) from committed `assistant/message` (`data.usage`; `1M / 727k` threshold) | T0 + T1 + T2 (`dsh --profile headless --json -`) | `default` (`1M` nominal -> `75K/100K/120K`; pass `--compact-limit` when capped) | **Live-Verified (CLI & Desktop; see [BENCHMARKS.md](BENCHMARKS.md))**: CLI P2/P3A/P3B (`0` compactions) + Desktop parity (`5/5` pass, `265.4k` task / `352.1k` full peak, `8.78M` task / `29.71M` full billed = `2.02x-2.64x` CLI `baton T2`, `+20.94M` tail) |
| **Claude Code (`2.1.330`)** | Exact 3-part occupancy (`input + cached + cache_creation`) via `stream-json` `assistant.message.usage` (filtering `parent_tool_use_id`), `transcript.jsonl` `256 KiB` tail, or `context_window.current_usage`; `result.total_cost_usd` billing; permission-neutral `PreToolUse` | T0 + T1 (`PreToolUse`, `Stop`) + T2 (`claude -p --output-format stream-json --verbose`) | `claude-200k` / `claude-1m` (`75K/100K/120K`; `1M/128K` models lock `Q=120K`) | **Live-Verified (Plan OAuth, `C0-C4` + `R3` PASS)**: `.claude-plugin` manifest, T1 `transcript.jsonl` / T2 `stream-json` exact parity, and Windows `MAX_PATH` safety verified (see consolidated boundaries below) |
| **Gemini CLI (`0.71.1`)** | Exact `promptTokenCount` (`cache_semantics="included_in_input"`) persisted via `AfterModel` to `state_dir`; `BeforeTool`/`AfterTool`/`BeforeAgent` emit model-visible `additionalContext` (large-read `> 48 KiB` + gate); compat `AfterAgent` has `model_visible_injection: false` | T0 + T1 + T2 (`gemini -p`) | `gemini-1m` (`1048576/0/C=524288`, `window_mode=separate_input -> 75K/100K/120K`) | **Live-Verified (`G1-G4` PASS, excludes 108-trial CLI benchmark)**: skill discovery, `AfterModel` persistence + dual advisory, 2-hop T2 relay, and `2.69s` watchdog kill-tree verified (see details below) |
| **Cursor / OpenCode / Cline (T0 Hosts)** | No verified external single-turn token telemetry (`confidence: "unknown"`); no verified T1 hooks | T0 Manual CLI + Structural Fallback (`baton.py` / `baton.pyz`) | `shared-128k` (`51K/69K/83K`), `shared-64k` (`21K/29K/35K`), or `default` | **T0 Structural Fallback**: pack via T0 fallback at stage `exit_gate`, `12` top-level tool rounds, or `128 KiB` delivered tool output (`<state_dir>/plans/<workspace_key>.plan.json`) |

### Consolidated Live-Host Boundaries (Claude Code & Gemini CLI)

- **Claude Code (`2.1.330`, Windows 11 Plan OAuth, `claude-fable-5-2` / `claude-opus-5-5`)**: `.claude-plugin/marketplace.json`, `.claude-plugin/plugin.json`, T1 hooks (`PreToolUse`, `Stop`), and T2 `--runner claude` (stdin fallback for multiline/long prompts) passed `C0-C4` (`5/5` PASS) and `R3` 2-hop live verification (`peak_context_tokens=47,595`, `total_cost_usd=$0.7131`, exact T1 `transcript.jsonl` / T2 `stream-json` parity `40,804`/`47,595`, Windows `>240`-char `MAX_PATH` safety). Boundaries: (1) live `C2` `Read(limit=60)` passed through below the large-read cap, so non-empty `additionalContext` injection is covered by offline `C0` contracts; (2) `Stop` extension keys (`action`/`advisory`/`usage`) returned `outcome=success`; (3) `1M/128K` models (`U=872K >> 132K`) still lock `Q=120K`. On Windows Claude Desktop, locate `%LOCALAPPDATA%\Claude-Data\...\claude.exe` if missing from `%PATH%`; `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` lowers `C`.
- **Gemini CLI (`0.71.1`, `gemini-3.8-flash`)**: Passed `G1-G4` (excludes the 108-trial CLI benchmark): `G1` skill discovery (`baton-relay [Enabled]`); `G2` `AfterModel` `promptTokenCount` persistence (`10,605 -> 22,823`, `cached: 0 -> 10,128`, `cache_semantics=included_in_input`) + dual advisory (`hook_stderr_error=false`); `G3` 2-hop T2 `terminal_complete` relay (`17,001 -> 23,737` peak, `73,132 -> 148,307` billing input); `G4` `2.69s` `hop_timeout` kill-tree (`0` lingering processes). Legacy `BeforeTool`/`AfterAgent`-only layouts lack `promptTokenCount` persistence.

### GitHub Topics Policy & Install Listing

| Host | Live Install Status | Direct Install Listed? | GitHub Topic Policy |
| --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15` / `1.5.21`)** | Isolated install, dual-mode `validate_plugin.py`, & 17/17 live 5-hook round-trip passed | Yes | Add `antigravity`, `antigravity-skills` |
| **Codex CLI** | Live end-to-end T0/T2 benchmark verified; T1 hooks version-dependent | `install.py` / Offline zip + T0/T2 | Add `codex` where T0/T2 workflow applies |
| **DeepSeek CLI (`dsh`)** | Live end-to-end T0/T2 benchmark verified; T1/T2 contracts green | `install.py` / Offline zip + T0/T2 | Add `deepseek` where T0/T2 workflow applies |
| **Claude Code (`2.1.330`)** | Live `C0-C4` (`5/5` PASS) + `R3` 2-hop T2 streaming & `MAX_PATH` PASS on Plan OAuth | Marketplace + `install.py --with-hooks` | Add `claude-code` |
| **Gemini CLI (`0.71.1`)** | Live `G1-G4` PASS (skill discovery, T1 `AfterModel` + dual advisory, 2-hop T2, watchdog; excludes 108-trial CLI benchmark) | Skill dir + `install.py --with-hooks` | Add `gemini-cli` |
| **Cursor / OpenCode / Cline** | T0 CLI only; T1/T2 unverified | `install.py` / Offline zip T0 only | Withhold `cursor` topic until live install passes |

Baseline repository topics always applied: `agent-skills`, `context-engineering`, `session-handoff`.

## 5. Supply-Chain Verification (Verify Before Executing)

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
