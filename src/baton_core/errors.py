# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Structured exception hierarchy with stable machine-readable error codes."""

from __future__ import annotations

from typing import Any

from .constants import (
    EXIT_ALREADY_CLAIMED,
    EXIT_AMBIGUOUS,
    EXIT_DRIFT,
    EXIT_ERROR,
    EXIT_LEASE_CONFLICT,
    EXIT_UNKNOWN_EFFECT,
    EXIT_VALIDATION,
)

# Stable machine-readable error code constants
LEASE_LOST = "LEASE_LOST"
STATE_DIR_INSIDE_WORKTREE = "STATE_DIR_INSIDE_WORKTREE"


class BatonError(Exception):
    """Base structured error carrying a stable code and exit status."""

    def __init__(
        self,
        code: str,
        message: str,
        exit_code: int = EXIT_ERROR,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "exit_code": self.exit_code,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class ValidationError(BatonError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, EXIT_VALIDATION, details)


class DriftError(BatonError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, EXIT_DRIFT, details)


class AmbiguousHandoffError(BatonError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("AMBIGUOUS_HANDOFF", message, EXIT_AMBIGUOUS, details)


class LeaseConflictError(BatonError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, EXIT_LEASE_CONFLICT, details)


class UnknownEffectError(BatonError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("UNKNOWN_EFFECT", message, EXIT_UNKNOWN_EFFECT, details)


class AlreadyClaimedError(BatonError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("ALREADY_CLAIMED", message, EXIT_ALREADY_CLAIMED, details)
