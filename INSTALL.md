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

### Claude Code Marketplace Template (Experimental / Not Live-Tested — Use with Caution)

> [!WARNING]
> **Experimental / Not Live-Tested — Use with Caution:** `.claude-plugin/marketplace.json`, `.claude-plugin/plugin.json`, T1 hooks (`PreToolUse`, `Stop`), and the T2 `--runner claude` adapter pass **offline contract tests only** and have **not** been end-to-end live-tested on a real Claude Code host. Uncovered differences in real host hook payloads, `transcript_path` tail formats, or permission interactions may exist; use with caution in production environments. In `v0.1.0`, end-to-end live-host verification covers only **Antigravity**, **Codex CLI**, and **DeepSeek CLI (`dsh`)**.

```bash
claude plugin marketplace add "baton-relay/baton-relay#v0.1.0"
claude plugin install baton-relay@baton-relay-tools
```

### Optional T1 Lifecycle Hooks & T2 Headless Loop

- **T1 (Claude Code [Experimental / Not Live-Tested] / Gemini CLI)**: Merge the non-blocking hook definitions from `adapters/universal/claude_settings_snippet.json` or `adapters/universal/gemini_settings_snippet.json` into your host's user settings file. Hooks emit only advisory JSON on stdout and never block or mutate repositories. Note that the Claude Code hook definitions have not been live-tested end-to-end on a real Claude Code host (offline contract tests only).
- **T2 (Explicit Outer Headless Loop)**: Invoke `adapters/universal/t2_loop.py` with `--allow-headless-exec`, explicit `--runner` (`codex` or `dsh` are live-verified in `v0.1.0`; `claude` and `gemini` are experimental / offline contract-tested only), `--max-batons`, `--max-cost-usd`, and `--cooldown-seconds`. Signals are written solely under `$BATON_STATE_DIR/signals/<workspace_key>/.handoff_ready.json`.

## 4. Same-Machine Dual-Install Deduplication

Running multiple coding agents or plugin managers on the same workstation can register `baton-relay` twice or launch conflicting automation drivers:

1. **Prevent duplicate skill entries**: If you install via a plugin manager (`agy plugin install` or `claude plugin install`), remove any manual standalone copy of `baton-relay/` from that same host's local skills directory (or disable the duplicate registration in host settings).
2. **Prevent concurrent automation drivers**: Never enable the Antigravity native auto-dispatch hooks and the T2 `t2_loop.py` outer runner simultaneously on the same Git worktree. `BatonStore` enforces `WORKTREE_DRIVER_MUTEX` (`exit 5`) per canonical worktree path and refuses concurrent ownership.
3. **Cross-host state sharing**: Different T0 hosts on the same machine can explicitly share `BATON_STATE_DIR` (bound by canonical worktree root and `workspace_key`). Across different filesystems, transfer the immutable snapshot and manifest and verify full SHA-256 digests locally.

## 5. Host Verification & GitHub Topics Policy

> [!WARNING]
> **v0.1.0 Live-Test Coverage:** Only **Antigravity**, **Codex CLI**, and **DeepSeek CLI (`dsh`)** have completed end-to-end live-host verification in `v0.1.0`. **Claude Code** plugin templates, T1 hooks, and T2 adapters are **Experimental / Not Live-Tested — Use with Caution** (offline contract tests only; production use is at user risk).

| Host | Live Install Status | Direct Install Listed? | GitHub Topic Policy |
| --- | --- | --- | --- |
| **Antigravity (`agy 1.5.15`)** | Isolated install + strict validate passed (live-verified) | Yes | Add `antigravity`, `antigravity-skills` |
| **Codex CLI** | Live end-to-end T0/T2 benchmark verified; T1 hooks version-dependent | Offline zip + T0/T2 | Add `codex` where T0/T2 workflow applies |
| **DeepSeek CLI (`dsh`)** | Live end-to-end T0/T2 benchmark verified; T1/T2 contracts green | Offline zip + T0/T2 | Add `deepseek` where T0/T2 workflow applies |
| **Claude Code** | **Experimental / Not Live-Tested — Use with Caution** (offline manifest & T0/T1/T2 contract tests only; never live-tested on real Claude Code host) | Template marked experimental / caution | Withhold `claude-code` topic until live host verification passes |
| **Gemini CLI** | Offline snippets & T0/T1/T2 contracts green; live host pending | Template marked pending | Withhold `gemini-cli` topic until live install passes |
| **Cursor / OpenCode / Cline** | T0 CLI only; T1/T2 unverified | Offline zip T0 only | Withhold `cursor` topic until live install passes |

Baseline repository topics always applied: `agent-skills`, `context-engineering`, `session-handoff`.
