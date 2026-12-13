# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Protocol constants, limits, and stable exit codes for Baton Relay."""

VERSION = "0.1.2"
SCHEMA_VERSION = "baton/v1"
MANIFEST_SCHEMA_VERSION = "baton-manifest/v1"
PLAN_SCHEMA_VERSION = "baton-plan/v1"
SIGNAL_SCHEMA_VERSION = "baton-signal/v1"
STATE_DB_SCHEMA_VERSION = 2

# Multi-lane and staleness bounds
DEFAULT_STALE_READY_TTL_SEC = 1800
MAX_LANE_LABEL_LEN = 12

# Hard protocol bounds
MAX_SNAPSHOT_BYTES = 4096
MAX_MANIFEST_BYTES = 16384
MAX_ARTIFACTS = 16
MAX_NEXT_ACTIONS = 4
MAX_NEXT_ACTION_BYTES = 256
MAX_DECISIONS = 12
MAX_OPEN_ISSUES = 12
MAX_FIELD_BYTES = 1024

# Streaming focus bounds
MAX_FOCUS_LINES = 60
MAX_FOCUS_SCAN_BYTES = 2 * 1024 * 1024  # 2 MiB max bytes scanned from start of file
MAX_FOCUS_LINE_BYTES = 4096             # 4 KiB max per single line

# Context gate bounds and default policy budget
MAX_GATE_TAIL_BYTES = 256 * 1024        # 256 KiB bounded tail read
MAX_GATE_LINE_BYTES = 65536             # 64 KiB max single JSONL record
CONTEXT_RESET_DROP_THRESHOLD = 10000    # Drop >= 10,000 tokens triggers window reset
CONTEXT_HORIZON_ALERT_STEPS = 3.0       # Unrounded H <= 3.0 triggers pre-handoff alert
DEFAULT_QUALITY_BUDGET = 120_000
DEFAULT_PACK_HEADROOM = 12_000
DEFAULT_HARD_LIMIT = 120_000
DEFAULT_SOFT_LIMIT = 100_000
DEFAULT_LOOKAHEAD_START = 75_000
WINDOW_MODES = frozenset({"shared", "separate_input"})

# Canonical English six-section snapshot order
CANONICAL_SECTIONS = (
    "Goal and checkpoint",
    "Decisions",
    "Artifacts",
    "Open issues",
    "Next actions",
    "Provenance",
)

# Lifecycle and coordination enums
TERMINAL_BATON_STATES = frozenset({"complete", "awaiting_review", "cancelled", "blocked", "needs_review"})
HANDOFF_STATUSES = frozenset(
    {
        "ready",
        "claimed",
        "in_progress",
        "consumed",
        "done",
        "superseded",
        "revoked",
        "unknown",
        "failed",
        "cancelled",
    }
)
DISPATCH_SEND_STATES = frozenset(
    {"queued", "reserved", "sending", "ack", "failed_before_send", "unknown"}
)
LANE_STATUSES = frozenset({"active", "completed", "archived"})
DRIVER_PRIORITY = ("native", "t1", "t2")
VALID_DRIVERS = frozenset(DRIVER_PRIORITY)

# Untrusted data fence allowed source kinds
FENCE_SOURCES = frozenset(
    {"focus_slice", "git_metadata", "snapshot_text", "workspace_data", "diagnostics"}
)

# Context usage adapter semantics
CACHE_SEMANTICS = frozenset(
    {"included_in_input", "excluded_from_input", "inclusive", "exclusive", "unknown"}
)
USAGE_SCOPES = frozenset({"single_turn", "cumulative", "unknown"})
USAGE_CONFIDENCE = frozenset({"context_exact", "context_estimated", "billing_cumulative", "unknown"})

# Stable CLI exit codes
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_VALIDATION = 2
EXIT_AMBIGUOUS = 3
EXIT_DRIFT = 4
EXIT_LEASE_CONFLICT = 5
EXIT_UNKNOWN_EFFECT = 6
EXIT_ALREADY_CLAIMED = 7
EXIT_SUPERSEDED_REVOKED = 20
EXIT_SUPERSEDE_ALREADY_CLAIMED = 21
