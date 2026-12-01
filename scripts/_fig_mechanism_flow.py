#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Closed-loop 4-step runtime mechanism flow SVG renderer (EN + ZH, light + dark)."""

from __future__ import annotations

from _fig_i18n_zh import MECHANISM_FLOW_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_EN = {
    "aria": "Baton Relay 4-Step Closed-Loop Runtime Mechanism",
    "eyebrow": "CLOSED-LOOP RUNTIME MECHANISM · PLAN -> GATE -> PACK -> FRESH RESUME",
    "steps": [
        {
            "num": "01",
            "accent": "sky",
            "cmd": "baton plan init",
            "title": "Plan & Work",
            "lines": [
                "Split task into staged batons",
                "Define explicit exit_gate checks",
                "Execute normally in active window",
            ],
        },
        {
            "num": "02",
            "accent": "amber",
            "cmd": "baton gate / T1",
            "title": "Lookahead Gate",
            "lines": [
                "Track context & turn growth rate",
                "75K-100K lookahead advisory",
                "120K hard ceiling before decay",
            ],
        },
        {
            "num": "03",
            "accent": "sky",
            "cmd": "baton pack",
            "title": "Deterministic Pack",
            "lines": [
                "Pack <= 4 KB immutable snapshot",
                "Record artifact SHA-256 & HEAD",
                "Write outside repo: BATON_STATE_DIR",
            ],
        },
        {
            "num": "04",
            "accent": "emerald",
            "cmd": "baton resume / T2",
            "title": "Fresh-Window Resume",
            "lines": [
                "Launch brand-new top-level window",
                "SQLite CAS single-claim lease",
                "128-bit fence + drift verification",
            ],
        },
    ],
    "loop_label": "Next Baton in Fresh 0% Window · 0 Compactions · 0 Repo Pollution",
    "tiers": "Antigravity Native 5-Hook + RPC  |  Universal T1 Hooks  |  Universal T2 Watchdog Loop",
}


def _top_band_path(cx: float, cy: float, cw: float, r: float = 11.0, band_h: float = 5.0) -> str:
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


def render_mechanism_flow(theme_name: str, lang: str = "en") -> str:
    """Render the 4-step closed-loop runtime mechanism diagram deterministically."""
    is_zh = lang == "zh"
    t = THEMES[theme_name]
    copy = MECHANISM_FLOW_ZH if is_zh else _EN
    w, h = 920, 244

    lines: list[str] = [
        svg_open(w, h, copy["aria"]),
        f'  <rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="{t["canvas"]}"/>',
    ]

    # Section eyebrow with flanking hairlines
    line_gap_l = 224 if is_zh else 198
    line_gap_r = 696 if is_zh else 722
    lines.append(
        f'  <line x1="3" y1="16" x2="{line_gap_l}" y2="16" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            20,
            copy["eyebrow"],
            fill=t["text_muted"],
            size=10.8 if is_zh else 10.2,
            weight=700,
            anchor="middle",
            zh=is_zh,
            extra='letter-spacing="0.8"',
        )
    )
    lines.append(
        f'  <line x1="{line_gap_r}" y1="16" x2="{w - 3}" y2="16" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )

    # Four equal-width step cards connected left-to-right
    xs = (3, 237, 471, 705)
    cy, cw, ch = 32, 212, 144
    pad = 12
    arrow_y = cy + ch / 2.0

    for idx, step in enumerate(copy["steps"]):
        cx = xs[idx]
        acc = step["accent"]
        band_fill = t[f"{acc}_fill"]
        soft = t[f"{acc}_soft"]
        bdr = t[f"{acc}_border"]
        text_col = "#B45309" if (acc == "amber" and theme_name == "light") else t[acc]

        lines.append(
            f'  <rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="11" fill="{t["card"]}"/>'
        )
        lines.append(
            f'  <path d="{_top_band_path(cx, cy, cw, r=11.0, band_h=5.0)}" fill="{band_fill}"/>'
        )
        lines.append(
            f'  <rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="11" '
            f'fill="none" stroke="{bdr}" stroke-width="1.3"/>'
        )

        # Step number badge
        lines.extend(
            "  " + el
            for el in pill(
                cx + pad,
                cy + 13,
                28,
                20,
                step["num"],
                fill=soft,
                stroke=bdr,
                text_fill=text_col,
                size=10.0,
                weight=700,
                mono=True,
                rx=10,
            )
        )

        # Monospace CLI/tier badge
        cmd_w = 124
        lines.extend(
            "  " + el
            for el in pill(
                cx + cw - pad - cmd_w,
                cy + 13,
                cmd_w,
                20,
                step["cmd"],
                fill=t["card_alt"],
                stroke=t["border"],
                text_fill=t["text_sec"],
                size=8.6,
                weight=600,
                mono=True,
                rx=6,
            )
        )

        # Step title
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 56,
                step["title"],
                fill=t["text"],
                size=14.2 if is_zh else 13.6,
                weight=700,
                zh=is_zh,
            )
        )
        lines.append(
            f'  <line x1="{cx + pad}" y1="{cy + 67}" x2="{cx + cw - pad}" y2="{cy + 67}" '
            f'stroke="{t["border_subtle"]}" stroke-width="1"/>'
        )

        # Three concise bullet lines
        for line_idx, body_line in enumerate(step["lines"]):
            ly = cy + 86 + line_idx * 18
            lines.append(
                f'  <circle cx="{cx + pad + 3}" cy="{ly - 3.5:g}" r="2.1" fill="{band_fill}"/>'
            )
            lines.append(
                "  "
                + text_el(
                    cx + pad + 10,
                    ly,
                    body_line,
                    fill=t["text_sec"],
                    size=9.8 if is_zh else 9.6,
                    weight=500,
                    zh=is_zh,
                )
            )

        # Right-pointing connector arrow to next step
        if idx < 3:
            ax1 = cx + cw + 3
            ax2 = xs[idx + 1] - 8
            tip_x = xs[idx + 1] - 3
            lines.append(
                f'  <line x1="{ax1}" y1="{arrow_y:g}" x2="{ax2}" y2="{arrow_y:g}" '
                f'stroke="{t["slate"]}" stroke-width="1.8" stroke-linecap="round"/>'
            )
            lines.append(
                f'  <polygon points="{tip_x},{arrow_y:g} {ax2 - 1},{arrow_y - 4.2:g} '
                f'{ax2 - 1},{arrow_y + 4.2:g}" fill="{t["slate"]}"/>'
            )

    # Bottom loopback arrow from Step 4 back to Step 1 with centered status pill
    loop_y = 195.0
    x_start = xs[3] + cw / 2.0  # 811
    x_end = xs[0] + cw / 2.0    # 109
    pill_w = 344 if is_zh else 448
    pill_x = (w - pill_w) / 2.0
    pill_h = 20
    pill_y = loop_y - pill_h / 2.0

    lines.append(
        f'  <path d="M {x_start:g} {cy + ch} V {loop_y:g} H {pill_x + pill_w:g}" '
        f'fill="none" stroke="{t["emerald"]}" stroke-width="1.7" stroke-linejoin="round"/>'
    )
    lines.append(
        f'  <path d="M {pill_x:g} {loop_y:g} H {x_end:g} V {cy + ch + 6}" '
        f'fill="none" stroke="{t["emerald"]}" stroke-width="1.7" stroke-linejoin="round"/>'
    )
    lines.append(
        f'  <polygon points="{x_end:g},{cy + ch + 1} {x_end - 4.5:g},{cy + ch + 8} '
        f'{x_end + 4.5:g},{cy + ch + 8}" fill="{t["emerald"]}"/>'
    )
    lines.extend(
        "  " + el
        for el in pill(
            pill_x,
            pill_y,
            pill_w,
            pill_h,
            copy["loop_label"],
            fill=t["emerald_soft"],
            stroke=t["emerald_border"],
            text_fill=t["emerald"],
            size=9.8 if is_zh else 9.5,
            weight=700,
            zh=is_zh,
            rx=10,
        )
    )

    # Compact bottom integration tier strip
    lines.append(
        f'  <rect x="3" y="213" width="{w - 6}" height="24" rx="6" '
        f'fill="{t["card_alt"]}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            228.5,
            copy["tiers"],
            fill=t["text_sec"],
            size=9.9 if is_zh else 9.6,
            weight=600,
            anchor="middle",
            zh=is_zh,
        )
    )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
