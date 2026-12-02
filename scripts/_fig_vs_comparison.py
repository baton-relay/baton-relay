#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Head-to-head visual comparison card SVG renderer (EN + ZH, light + dark)."""

from __future__ import annotations

from _fig_i18n_zh import VS_COMPARISON_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_EN = {
    "aria": "Why Baton Relay: Head-to-Head Comparison vs /clear and /compact",
    "eyebrow": "WHY BATON RELAY · HEAD-TO-HEAD VS /clear & /compact",
    "dim_header": "CAPABILITY",
    "clear_badge": "WIPES STATE",
    "clear_sub": "Manual Reset",
    "compact_badge": "LOSSY DECAY",
    "compact_sub": "In-Thread Summary",
    "baton_badge": "RECOMMENDED",
    "baton_sub": "plan + pack + resume",
    "rows": [
        {
            "dim": "Window Freshness",
            "clear": ("warn", "Fresh, but blank slate"),
            "compact": ("fail", "Bloating thread, lossy drift"),
            "baton": ("win", "Fresh top-level window (<= 4 KB)"),
        },
        {
            "dim": "Constraint Lock",
            "clear": ("fail", "Manual re-prompting only"),
            "compact": ("warn", "Early rules silently decay"),
            "baton": ("win", "Locked Decisions + single-claim"),
        },
        {
            "dim": "Silent Drift Guard",
            "clear": ("fail", "None (blind to edits)"),
            "compact": ("fail", "None (stale summary risk)"),
            "baton": ("win", "Auto-blocks SHA-256 / HEAD drift"),
        },
        {
            "dim": "Bounded Re-Read",
            "clear": ("fail", "Full-file re-read on reset"),
            "compact": ("warn", "Re-reads lost line details"),
            "baton": ("win", "Verified --focus slice (<= 60 lines)"),
        },
        {
            "dim": "Repo Hygiene",
            "clear": ("ok_muted", "Clean working tree"),
            "compact": ("ok_muted", "Clean working tree"),
            "baton": ("win", "Zero repo writes (all out-of-tree)"),
        },
    ],
}


def _top_band_path(cx: float, cy: float, cw: float, r: float = 11.0, band_h: float = 5.0) -> str:
    """Return an exact top-rounded-cap SVG path matching rx without clipPath."""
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


def _status_icon(kind: str, cx: float, cy: float, t: dict[str, str], is_dark: bool) -> list[str]:
    """Render crisp vector status icons (fail cross, warn bang, muted ok, win solid check)."""
    if kind == "fail":
        return [
            f'  <circle cx="{cx:g}" cy="{cy:g}" r="7.5" fill="{t["rose_soft"]}" stroke="{t["rose_border"]}" stroke-width="1"/>',
            f'  <path d="M {cx - 2.8:.1f} {cy - 2.8:.1f} L {cx + 2.8:.1f} {cy + 2.8:.1f} '
            f'M {cx + 2.8:.1f} {cy - 2.8:.1f} L {cx - 2.8:.1f} {cy + 2.8:.1f}" '
            f'stroke="{t["rose"]}" stroke-width="1.8" stroke-linecap="round"/>',
        ]
    if kind == "warn":
        icon_col = t["amber"] if is_dark else "#B45309"
        return [
            f'  <circle cx="{cx:g}" cy="{cy:g}" r="7.5" fill="{t["amber_soft"]}" stroke="{t["amber_border"]}" stroke-width="1"/>',
            f'  <path d="M {cx:g} {cy - 3.6:.1f} L {cx:g} {cy + 0.9:.1f}" '
            f'stroke="{icon_col}" stroke-width="1.9" stroke-linecap="round"/>',
            f'  <circle cx="{cx:g}" cy="{cy + 3.4:.1f}" r="1.15" fill="{icon_col}"/>',
        ]
    if kind == "ok_muted":
        bg = "#1F2937" if is_dark else "#E2E8F0"
        bdr = "#475569" if is_dark else "#CBD5E1"
        chk = "#94A3B8" if is_dark else "#475569"
        return [
            f'  <circle cx="{cx:g}" cy="{cy:g}" r="7.5" fill="{bg}" stroke="{bdr}" stroke-width="1"/>',
            f'  <path d="M {cx - 3.2:.1f} {cy + 0.2:.1f} L {cx - 0.8:.1f} {cy + 2.7:.1f} '
            f'L {cx + 3.4:.1f} {cy - 2.5:.1f}" fill="none" stroke="{chk}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
        ]
    # "win" solid high-contrast emerald check badge
    return [
        f'  <circle cx="{cx:g}" cy="{cy:g}" r="8.2" fill="{t["emerald_fill"]}"/>',
        f'  <path d="M {cx - 3.5:.1f} {cy + 0.3:.1f} L {cx - 0.9:.1f} {cy + 3.0:.1f} '
        f'L {cx + 3.8:.1f} {cy - 2.8:.1f}" fill="none" stroke="#FFFFFF" '
        f'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
    ]


def render_vs_comparison(theme_name: str, lang: str = "en") -> str:
    """Render the high-contrast head-to-head visual comparison card deterministically."""
    is_zh = lang == "zh"
    is_dark = theme_name == "dark"
    t = THEMES[theme_name]
    copy = VS_COMPARISON_ZH if is_zh else _EN
    w, h = 920, 266

    # Winner column visual tokens
    win_bg_top = "#0D352B" if is_dark else "#ECFDF5"
    win_bg_bot = "#0A221C" if is_dark else "#F4FDF9"
    win_stripe = "#103D31" if is_dark else "#DCFCE7"
    win_bdr = "#10B981" if is_dark else "#059669"
    win_divider = "#145341" if is_dark else "#A7F3D0"
    stripe_neutral = "#1B212A" if is_dark else "#EFF3F8"
    amber_txt = t["amber"] if is_dark else "#B45309"

    lines: list[str] = [
        svg_open(w, h, copy["aria"]),
        "  <defs>",
        '    <linearGradient id="vs-win-bg" x1="0" y1="0" x2="0" y2="1">',
        f'      <stop offset="0%" stop-color="{win_bg_top}"/>',
        f'      <stop offset="100%" stop-color="{win_bg_bot}"/>',
        "    </linearGradient>",
        '    <linearGradient id="vs-win-cap" x1="0" y1="0" x2="1" y2="0">',
        '      <stop offset="0%" stop-color="#10B981"/>',
        '      <stop offset="100%" stop-color="#0EA5E9"/>',
        "    </linearGradient>",
        "  </defs>",
        f'  <rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="{t["canvas"]}"/>',
    ]

    # Top eyebrow bar matching three-pillars & token-savings language
    gap_l = 286 if is_zh else 238
    gap_r = 634 if is_zh else 682
    lines.append(
        f'  <line x1="2" y1="15" x2="{gap_l}" y2="15" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            19,
            copy["eyebrow"],
            fill=t["text_muted"],
            size=11.0 if is_zh else 10.4,
            weight=700,
            anchor="middle",
            zh=is_zh,
            extra='letter-spacing="0.9"',
        )
    )
    lines.append(
        f'  <line x1="{gap_r}" y1="15" x2="{w - 2}" y2="15" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )

    # Column geometry
    dim_x, dim_w = 2, 146
    c1_x, c1_w = 154, 210
    c2_x, c2_w = 372, 224
    c3_x, c3_w = 606, 310
    card_y, card_h = 33, 229
    win_y, win_h = 29, 235
    hdr_sep_y = 86
    row_h = 34.5

    # Capability column subtle container
    lines.append(
        f'  <rect x="{dim_x}" y="{card_y}" width="{dim_w}" height="{card_h}" rx="10" '
        f'fill="{t["card_alt"]}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            dim_x + 12,
            66,
            copy["dim_header"],
            fill=t["text_muted"],
            size=11.0 if is_zh else 10.0,
            weight=700,
            zh=is_zh,
            extra='letter-spacing="0.9"',
        )
    )

    # Card 1: /clear
    lines.append(
        f'  <rect x="{c1_x}" y="{card_y}" width="{c1_w}" height="{card_h}" rx="11" fill="{t["card"]}"/>'
    )
    lines.append(
        f'  <path d="{_top_band_path(c1_x, card_y, c1_w, r=11.0, band_h=4.5)}" fill="{t["rose_fill"]}"/>'
    )

    # Card 2: /compact
    lines.append(
        f'  <rect x="{c2_x}" y="{card_y}" width="{c2_w}" height="{card_h}" rx="11" fill="{t["card"]}"/>'
    )
    lines.append(
        f'  <path d="{_top_band_path(c2_x, card_y, c2_w, r=11.0, band_h=4.5)}" fill="{t["amber_fill"]}"/>'
    )

    # Card 3 (HERO WINNER): Baton Relay
    lines.append(
        f'  <rect x="{c3_x}" y="{win_y}" width="{c3_w}" height="{win_h}" rx="12" fill="url(#vs-win-bg)"/>'
    )
    lines.append(
        f'  <path d="{_top_band_path(c3_x, win_y, c3_w, r=12.0, band_h=6.5)}" fill="url(#vs-win-cap)"/>'
    )

    # Row zebra backgrounds (strictly clipped inside each column's inner rect)
    for idx in range(len(copy["rows"])):
        ry = hdr_sep_y + idx * row_h
        if idx % 2 == 1:
            lines.append(
                f'  <rect x="{dim_x + 1}" y="{ry:.1f}" width="{dim_w - 2}" height="{row_h:.1f}" fill="{stripe_neutral}"/>'
            )
            lines.append(
                f'  <rect x="{c1_x + 1}" y="{ry:.1f}" width="{c1_w - 2}" height="{row_h:.1f}" fill="{stripe_neutral}"/>'
            )
            lines.append(
                f'  <rect x="{c2_x + 1}" y="{ry:.1f}" width="{c2_w - 2}" height="{row_h:.1f}" fill="{stripe_neutral}"/>'
            )
            lines.append(
                f'  <rect x="{c3_x + 2}" y="{ry:.1f}" width="{c3_w - 4}" height="{row_h:.1f}" fill="{win_stripe}" fill-opacity="0.45"/>'
            )

    # Column borders (drawn after stripes so outlines stay crisp)
    lines.append(
        f'  <rect x="{c1_x}" y="{card_y}" width="{c1_w}" height="{card_h}" rx="11" '
        f'fill="none" stroke="{t["border"]}" stroke-width="1.2"/>'
    )
    lines.append(
        f'  <rect x="{c2_x}" y="{card_y}" width="{c2_w}" height="{card_h}" rx="11" '
        f'fill="none" stroke="{t["amber_border"]}" stroke-width="1.25"/>'
    )
    lines.append(
        f'  <rect x="{c3_x}" y="{win_y}" width="{c3_w}" height="{win_h}" rx="12" '
        f'fill="none" stroke="{win_bdr}" stroke-width="2.2"/>'
    )

    # Header dividers
    lines.append(
        f'  <line x1="{dim_x + 10}" y1="{hdr_sep_y}" x2="{dim_x + dim_w - 10}" y2="{hdr_sep_y}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        f'  <line x1="{c1_x + 10}" y1="{hdr_sep_y}" x2="{c1_x + c1_w - 10}" y2="{hdr_sep_y}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        f'  <line x1="{c2_x + 10}" y1="{hdr_sep_y}" x2="{c2_x + c2_w - 10}" y2="{hdr_sep_y}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        f'  <line x1="{c3_x + 12}" y1="{hdr_sep_y}" x2="{c3_x + c3_w - 12}" y2="{hdr_sep_y}" stroke="{win_divider}" stroke-width="1.2"/>'
    )

    # Card 1 header content
    lines.append(
        "  "
        + text_el(c1_x + 12, 58, "/clear", fill=t["text"], size=15.0, weight=800, mono=True)
    )
    lines.append(
        "  "
        + text_el(c1_x + 12, 75, copy["clear_sub"], fill=t["text_muted"], size=10.2, weight=500, zh=is_zh)
    )
    b1_w = 64 if is_zh else 82
    lines.extend(
        "  " + el
        for el in pill(
            c1_x + c1_w - b1_w - 10,
            43,
            b1_w,
            19,
            copy["clear_badge"],
            fill=t["rose_soft"],
            stroke=t["rose_border"],
            text_fill=t["rose"],
            size=9.4 if is_zh else 8.4,
            weight=700,
            mono=not is_zh,
            zh=is_zh,
            rx=9.5,
        )
    )

    # Card 2 header content
    lines.append(
        "  "
        + text_el(c2_x + 12, 58, "/compact", fill=t["text"], size=15.0, weight=800, mono=True)
    )
    lines.append(
        "  "
        + text_el(c2_x + 12, 75, copy["compact_sub"], fill=t["text_muted"], size=10.2, weight=500, zh=is_zh)
    )
    b2_w = 64 if is_zh else 86
    lines.extend(
        "  " + el
        for el in pill(
            c2_x + c2_w - b2_w - 10,
            43,
            b2_w,
            19,
            copy["compact_badge"],
            fill=t["amber_soft"],
            stroke=t["amber_border"],
            text_fill=amber_txt,
            size=9.4 if is_zh else 8.4,
            weight=700,
            mono=not is_zh,
            zh=is_zh,
            rx=9.5,
        )
    )

    # Card 3 (HERO WINNER) header content
    lines.append(
        "  "
        + text_el(
            c3_x + 14,
            58,
            "Baton Relay",
            fill=t["text"],
            size=16.5,
            weight=800,
            extra='letter-spacing="-0.2"',
        )
    )
    lines.append(
        "  "
        + text_el(
            c3_x + 14,
            75,
            copy["baton_sub"],
            fill=t["emerald"],
            size=10.2,
            weight=700,
            mono=True,
        )
    )
    b3_w = 78 if is_zh else 108
    b3_x = c3_x + c3_w - b3_w - 12
    lines.append(
        f'  <rect x="{b3_x}" y="42" width="{b3_w}" height="21" rx="10.5" fill="{t["emerald_fill"]}"/>'
    )
    # Crisp vector 5-point star inside badge
    sx, sy = b3_x + 12, 52.5
    lines.append(
        f'  <polygon points="{sx},{sy - 4.4:.1f} {sx + 1.3:.1f},{sy - 1.4:.1f} {sx + 4.4:.1f},{sy - 1.4:.1f} '
        f'{sx + 1.9:.1f},{sy + 0.7:.1f} {sx + 2.9:.1f},{sy + 3.9:.1f} {sx},{sy + 1.9:.1f} '
        f'{sx - 2.9:.1f},{sy + 3.9:.1f} {sx - 1.9:.1f},{sy + 0.7:.1f} {sx - 4.4:.1f},{sy - 1.4:.1f} '
        f'{sx - 1.3:.1f},{sy - 1.4:.1f}" fill="#FFFFFF"/>'
    )
    lines.append(
        "  "
        + text_el(
            b3_x + 21 + (b3_w - 26) / 2.0,
            56.0 if is_zh else 55.5,
            copy["baton_badge"],
            fill="#FFFFFF",
            size=9.8 if is_zh else 8.8,
            weight=800,
            anchor="middle",
            mono=not is_zh,
            zh=is_zh,
        )
    )

    # Render 5 comparison rows
    for idx, row in enumerate(copy["rows"]):
        ry_mid = hdr_sep_y + idx * row_h + row_h / 2.0
        ty = ry_mid + 3.8

        # Row hairline separator (between rows)
        if idx > 0:
            y_line = hdr_sep_y + idx * row_h
            lines.append(
                f'  <line x1="{dim_x + 10}" y1="{y_line:.1f}" x2="{dim_x + dim_w - 10}" y2="{y_line:.1f}" stroke="{t["border_subtle"]}" stroke-width="0.7" stroke-opacity="0.7"/>'
            )
            lines.append(
                f'  <line x1="{c1_x + 10}" y1="{y_line:.1f}" x2="{c1_x + c1_w - 10}" y2="{y_line:.1f}" stroke="{t["border_subtle"]}" stroke-width="0.7" stroke-opacity="0.7"/>'
            )
            lines.append(
                f'  <line x1="{c2_x + 10}" y1="{y_line:.1f}" x2="{c2_x + c2_w - 10}" y2="{y_line:.1f}" stroke="{t["border_subtle"]}" stroke-width="0.7" stroke-opacity="0.7"/>'
            )
            lines.append(
                f'  <line x1="{c3_x + 12}" y1="{y_line:.1f}" x2="{c3_x + c3_w - 12}" y2="{y_line:.1f}" stroke="{win_divider}" stroke-width="0.8" stroke-opacity="0.75"/>'
            )

        # Capability label
        lines.append(
            "  "
            + text_el(
                dim_x + 12,
                ty,
                row["dim"],
                fill=t["text"],
                size=11.6 if is_zh else 11.1,
                weight=700,
                zh=is_zh,
            )
        )

        # Column 1 (/clear)
        k1, v1 = row["clear"]
        lines.extend(_status_icon(k1, c1_x + 19, ry_mid, t, is_dark))
        lines.append(
            "  "
            + text_el(
                c1_x + 33,
                ty,
                v1,
                fill=t["text_sec"],
                size=10.6 if is_zh else 10.2,
                weight=500,
                zh=is_zh,
            )
        )

        # Column 2 (/compact)
        k2, v2 = row["compact"]
        lines.extend(_status_icon(k2, c2_x + 19, ry_mid, t, is_dark))
        lines.append(
            "  "
            + text_el(
                c2_x + 33,
                ty,
                v2,
                fill=t["text_sec"],
                size=10.6 if is_zh else 10.2,
                weight=500,
                zh=is_zh,
            )
        )

        # Column 3 (Baton Relay - HERO WINNER)
        k3, v3 = row["baton"]
        lines.extend(_status_icon(k3, c3_x + 22, ry_mid, t, is_dark))
        lines.append(
            "  "
            + text_el(
                c3_x + 38,
                ty,
                v3,
                fill=t["text"],
                size=11.2 if is_zh else 10.9,
                weight=700,
                zh=is_zh,
            )
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
