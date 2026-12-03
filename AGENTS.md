# Contributor Guide for Coding & Audit Agents

This file guides contributors and automated agents working inside the Baton Relay repository. End-user runtime rules live in `rules/AGENTS.md` (Antigravity plugin) and `skills/baton-relay/AGENTS.md` (portable skill).

## Source of Truth & Skill Mirror

- `src/baton_core/` is the single source of truth for the Baton Relay core runtime.
- `skills/baton-relay/scripts/baton_core/` is a deterministic plaintext mirror used by standalone skill installs. Never edit files under `skills/baton-relay/scripts/baton_core/` directly.
- After modifying `src/baton_core/`, `LICENSE`, or `NOTICE`, synchronize and verify parity:
  ```bash
  python3 -B scripts/sync_skill_tree.py --sync
  python3 -B scripts/sync_skill_tree.py --check
  ```
- Never commit `.pyz` archives or `__pycache__` bytecode directories to Git. Always invoke Python with `-B`.

## Verification & Release Checks

- Run the full contract test suite:
  ```bash
  python3 -B -m unittest discover -s tests/contract -v
  ```
- Verify deterministic documentation figures and offline benchmark replay:
  ```bash
  python3 -B scripts/render_figures.py --check
  python3 -B bench/harness.py --mode replay
  ```
- Build deterministic distribution bundles and verify exact contents, permissions, and checksums:
  ```bash
  python3 -B scripts/build_dist.py
  python3 -B scripts/build_dist.py --verify
  python3 -B scripts/build_pyz.py --verify dist/baton.pyz
  ```
- Validate the Antigravity plugin layout:
  - Source repository root (exempts only the root `AGENTS.md` warning):
    `python3 -B scripts/validate_plugin.py --mode source .`
  - Unpacked distribution bundle (strict mode, zero exemptions):
    `python3 -B scripts/validate_plugin.py --mode dist dist/antigravity-plugin`
- Run the release hygiene and leak sentinel before publishing:
  ```bash
  python3 -B scripts/leak_sentinel.py --repo . --pyz dist/baton.pyz --dist-dir dist
  ```

## State Directory & Worktree Discipline

- Keep all runtime state (`BATON_STATE_DIR` / `PLUGIN_DATA`), handoff snapshots, baton plans, SQLite leases, and T2 readiness signals strictly outside the target repository.
- Never write `.baton/`, `.handoff/`, or scratch artifacts into the repository worktree during tests or demos.
