#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Standalone skill entrypoint supporting both Git plaintext tree and Release baton.pyz."""

from __future__ import annotations

import sys
from pathlib import Path


def _bootstrap_import_path() -> None:
    here = Path(__file__).resolve().parent
    pyz_path = here / "baton.pyz"
    core_dir = here / "baton_core"
    if pyz_path.is_file():
        entry = str(pyz_path)
    elif core_dir.is_dir():
        entry = str(here)
    else:
        raise RuntimeError(
            f"Neither {pyz_path.name} nor {core_dir.name}/ found alongside {Path(__file__).name}."
        )
    if entry not in sys.path:
        sys.path.insert(0, entry)


def main() -> int:
    _bootstrap_import_path()
    from baton_core.cli import main as core_main

    return core_main()


if __name__ == "__main__":
    raise SystemExit(main())
