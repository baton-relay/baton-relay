# Changelog

All notable changes to Baton Relay are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.2] - 2026-12-13

### Added
- **Multi-lane relay numbering (`L<lane>#<seq>`)**: Atomic per-worktree monotonic lane allocation (`L1`, `L2`, ...) in SQLite `lanes`, compact `<= 12`-character lane labels (`--lane-label` with automatic identifier extraction and same-chain inheritance), generation-aware short references (`L2#3`, `L2#3(g2)`), and lexicographically ordered immutable snapshot filenames (`handoff_L<lane:02d>_s<seq:02d>_<hid8>.md`).
- **Short-reference addressing and lane views**: `baton resume --ref <L<n>#<s>|L<n>|lane_label>` plus `baton status` and `baton list` subcommands that group active and historical handoffs by lane with mode, status, and relative age.
- **Orthogonal SQLite WAL schema `v2` (`STATE_DB_SCHEMA_VERSION = 2`)**: Lossless automatic migration from schema `v1` introducing orthogonal `lanes`, `handoffs` (with `(workspace_key, chain_id, relay_seq, generation)` and `(workspace_key, source_conv_id, source_slot)` tracking), `dispatch_attempts`, and composite `(workspace_key, chain_id)` `baton_plans`.
- **One-time claim token verification**: Optional `--claim-token-hash` at `pack` time and `--claim-token` secret verification at `resume` time (`hash_claim_token` full SHA-256) to prevent cross-lane baton hijacking, with explicit `--allow-manual-override` support.
- **Stale-ready folding with `--held` exemption**: Bare `resume` folds unclaimed `ready` handoffs older than `DEFAULT_STALE_READY_TTL_SEC = 1800` (`30` minutes, configurable via `--stale-ttl-sec`), while `pack --held` preserves intentional cross-shift handoffs and multiple active lanes return `EXIT_AMBIGUOUS` (`exit 3`) with grouped lane candidates.
- **In-place slot replacement (`--supersede-prev`)**: Replaces an unclaimed handoff in the same `(source_conv_id, source_slot)` by incrementing `generation`, introducing stable exit codes `EXIT_SUPERSEDED_REVOKED = 20` (`SupersededRevokedError` when attempting to claim a superseded or revoked baton) and `EXIT_SUPERSEDE_ALREADY_CLAIMED = 21` (`SupersedeAlreadyClaimedError` when the target baton was already claimed).
- **Concurrency and migration contract suite**: Added `tests/contract/test_v012_concurrency_and_lanes.py` covering lossless `v1 -> v2` SQLite migration, multi-lane allocation, `--ref` resolution, stale folding, `--held` preservation, `--supersede-prev` exit codes `20`/`21`, claim tokens, and multi-worker atomic claim contention (`101` contract tests + `24` subtests total).

### Changed
- Default chain continuation without an explicit `--chain-id` now matches strictly by `source_conv_id` rather than implicitly chaining onto unrelated concurrent sessions in the same worktree.
- Same-owner `resume` calls are idempotent across repeated invocations while preserving strict `ALREADY_CLAIMED` (`exit 7`) rejection for competing sessions.
- Bumped package, Antigravity `plugin.json`, and `.claude-plugin` manifest versions to `0.1.2`.

## [0.1.1] - 2026-12-04

### Added
- Cross-platform `adapters/antigravity/launch_hook.cmd` polyglot bootstrapper invoked via OS shell to eliminate Windows `CreateProcess` / `list2cmdline` quote-escaping and `exit 9009` failures.
- Ambiguous RPC recovery CLI (`adapters/antigravity/run_hook.py --reconcile <handoff_id>`) and persistent SQLite WAL `dispatch_intents` tracking for `commit_then_drop` fault tolerance.
- Dual-mode plugin validator (`scripts/validate_plugin.py --mode source|dist`) enforcing bare `agy plugin validate --strict --json` (`0` errors, `0` warnings) on packaged `dist/antigravity-plugin`, alongside `adapters/antigravity/PLUGIN_README.md` and root `AGENTS.md`.

### Changed
- Aligned Antigravity hook handlers with live `agy 1.5.21` strict `protojson` contracts (`toolCall.args.Path` large-read advisory, `PreInvocation` `injectSteps[].systemMessage`, faithful `PostInvocation` step counters with T0 fallback, and conservative opt-in `Stop` allowlist).
- Updated `RFC.md` with `agy 1.5.21` live micro-experiment results (`17/17` hook round-trips) and host conformance checks.

## [0.1.0] - 2026-12-02

### Added
- Initial Apache-2.0 public release of Baton Relay single-core dual-distribution suites (`dist/baton.pyz`, `dist/antigravity-plugin.zip`, `dist/universal-skill/baton-relay.zip`, and deterministic `SHA256SUMS` with GitHub Build Provenance attestations).
- Zero-dependency `baton_core` engine: `<= 4096 B` six-section Markdown snapshots, `<= 16 KiB` JSON manifests, full SHA-256 artifact and dirty-worktree drift verification, streaming `--focus` slices, 128-bit random untrusted-data fencing, and adaptive `Q / I / C / M` context horizon gate (`11` named profiles).
- Native Antigravity plugin (`5` lifecycle hooks + loopback Connect RPC) and Universal Skill adapters (`T0` CLI, `T1` lifecycle hooks, `T2` headless loop runner with process-tree watchdog) verified across Antigravity, Codex, DeepSeek (`dsh`), Claude Code, and Gemini CLI, plus zero-dependency AI-assisted installer (`scripts/install.py`) and public hygiene sentinel (`scripts/leak_sentinel.py`).
