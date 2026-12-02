# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Universal T1 lifecycle hook and T2 headless loop adapters."""

from __future__ import annotations

import sys
from pathlib import Path


def ensure_baton_core_importable() -> None:
    """Ensure baton_core is importable from src/, dist/baton.pyz, or skill scripts."""
    try:
        import baton_core  # noqa: F401
        return
    except ImportError:
        pass
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        repo_root / "src",
        repo_root / "scripts" / "baton.pyz",
        repo_root / "scripts",
        repo_root / "dist" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts",
    ]
    for cand in candidates:
        if cand.is_dir() and (cand / "baton_core").is_dir():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return
        if cand.is_file() and cand.suffix == ".pyz":
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return
