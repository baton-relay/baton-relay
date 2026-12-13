# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Lane numbering, label extraction, short reference formatting, and token helpers."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from .constants import MAX_LANE_LABEL_LEN

_LANE_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "all",
        "add",
        "baton",
        "by",
        "check",
        "continue",
        "current",
        "do",
        "fix",
        "for",
        "from",
        "goal",
        "handoff",
        "implement",
        "in",
        "into",
        "is",
        "it",
        "next",
        "of",
        "on",
        "or",
        "pack",
        "phase",
        "plan",
        "project",
        "refactor",
        "relay",
        "resume",
        "run",
        "stage",
        "step",
        "task",
        "test",
        "tests",
        "that",
        "the",
        "this",
        "to",
        "update",
        "verify",
        "with",
        "work",
        "worktree",
    }
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_REF_SEQ_RE = re.compile(r"^[Ll](\d+)#(\d+)(?:\([Gg](\d+)\))?$")
_REF_LANE_RE = re.compile(r"^[Ll](\d+)$")


def normalize_lane_label(label: str | None, max_len: int = MAX_LANE_LABEL_LEN) -> str:
    """Normalize and truncate an explicit lane label to at most max_len characters."""
    if not label:
        return ""
    limit = max(1, int(max_len))
    cleaned = " ".join(str(label).strip().split())
    if not cleaned:
        return ""
    return cleaned[:limit].strip()


def _token_priority(token: str) -> tuple[int, int]:
    """Score tokens so module identifiers, acronyms, and CamelCase names rank first."""
    has_upper = any(ch.isupper() for ch in token)
    has_lower = any(ch.islower() for ch in token)
    has_digit = any(ch.isdigit() for ch in token)
    if has_upper and has_lower:
        return (0, -len(token))
    if has_upper and not has_lower and len(token) >= 2:
        return (1, -len(token))
    if ("_" in token or "-" in token or "." in token) and len(token) >= 3:
        return (2, -len(token))
    if has_digit and len(token) >= 2:
        return (3, -len(token))
    return (4, -len(token))


def extract_lane_label(
    task: str = "",
    goal: str = "",
    stage: str = "",
    max_len: int = MAX_LANE_LABEL_LEN,
) -> str:
    """Extract a compact <=max_len lane label from task, goal, or stage text."""
    limit = max(1, int(max_len))
    candidates: list[str] = []
    fallback_tokens: list[str] = []
    for raw in (task, goal, stage):
        if not raw:
            continue
        for match in _TOKEN_RE.finditer(str(raw)):
            tok = match.group(0).strip("._-")
            if not tok or len(tok) < 2:
                continue
            fallback_tokens.append(tok)
            if tok.lower() in _LANE_STOPWORDS:
                continue
            if tok not in candidates:
                candidates.append(tok)

    if candidates:
        ranked = sorted(enumerate(candidates), key=lambda item: (_token_priority(item[1])[0], item[0]))
        primary = ranked[0][1]
        if len(primary) <= limit:
            return primary
        return primary[:limit]

    if fallback_tokens:
        return fallback_tokens[0][:limit]
    return ""


def format_short_ref(
    lane_no: int,
    seq: int,
    generation: int = 1,
    include_gen: bool = False,
) -> str:
    """Format canonical short relay reference such as L2#3 or L2#3(g2)."""
    lane = max(0, int(lane_no))
    step = max(0, int(seq))
    gen = max(1, int(generation))
    base = f"L{lane}#{step}"
    if include_gen and gen > 1:
        return f"{base}(g{gen})"
    return base


def parse_short_ref(ref: str) -> dict[str, Any] | None:
    """Parse L<n>#<s>[(g<k>)] or L<n> reference strings."""
    cleaned = str(ref or "").strip()
    if not cleaned:
        return None
    m_seq = _REF_SEQ_RE.match(cleaned)
    if m_seq:
        return {
            "kind": "lane_seq",
            "lane_no": int(m_seq.group(1)),
            "seq": int(m_seq.group(2)),
            "generation": int(m_seq.group(3)) if m_seq.group(3) else None,
        }
    m_lane = _REF_LANE_RE.match(cleaned)
    if m_lane:
        return {
            "kind": "lane",
            "lane_no": int(m_lane.group(1)),
        }
    return None


def build_ordered_snapshot_name(lane_no: int, seq: int, handoff_id: str) -> str:
    """Return lexicographically ordered immutable snapshot filename."""
    suffix = str(handoff_id)[-8:]
    return f"handoff_L{int(lane_no):02d}_s{int(seq):02d}_{suffix}.md"


def hash_claim_token(token: str) -> str:
    """Return full SHA-256 hex digest of a one-time claim token."""
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def parse_iso_to_epoch(iso_str: str | None) -> float | None:
    """Parse an ISO-8601 timestamp string into POSIX epoch seconds."""
    if not iso_str:
        return None
    raw = str(iso_str).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def format_age_short(age_sec: float) -> str:
    """Format a non-negative duration in seconds as a compact human token."""
    secs = max(0, int(age_sec))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"
