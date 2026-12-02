#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Three Core Pillars hero card strip SVG renderer (EN + ZH, light + dark)."""

from __future__ import annotations

from _fig_i18n_zh import THREE_PILLARS_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_EN = {
    "aria": "Three Core Pillars of Baton Relay",
    "eyebrow": "THREE CORE PILLARS",
    "cards": [
        {
            "num": "01",
            "accent": "sky",
            "stat": "0 Compactions",
            "title": "Proactive Clean Windows",
            "line1": "Hands off into a fresh window before decay",
            "line2": "52.6%-75.6% lower peak context in live runs",
        },
        {
            "num": "02",
            "accent": "emerald",
            "stat": "<= 4 KB",
            "title": "Drift-Proof Determinism",
            "line1": "Immutable checkpoint + full SHA-256 checks",
            "line2": "Blocks silent drift; 128-bit fence stops injection",
        },
        {
            "num": "03",
            "accent": "amber",
            "stat": "5 AI Clients",
            "title": "Zero Deps, Zero Repo Noise",
            "line1": "Pure Python stdlib core across 4 AI families",
            "line2": "Zero repo writes; 30.9%-65.1% less billed",
        },
    ],
}


def _top_band_path(cx: float, cy: float, cw: float, r: float = 12.0, band_h: float = 6.0) -> str:
    """Return an exact top-rounded-cap SVG path matching rx=12 without clipPath rects."""
    dx = (r * r - (r - band_h) ** 2) ** 0.5
    x_left = cx + r - dx
    x_right = cx + cw - r + dx
    y_bot = cy + band_h
    return (
        f"M {x_left:.2f} {y_bot:g} "
        f"A {r:g} {r:g} 0 0 1 {cx + r:g} {cy:g} "
        f"H {cx + cw - r:g} "
        f"A {r:g} {r:g} 0 0 1 {x_right:.2f} {y_bot:g} Z"
    )


def render_three_pillars(theme_name: str, lang: str = "en") -> str:
    """Render the 3-card hero feature strip deterministically."""
    is_zh = lang == "zh"
    t = THEMES[theme_name]
    copy = THREE_PILLARS_ZH if is_zh else _EN
    w, h = 920, 222

    lines: list[str] = [
        svg_open(w, h, copy["aria"]),
        f'  <rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="{t["canvas"]}"/>',
    ]

    # Minimal section eyebrow with flanking hairlines
    line_gap_l = 394 if is_zh else 362
    line_gap_r = 526 if is_zh else 558
    lines.append(
        f'  <line x1="2" y1="18" x2="{line_gap_l}" y2="18" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            22,
            copy["eyebrow"],
            fill=t["text_muted"],
            size=12.0 if is_zh else 11.0,
            weight=700,
            anchor="middle",
            zh=is_zh,
            extra='letter-spacing="1.2"',
        )
    )
    lines.append(
        f'  <line x1="{line_gap_r}" y1="18" x2="{w - 2}" y2="18" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )

    xs = (2, 312, 622)
    cy, cw, ch = 36, 296, 182
    pad = 16
    for idx, card in enumerate(copy["cards"]):
        cx = xs[idx]
        acc = card["accent"]
        band_fill = t[f"{acc}_fill"]
        soft = t[f"{acc}_soft"]
        bdr = t[f"{acc}_border"]
        text_col = "#B45309" if (acc == "amber" and theme_name == "light") else t[acc]

        lines.append(
            f'  <rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="12" fill="{t["card"]}"/>'
        )
        lines.append(
            f'  <path d="{_top_band_path(cx, cy, cw, r=12.0, band_h=6.0)}" fill="{band_fill}"/>'
        )
        lines.append(
            f'  <rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="12" '
            f'fill="none" stroke="{bdr}" stroke-width="1.3"/>'
        )
        lines.extend(
            "  " + el
            for el in pill(
                cx + pad,
                cy + 16,
                36,
                22,
                card["num"],
                fill=soft,
                stroke=bdr,
                text_fill=text_col,
                size=11.0,
                weight=700,
                mono=True,
                rx=11,
            )
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 81,
                card["stat"],
                fill=text_col,
                size=30.5,
                weight=800,
                zh=is_zh,
                extra='letter-spacing="-0.4"',
            )
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 112,
                card["title"],
                fill=t["text"],
                size=17.0,
                weight=700,
                zh=is_zh,
            )
        )
        lines.append(
            f'  <line x1="{cx + pad}" y1="{cy + 125}" x2="{cx + cw - pad}" y2="{cy + 125}" '
            f'stroke="{t["border_subtle"]}" stroke-width="1"/>'
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 145,
                card["line1"],
                fill=t["text_sec"],
                size=11.6 if is_zh else 11.7,
                weight=500,
                zh=is_zh,
            )
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 165,
                card["line2"],
                fill=t["text_sec"],
                size=11.6 if is_zh else 11.4,
                weight=500,
                zh=is_zh,
            )
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
