#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared theme tokens, XML helpers, and benchmark loader for figure rendering."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

FONT_SANS = "ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
FONT_SANS_ZH = "'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
FONT_MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "canvas": "#FFFFFF",
        "card": "#F6F8FA",
        "card_alt": "#F1F5F9",
        "border": "#D0D7DE",
        "border_subtle": "#E2E8F0",
        "grid": "#E2E8F0",
        "text": "#1F2328",
        "text_sec": "#475569",
        "text_muted": "#64748B",
        "sky": "#0284C7",
        "sky_fill": "#0EA5E9",
        "sky_soft": "#E0F2FE",
        "sky_border": "#7DD3FC",
        "emerald": "#059669",
        "emerald_fill": "#10B981",
        "emerald_soft": "#DCFCE7",
        "emerald_border": "#6EE7B7",
        "rose": "#E11D48",
        "rose_fill": "#F43F5E",
        "rose_soft": "#FFE4E6",
        "rose_border": "#FDA4AF",
        "amber": "#D97706",
        "amber_fill": "#F59E0B",
        "amber_soft": "#FEF3C7",
        "amber_border": "#FCD34D",
        "orange": "#EA580C",
        "slate": "#64748B",
        "track": "#E2E8F0",
        "logo_border": "#334155",
    },
    "dark": {
        "canvas": "#0D1117",
        "card": "#161B22",
        "card_alt": "#1C2128",
        "border": "#30363D",
        "border_subtle": "#262C36",
        "grid": "#262C36",
        "text": "#E6EDF3",
        "text_sec": "#A5B4C6",
        "text_muted": "#8B949E",
        "sky": "#38BDF8",
        "sky_fill": "#0EA5E9",
        "sky_soft": "#0C2D48",
        "sky_border": "#0284C7",
        "emerald": "#34D399",
        "emerald_fill": "#10B981",
        "emerald_soft": "#0A2E25",
        "emerald_border": "#059669",
        "rose": "#FB7185",
        "rose_fill": "#F43F5E",
        "rose_soft": "#3B1219",
        "rose_border": "#BE123C",
        "amber": "#FBBF24",
        "amber_fill": "#F59E0B",
        "amber_soft": "#332108",
        "amber_border": "#B45309",
        "orange": "#FB923C",
        "slate": "#94A3B8",
        "track": "#21262D",
        "logo_border": "#475569",
    },
}


def esc(text: str) -> str:
    """Escape text cleanly for SVG XML attributes and element bodies."""
    return html.escape(text, quote=True)


def load_summary(summary_path: Path) -> dict[str, Any]:
    """Load summary_v1.json deterministically."""
    return json.loads(summary_path.read_text(encoding="utf-8"))


def svg_open(width: int, height: int, aria_label: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{esc(aria_label)}">'
    )


def text_el(
    x: float,
    y: float,
    content: str,
    *,
    fill: str,
    size: float = 12,
    weight: int | str = 400,
    anchor: str = "start",
    mono: bool = False,
    zh: bool = False,
    extra: str = "",
) -> str:
    font = FONT_MONO if mono else (FONT_SANS_ZH if zh else FONT_SANS)
    attrs = f' {extra}' if extra else ""
    return (
        f'<text x="{x:g}" y="{y:g}" fill="{fill}" font-family="{font}" '
        f'font-size="{size:g}" font-weight="{weight}" text-anchor="{anchor}"{attrs}>'
        f"{esc(content)}</text>"
    )


def pill(
    x: float,
    y: float,
    w: float,
    h: float,
    label: str,
    *,
    fill: str,
    stroke: str,
    text_fill: str,
    size: float = 10.5,
    weight: int = 600,
    mono: bool = False,
    zh: bool = False,
    rx: float = 6,
) -> list[str]:
    ty = y + h / 2.0 + size * 0.35
    return [
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" fill="{fill}" stroke="{stroke}" stroke-width="1"/>',
        text_el(x + w / 2.0, ty, label, fill=text_fill, size=size, weight=weight, anchor="middle", mono=mono, zh=zh),
    ]


def logo_mark(tx: float, ty: float, scale: float, logo_border: str) -> list[str]:
    """Render the Baton Relay dual-circle + passing baton emblem from assets/logo.svg."""
    return [
        f'<g transform="translate({tx:g}, {ty:g}) scale({scale:g})">',
        '  <rect x="13" y="13" width="102" height="102" rx="22" fill="#0F172A"/>',
        f'  <rect x="15" y="15" width="98" height="98" rx="20" fill="none" stroke="{logo_border}" stroke-width="2"/>',
        '  <circle cx="40" cy="86" r="13" fill="#38BDF8"/>',
        '  <circle cx="88" cy="42" r="13" fill="#22C55E"/>',
        '  <path d="M40 86 L88 42" stroke="#F8FAFC" stroke-width="11" stroke-linecap="round"/>',
        '  <path d="M51 76 L77 52" stroke="#0F172A" stroke-width="4" stroke-linecap="round"/>',
        '  <path d="M71 36 L88 42 L82 59" fill="none" stroke="#F8FAFC" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
        '  <circle cx="40" cy="86" r="5" fill="#0F172A"/>',
        '  <circle cx="88" cy="42" r="5" fill="#0F172A"/>',
        "</g>",
    ]
