# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Untrusted data fencing with per-render 128-bit random nonces and control scrubbing."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass

from .constants import FENCE_SOURCES
from .errors import ValidationError

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

# ANSI CSI / OSC / single-char escape sequences
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[@-Z\\-_]"
    r")"
)

# Unicode bidirectional control characters that can spoof code or instruction order
_BIDI_CHARS = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


@dataclass(frozen=True)
class FencedPayload:
    """Result of wrapping untrusted passive text in a random nonce fence."""

    rendered: str
    nonce: str
    byte_length: int
    truncated: bool


def sanitize_untrusted_text(text: str, *, single_line: bool = False) -> str:
    """Strip terminal escapes, Unicode bidi overrides, and unsafe control characters."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _ANSI_ESCAPE_RE.sub("", cleaned)

    out: list[str] = []
    for ch in cleaned:
        if ch in _BIDI_CHARS:
            continue
        code = ord(ch)
        if ch == "\n":
            out.append(" " if single_line else "\n")
        elif ch == "\t":
            out.append(" " if single_line else "\t")
        elif code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F):
            # Replace raw control bytes with escaped representation
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    result = "".join(out)
    if single_line:
        result = re.sub(r"\s+", " ", result).strip()
    return result


def escape_inline_value(text: str) -> str:
    """Escape untrusted single-line values for structured metadata lines."""
    cleaned = sanitize_untrusted_text(text, single_line=True)
    return cleaned.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`")


def truncate_utf8_bytes(text: str, max_bytes: int) -> tuple[str, bool]:
    """Truncate text strictly within max_bytes on a valid UTF-8 boundary."""
    if max_bytes <= 0:
        return "", bool(text)
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, False
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8"), True
        except UnicodeDecodeError:
            cut = cut[:-1]
    return "", True


def generate_nonce(avoid_text: str) -> str:
    """Generate a 128-bit unpredictable hex nonce that does not appear in avoid_text."""
    while True:
        nonce = secrets.token_hex(16)
        if nonce not in avoid_text:
            return nonce


def fence_untrusted_data(
    body: str,
    *,
    source: str,
    ref_id: str,
    max_total_bytes: int | None = None,
) -> FencedPayload:
    """Wrap untrusted passive data inside a per-render random nonce fence.

    Attributes are strictly restricted to a fixed source enum and a validated
    identifier. Variable paths and arbitrary metadata must stay inside body.
    Closing delimiter bytes are always reserved when max_total_bytes is set.
    """
    if source not in FENCE_SOURCES:
        raise ValidationError(
            "INVALID_FENCE_SOURCE",
            f"Unsupported fence source: {source!r}",
            {"allowed": sorted(FENCE_SOURCES)},
        )
    if not _SAFE_ID_RE.match(ref_id):
        raise ValidationError(
            "INVALID_FENCE_ID",
            f"Fence ref_id contains disallowed characters: {ref_id!r}",
        )

    sanitized = sanitize_untrusted_text(body, single_line=False)
    nonce = generate_nonce(sanitized)
    open_tag = f'<<<BATON_UNTRUSTED_DATA:{nonce} source="{source}" id="{ref_id}">>>\n'
    close_tag = f"\n<<<END_BATON_UNTRUSTED_DATA:{nonce}>>>"
    suffix = "\n...[truncated]"

    truncated = False
    payload_body = sanitized

    if max_total_bytes is not None:
        overhead = len(open_tag.encode("utf-8")) + len(close_tag.encode("utf-8"))
        if max_total_bytes < overhead:
            raise ValidationError(
                "FENCE_BUDGET_TOO_SMALL",
                f"max_total_bytes ({max_total_bytes}) cannot fit fence overhead ({overhead})",
            )
        body_budget = max_total_bytes - overhead
        if len(payload_body.encode("utf-8")) > body_budget:
            suffix_bytes = len(suffix.encode("utf-8"))
            if body_budget > suffix_bytes:
                trimmed, _ = truncate_utf8_bytes(payload_body, body_budget - suffix_bytes)
                payload_body = trimmed + suffix
            else:
                payload_body, _ = truncate_utf8_bytes(payload_body, body_budget)
            truncated = True
            # Re-check nonce collision after truncation just in case
            if nonce in payload_body:
                nonce = generate_nonce(payload_body)
                open_tag = f'<<<BATON_UNTRUSTED_DATA:{nonce} source="{source}" id="{ref_id}">>>\n'
                close_tag = f"\n<<<END_BATON_UNTRUSTED_DATA:{nonce}>>>"

    rendered = f"{open_tag}{payload_body}{close_tag}"
    return FencedPayload(
        rendered=rendered,
        nonce=nonce,
        byte_length=len(rendered.encode("utf-8")),
        truncated=truncated,
    )
