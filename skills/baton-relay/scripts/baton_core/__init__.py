# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Baton Relay zero-dependency core package."""

from .constants import (
    CANONICAL_SECTIONS,
    MAX_ARTIFACTS,
    MAX_MANIFEST_BYTES,
    MAX_NEXT_ACTION_BYTES,
    MAX_NEXT_ACTIONS,
    MAX_SNAPSHOT_BYTES,
    PLAN_SCHEMA_VERSION,
    SCHEMA_VERSION,
    VERSION,
)

__all__ = [
    "CANONICAL_SECTIONS",
    "MAX_ARTIFACTS",
    "MAX_MANIFEST_BYTES",
    "MAX_NEXT_ACTION_BYTES",
    "MAX_NEXT_ACTIONS",
    "MAX_SNAPSHOT_BYTES",
    "PLAN_SCHEMA_VERSION",
    "SCHEMA_VERSION",
    "VERSION",
]
