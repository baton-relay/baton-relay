# Host Adapters & Capability Matrix

Baton Relay separates host integration into progressive tiers (`T0` / `T1` / `T2` / Native) so target repositories stay clean, untrusted environments never receive accidental auto-restarts, and context thresholds adapt honestly to each host's window and telemetry limits.

## Honest Host Capability Matrix

> [!NOTE]
> **Live Verification Scope (`v0.1.0` & `v0.1.1`):** End-to-end live-host verification covers **Antigravity (`agy 1.5.15` Desktop/CLI parity in `v0.1.0`, plus `agy 1.5.21` 17/17 live 5-hook round-trip & strict `protojson` verification in `v0.1.1`)**, **Codex CLI**, **DeepSeek CLI (`dsh`)**, **Claude Code (`2.1.330`, Windows 11 Plan OAuth, `C0-C4` 5/5 PASS + `R3` 2-hop T2 streaming telemetry/cost & Windows `MAX_PATH` live PASS)**, and **Gemini CLI (`0.71.1`, `gemini-3.8-flash`, `G1-G4` PASS: skill discovery, T1 `AfterModel` + dual advisories, 2-hop T2 relay, and `2.69s` watchdog kill-tree; excludes the 108-trial CLI benchmark)**; only **Cursor / OpenCode / Cline** remain on `T0 Structural Fallback`.

| Host / Client | Telemetry Accuracy | Hook Visibility | Automation Tier | Default Profile (`lookahead / soft / hard`) | Known Caveats |
| --- | --- | --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15` / `1.5.21`)** | Standard `agy 1.5.21` `PostInvocation` stdin delivers `invocationNum`/`initialNumSteps` only (`0` token fields -> numeric gate stays `unknown` and falls back to T0 structural boundaries); verified extended telemetry preserves `confidence` and `cache_creation_tokens` across round-trips | `PreToolUse` emits strict `protojson` `reason` (`> 500` lines / `> 48 KiB`, `toolCall.args.Path`); `PreInvocation` emits `injectSteps[].systemMessage` (model steering live-verified; `metadata.user_markdown` passes strict `protojson`, inline UI rendering is a documented host contract); `SessionStart` relies primarily on `CreateConversation.prompt`; `PostInvocation` / `Stop` lifecycle | Native Connect RPC + 5 hooks via `launch_hook.cmd` (T0 compatible; opt-in `Stop` auto-dispatch + `--reconcile` CLI) | `antigravity-1m` provisional (`1M / 32K -> 75K / 100K / 120K`; T0 fallback without token telemetry) | **Live-verified (`agy 1.5.15` & `1.5.21`)**: `17/17` unmodified `launch_hook.cmd` calls passed; standard `Stop` payloads create `0` conversations unless explicitly opted in; `0.05-2.0 s` is per-RPC timeout (not total `Stop` duration); recover `unknown` RPCs via `run_hook.py --reconcile <handoff_id>`; `dist` passes bare `--strict`, source root uses `validate_plugin.py --mode source` |
| **Codex CLI** | Single-turn `inclusive` occupancy (`input_tokens` already includes `cached_input_tokens`) via rollout `last_token_usage`, `app-server` `thread/tokenUsage/updated` (`last`), or `turn.completed.usage`; never use cumulative `total_token_usage` | T1 normalized via `extract_codex_usage_observation` / rollout tail | T0 CLI + T2 (`codex exec -C <worktree> -`) | `codex-272k` / `codex-400k` / `codex-1m` (`75K / 100K / 120K`) | **Live-verified (T0/T2 end-to-end)**: must pass external `--state-dir` before subcommands (`python3 -B scripts/baton.pyz --state-dir <ext> --json ...`); `128K` endpoints must select `shared-128k` (`51K / 69K / 83K`) |
| **DeepSeek CLI (`dsh`)** | Single-turn `exclusive` occupancy (`inputTokens + cacheReadTokens + cacheWriteTokens`) from committed `assistant/message` (`data.usage`) or camelCase `usage`/`tokenUsage`/`message.usage` | T1 normalized via `extract_dsh_usage_observation` / session tail | T0 CLI + T2 (`dsh --profile headless --json -`) | `default` (`1M` nominal -> `75K / 100K / 120K`; pass `--compact-limit` when `thresholdRatio` lowers ceiling) | **Live-verified (T0/T2 end-to-end)**: `outputTokens` and `reasoningTokens` are excluded from context occupancy; retry-summed `status/step_end` and `assistant/chunk` are ignored |
| **Claude Code (`2.1.330`)** | Exact 3-part occupancy (`input + cached + cache_creation`) via `stream-json` `assistant.message.usage` (`parent_tool_use_id` filtered), `transcript.jsonl` tail, or `context_window.current_usage`; `result.total_cost_usd` billing | `PreToolUse` emits model-visible `additionalContext` (permission-neutral); `Stop` respects `stop_hook_active` (`outcome=success` with ext keys on `2.1.330`) | T0 CLI + T1 (`PreToolUse`, `Stop`) + T2 (`claude -p --output-format stream-json --verbose`) | `claude-200k` (`200K / 32K -> 75K / 100K / 120K`) or `claude-1m` (`1M / 32K`; `1M/128K` models still lock `75K/100K/120K`) | **Live-verified (Plan OAuth `2.1.330`, `C0-C4` + `R3` PASS)**: `C2` `Read(limit=60)` passthrough (`additionalContext` covered by `C0`); `R3` live 2-hop T2 stream telemetry/cost (`47,595` peak, `$0.7131`, exact T1/T2 parity) & Windows `MAX_PATH` verified; Windows Desktop CLI at `%LOCALAPPDATA%\Claude-Data\...\claude.exe`; `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` lowers `C` (`--compact-limit`) |
| **Gemini CLI (`0.71.1`)** | Exact request-level `promptTokenCount` (`cache_semantics="included_in_input"`) persisted via `AfterModel` to user-local `<state_dir>` | `BeforeTool`, `AfterTool`, and `BeforeAgent` inject model-visible `additionalContext` (large-read `> 48 KiB` + gate); `AfterAgent` is diagnostic only (`model_visible_injection: false`) | T0 CLI + T1 + T2 (`gemini -p`) | `gemini-1m` (`1048576 / 0 / C=524288`, `window_mode="separate_input" -> 75K / 100K / 120K`) | **Live-verified (`0.71.1`, `G1-G4` PASS)**: `G1` skill discovery (`baton-relay [Enabled]`); `G2` `AfterModel` (`10,605 -> 22,823`, `cached: 0 -> 10,128`) + dual advisory (`hook_stderr_error=false`); `G3` 2-hop T2 (`terminal_complete`, `17,001 -> 23,737` peak, `73,132 -> 148,307` billing input, `included_in_input`); `G4` `2.69s` `hop_timeout` kill-tree (`0` lingering); excludes 108-trial CLI benchmark; legacy `BeforeTool`/`AfterAgent`-only configs lack `promptTokenCount` persistence |
| **Cursor / OpenCode / Cline (T0 Hosts)** | No verified external single-turn token telemetry (`confidence: "unknown"`) | None verified (`N/A`) | T0 Manual CLI + Structural Fallback (`baton.py` / `baton.pyz`) | `shared-128k` (`51K / 69K / 83K`), `shared-64k` (`21K / 29K / 35K`), or `default` | Host-internal compaction is opaque; relies on T0 structural triggers (`exit_gate`, `12` rounds, or `128 KiB` output) |

## Unified Gate Policy (`Q / I / C / M`) & Profiles

`src/baton_core/gate_policy.py` decouples the cognitive quality budget (`DEFAULT_QUALITY_BUDGET Q = 120,000`) from the physical/compaction ceiling `U = min(non-None of I, C)` and mandatory pack headroom (`DEFAULT_PACK_HEADROOM M = 12,000`), using `K(x) = 1000 * (x // 1000)`:

- `I = context_window` (`separate_input`) or `context_window - output_reserve` (`shared`); `C = None` if `compact_disabled`, else `compact_limit`.
- `hard = min(Q, K(U - M - 1))`, `soft = K((5 * hard) // 6)`, `lookahead = K((5 * hard) // 8)`.
- Effective ceilings `U >= 132,001` preserve `75K / 100K / 120K`, while tighter shared windows downscale automatically (`shared-128k`: `96K -> 51K / 69K / 83K`; `shared-64k`: `48K -> 21K / 29K / 35K`).

Named profiles (`GATE_PROFILES`): `default`, `antigravity-1m` (`1M/32K`, provisional), `legacy-120k`, `codex-272k` (`272K/32K/C=244800`), `codex-400k` (`400K/128K/C=360000`), `codex-1m` (`1M/32K/C=900000`), `claude-200k` (`200K/32K`, live-verified `2.1.330`), `claude-1m` (`1M/32K`, live-verified `2.1.330`), `gemini-1m` (`1048576/0/C=524288`, `window_mode="separate_input"`, live-verified `0.71.1`), `shared-128k` (`128K/32K -> 51K/69K/83K`), `shared-64k` (`64K/16K -> 21K/29K/35K`).

Precedence order: **CLI flags** > **`BATON_GATE_*` env vars** > **`<state_dir>/gate_policy.json`** > **trusted session metadata** > **named profile**. Always place `--state-dir <external_dir>` and `--json` before the subcommand: `python3 -B scripts/baton.pyz --state-dir /tmp/baton-state --json gate --profile <name>` emits `{"ok": true, "gate": ..., "policy": ...}`. Never place `--state-dir` inside a target repository (`STATE_DIR_INSIDE_WORKTREE`, `exit 2`).

## T1 Non-Invasive Hook Integration

T1 adapters (`adapters/universal/t1_hooks.py`) and `src/baton_core/context_gate.py` read JSON on stdin, write strict hook JSON on stdout, resolve adaptive thresholds through `gate_policy.py`, and log diagnostics only to stderr:

- **Codex CLI (`extract_codex_usage_observation` / `read_codex_rollout_observations`)**:
  - Uses `cache_semantics="inclusive"`: `input_tokens` already includes `cached_input_tokens`. Reads single-turn `payload.info.last_token_usage` (rollout JSONL), `tokenUsage.last` (`thread/tokenUsage/updated`), or `turn.completed.usage`, never cumulative `total_token_usage`.
- **DeepSeek CLI `dsh` (`extract_dsh_usage_observation` / `read_dsh_session_observations`)**:
  - Uses `cache_semantics="exclusive"`: sums `inputTokens + cacheReadTokens + cacheWriteTokens` across committed `assistant/message` (`data.usage`) or camelCase `usage` / `tokenUsage` / `message.usage` / top-level events (`outputTokens` and `reasoningTokens` are excluded from input occupancy; `status/step_end` retry aggregates and `assistant/chunk` are ignored).

- **Claude Code (`adapters/universal/claude_settings_snippet.json` -- Live-Verified on `2.1.330` Plan OAuth)**:
  - **Verification status & boundaries**: Passed live `C0-C4` (5/5 PASS) and `R3` 2-hop live telemetry verification on Windows 11 Plan OAuth (`claude 2.1.330`, `claude-fable-5-2` / `claude-opus-5-5`): (1) live `C2` `Read(limit=60)` passed through without hitting the large-read cap, so non-empty `additionalContext` injection is covered by offline `C0` contracts; (2) `Stop` hook custom extension keys (`action`/`advisory`/`usage`) were accepted with `outcome=success` on `2.1.330`; (3) `1M/128K` models (`U=872K >> 132K`) still lock the `75K / 100K / 120K` quality ceiling (`Q=120K`). `R3` live verification confirmed 2-hop T2 streaming telemetry (`extract_claude_stream_observation`, `extract_claude_result_billing`, `parent_tool_use_id` filtering; `peak_context_tokens=47,595`, `total_cost_usd=$0.7131`, exact T1/T2 token parity `40,804`/`47,595`) and Windows `MAX_PATH` (`>240`-char) safety. On Windows Claude Desktop, if `claude.exe` is not on `%PATH%`, locate the bundled CLI under `%LOCALAPPDATA%\Claude-Data\...\claude.exe`.
  - **3-part cache & nested usage**: `excluded_from_input` sums `input_tokens + (cached_tokens or 0) + (cache_creation_tokens or 0)` whenever any cache field is present (capturing cache-write-only turns), supporting nested `message.usage` (both `transcript.jsonl` and `stream-json`) and `context_window.current_usage`.
  - **Bounded `transcript_path` tail sampling & subagent filtering**: Reads up to `256 KiB` from the tail of `transcript_path` (`max_points=8`), skipping sidechains/subagents (`isSidechain`, `is_sidechain`, `parent_tool_use_id`, `parentToolUseId`, `parentConversationId`, `nesting_depth >= 1`), deduplicating by `requestId` / `request_id` / `message.id` / `uuid`, and resetting on `compact_boundary`, `isCompactSummary`, or model change so multi-point slope lookahead (e.g., `76K -> 84K`) triggers `soft_warn` (`H = 2.0`).
  - **`PreToolUse` permission neutrality**: Never returns `"permissionDecision": "allow"`; emits only `hookEventName` and optional `additionalContext` (large-read advisories `> 48 KiB` or `> 500` lines plus context warnings) so user permission prompts remain intact.
  - **`Stop` & estimation guardrails**: Checks `stop_hook_active == True` and exits immediately without blocking. Raw `transcript_bytes` / `char_count` is demoted to advisory (`value: null`, `confidence: "unknown"`, `advisory_read_bytes`), exact `usage` is always parsed before `estimated_tokens`, and `confidence == "context_estimated"` is capped at `soft_handoff` (never numeric `hard_stop`).
- **Gemini CLI (`adapters/universal/gemini_settings_snippet.json`, Live-Verified on `0.71.1`, `G1-G4` PASS)**:
  - **`AfterModel`**: Captures request-level `promptTokenCount` (`cache_semantics="included_in_input"`) and persists deduplicated observations under `<state_dir>` for cross-hook gate evaluation (`G2`: `10,605 -> 22,823`, `cached: 0 -> 10,128`, `hook_stderr_error=false`).
  - **`BeforeTool`, `AfterTool`, and `BeforeAgent`**: Inject model-visible `additionalContext` advisories into the active turn (`BeforeTool`/`AfterTool` combine large-read `> 48 KiB` + context-gate advisories; `BeforeAgent` emits context-gate advisories).
  - **`AfterAgent` (diagnostic)**: Retained for post-turn lifecycle recording; explicitly records `lifecycle_boundary: "final_model_response"`, `is_process_exit: false`, `auto_relay_triggered: false`, and **`model_visible_injection: false`** (diagnostic-only, not injected into the model context).

## T2 Headless Loop Runner & Signal Contract

`adapters/universal/t2_loop.py` (paired with `adapters/universal/t2_watchdog.py`) is an explicit outer coordinator (`--allow-headless-exec` required) that uses fixed argument templates (`shell=False`) and injects `BATON_T2_RUN_ID` and `BATON_STATE_DIR` into subprocess environments. In `v0.1.0`, end-to-end live T2 execution is verified for `--runner codex`, `--runner dsh`, `--runner claude` (default template `claude -p --output-format stream-json --verbose` with stdin fallback for multiline/long prompts and `R3` live-verified streaming telemetry/cost), and `--runner gemini` (`0.71.1`, `gemini-3.8-flash`, `G3`/`G4` PASS: 2-hop `terminal_complete` relay `17,001 -> 23,737` peak, `73,132 -> 148,307` billing input, `cache_semantics="included_in_input"`, and `2.69s` `hop_timeout` watchdog kill-tree with `0` lingering processes; excludes the 108-trial CLI benchmark):

```bash
python3 -B adapters/universal/t2_loop.py \
  --worktree . \
  --runner codex \
  --prompt "Complete the refactor and pack a baton snapshot when ready." \
  --allow-headless-exec \
  --max-batons 4 \
  --max-cost-usd 2.00 \
  --cooldown-seconds 5 \
  --gate-profile codex-272k \
  --hop-timeout-seconds 600 \
  --idle-timeout-seconds 120 \
  --watermark-early-stop hard_stop \
  --watermark-grace-seconds 5 \
  --terminate-grace-seconds 1.5
```

Inside a T2-managed run (or when invoked explicitly with `--emit-t2-signal` / `--t2-run-id`, falling back to `BATON_T2_RUN_ID`), `baton pack` atomically writes `<state_dir>/signals/<workspace_key>/.handoff_ready.json` (`schema: "baton-signal/v1"`) and returns `t2_signal_path` and `t2_signal_id`. Any non-zero exit, user cancellation, missing/duplicate signal, budget overrun, baton cap, `auto_relay_allowed == false`, or concurrent `native` driver ownership stops automatic restarts immediately.

### T2 In-Hop Watchdog & Streaming Watermark Early-Stop

`adapters/universal/t2_watchdog.py` runs purely inside the active `t2_loop.py` process (stdlib only, zero resident daemons) and defaults to disabled (`hop_timeout_seconds=None`, `idle_timeout_seconds=None`, `watermark_early_stop="off"`) for full backward compatibility:

- **Wall & idle timeouts**: `--hop-timeout-seconds` caps total per-hop wall time (`stop_reason: "hop_timeout"`). `--idle-timeout-seconds` tracks time since the latest child `stdout`, `stderr`, or usage-telemetry observation (`stop_reason: "idle_timeout"`).
- **Streaming `Q/I/C/M` watermark early-stop**: `_UsageStreamMonitor` resolves thresholds via `resolve_gate_policy` (`--gate-profile`, `--quality-budget`, `--hard-limit`, `--soft-limit`, `--lookahead-start`, `--context-window`, `--output-reserve`, `--compact-limit`, `--headroom`, `--window-mode`, `--compact-disabled`), automatically downscaling tight windows such as `shared-64k` (`21K / 29K / 35K`). With `--watermark-early-stop hard_stop`, crossing `hard_limit` triggers `"watermark_hard_stop"` after `--watermark-grace-seconds`; with `soft_handoff`, crossing `soft_limit` or `hard_limit` triggers `"watermark_soft_handoff"` or `"watermark_hard_stop"` (grace timer resets if telemetry drops below threshold).
- **Cross-platform process-tree cleanup & fail-closed reporting**: Child hops spawn in isolated process groups (`start_new_session=True` on POSIX; `CREATE_NEW_PROCESS_GROUP` on Windows). On any watchdog trip or lease loss, `terminate_process_tree` cleans the child and all grandchildren (`SIGTERM -> SIGKILL` to the process group on POSIX; `taskkill /PID <pid> /T` then `/T /F` on Windows after `--terminate-grace-seconds`), marks pending dispatch intents `failed`, returns `ok: false`, `refused_restart: true`, and attaches structured `watchdog` and `gate_policy` records at both per-hop and top-level JSON output.

## T0 Structural Fallback (Prompt-Only / No-Telemetry Hosts)

When host token telemetry is unavailable (`confidence: "unknown"` or T0-only hosts without verified hooks), store baton plans at `<state_dir>/plans/<workspace_key>.plan.json` and trigger `baton pack` at whichever structural boundary occurs first:

1. The planned baton stage `exit_gate` boundary, **OR**
2. After **`12` top-level tool rounds**, **OR**
3. After **`128 KiB` of delivered tool output**.

## Same-Machine Dual-Install Deduplication

When running multiple coding agents or plugin managers on the same workstation, avoid duplicate skill discovery or conflicting automation drivers:

1. **Skill registration deduplication**:
   - If installed via Claude plugin marketplace (`.claude-plugin/marketplace.json`), do not copy a duplicate `skills/baton-relay` folder into `~/.claude/skills/baton-relay` or `<repo>/.claude/skills/baton-relay`.
   - If installed manually per host, exclude duplicate host directories or disable one skill registration in the host settings so only a single `baton-relay` skill entry is active per host.
2. **Driver exclusivity**:
   - Never run a `native` host auto-relay integration and `t2_loop.py` concurrently against the same Git worktree. `BatonStore` enforces `WORKTREE_DRIVER_MUTEX` (`exit 5`) per canonical worktree path.
3. **Single `SKILL.md` rule**:
   - Keep only `skills/baton-relay/SKILL.md` inside this repository tree; never copy sample `SKILL.md` files into tests or temporary worktrees.
