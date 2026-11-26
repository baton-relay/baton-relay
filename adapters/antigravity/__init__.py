# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Antigravity plugin adapter for Baton Relay."""

from __future__ import annotations

from .hooks import (
    handle_hook_event,
    handle_post_invocation,
    handle_pre_invocation,
    handle_pre_tool_use,
    handle_session_start,
    handle_stop,
)
from .rpc_client import (
    AntigravityDispatchError,
    AntigravityDispatcher,
    AntigravityRPCClient,
    AntigravityRPCError,
    resolve_model_id,
    validate_loopback_address,
)

__all__ = [
    "AntigravityDispatchError",
    "AntigravityDispatcher",
    "AntigravityRPCClient",
    "AntigravityRPCError",
    "handle_hook_event",
    "handle_post_invocation",
    "handle_pre_invocation",
    "handle_pre_tool_use",
    "handle_session_start",
    "handle_stop",
    "resolve_model_id",
    "validate_loopback_address",
]
