#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Clean-window lookahead trajectory SVG renderer."""

from __future__ import annotations

from typing import Any

from _fig_theme import THEMES, pill, svg_open, text_el


def _tx(turn: float) -> float:
    return 78.0 + (turn - 1.0) / 39.0 * 804.0


def _ty(k_tok: float) -> float:
    return 360.0 - (k_tok / 160.0) * 256.0


def _pts(pairs: list[tuple[float, float]]) -> str:
    return " ".join(f"{_tx(x):.1f},{_ty(y):.1f}" for x, y in pairs)


def render_clean_window(theme_name: str, summary: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 920, 420
    by_arm = summary["by_arm"]
    relay_k = round(by_arm["relay"]["peak_context_tokens_mean"] / 1000.0, 1)
    cont_k = round(by_arm["continuous"]["peak_context_tokens_mean"] / 1000.0, 1)
    reread_kb = round(by_arm["continuous"]["reread_bytes_mean"] / 1000.0, 1)

    lines: list[str] = [
        svg_open(w, h, "Clean-Window Handoff vs Continuous and Compaction"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(28, 33, "Clean-Window Handoff vs. Continuous / Compaction", fill=t["text"], size=16.5, weight=700),
        "  " + text_el(
            28,
            52,
            f"Unified Q/I/C/M policy \u00b7 Q=120k default ({relay_k:.1f}k vs {cont_k:.1f}k synthetic) \u00b7 scales <64k on tight C",
            fill=t["text_sec"],
            size=11.0,
        ),
        *[
            "  " + ln
            for ln in pill(
                624, 16, 270, 24, "hard = min(Q, K(U - M - 1))",
                fill=t["card"], stroke=t["border"], text_fill=t["sky"], size=10.5, weight=600, mono=True,
            )
        ],
        f'  <line x1="28" y1="73" x2="50" y2="73" stroke="{t["rose"]}" stroke-width="3" stroke-linecap="round"/>',
        f'  <circle cx="39" cy="73" r="3.5" fill="{t["rose"]}"/>',
        "  " + text_el(56, 77, "Continuous / /compact", fill=t["text"], size=11.2, weight=600),
        f'  <line x1="204" y1="73" x2="226" y2="73" stroke="{t["sky"]}" stroke-width="3" stroke-linecap="round"/>',
        f'  <circle cx="215" cy="73" r="3.5" fill="{t["emerald"]}"/>',
        "  " + text_el(232, 77, "Baton Relay (Q/I/C/M + Focus)", fill=t["text"], size=11.2, weight=600),
        f'  <line x1="444" y1="73" x2="468" y2="73" stroke="{t["amber"]}" stroke-width="2" stroke-dasharray="5,4"/>',
        "  " + text_el(474, 77, "100k Lookahead Trigger", fill=t["text_sec"], size=10.8),
        f'  <line x1="650" y1="73" x2="674" y2="73" stroke="{t["rose"]}" stroke-width="2" stroke-dasharray="5,4"/>',
        "  " + text_el(680, 77, "Hard Limit: min(Q, K(U-M-1))", fill=t["text_sec"], size=10.8),
    ]

    for yk in (0, 40, 80, 120, 160):
        yy = _ty(yk)
        stroke = t["border"] if yk == 0 else t["grid"]
        lines.append(f'  <line x1="78" y1="{yy:.1f}" x2="882" y2="{yy:.1f}" stroke="{stroke}" stroke-width="1"/>')
        lines.append("  " + text_el(68, yy + 4, f"{yk}k", fill=t["text_muted"], size=10.5, anchor="end", mono=True))

    lines.append("  " + text_el(20, 232, "Context Occupancy (k tokens)", fill=t["text_sec"], size=11.5, weight=600, anchor="middle", extra='transform="rotate(-90 20 232)"'))

    y120 = _ty(120)
    y100 = _ty(100)
    lines.append(f'  <line x1="78" y1="{y120:.1f}" x2="882" y2="{y120:.1f}" stroke="{t["rose"]}" stroke-width="1.6" stroke-dasharray="6,4"/>')
    lines.append("  " + text_el(86, y120 - 5, "120k Hard Limit", fill=t["rose"], size=10.5, weight=700))
    lines.append(f'  <line x1="78" y1="{y100:.1f}" x2="882" y2="{y100:.1f}" stroke="{t["amber"]}" stroke-width="1.6" stroke-dasharray="6,4"/>')
    lines.append("  " + text_el(86, y100 - 5, "100k Lookahead Trigger", fill=t["amber"], size=10.5, weight=700))

    for turn in (1, 5, 10, 15, 20, 25, 30, 35, 40):
        xx = _tx(turn)
        lines.append(f'  <line x1="{xx:.1f}" y1="360" x2="{xx:.1f}" y2="365" stroke="{t["border"]}" stroke-width="1"/>')
        lbl = f"Turn {turn}" if turn == 1 else str(turn)
        lines.append("  " + text_el(xx, 379, lbl, fill=t["text_muted"], size=10.5, anchor="middle", mono=True))
    lines.append("  " + text_el(480, 402, "Task Execution Progress (Turns)", fill=t["text_sec"], size=11.5, weight=600, anchor="middle"))

    # Baton Relay clean-window cycles starting cleanly from 3.2k
    batons = [
        [(1, 3.2), (13, relay_k)],
        [(14, 3.2), (26, round(relay_k - 0.3, 1))],
        [(27, 3.2), (40, relay_k)],
    ]
    for seg in batons:
        poly = _pts([(seg[0][0], 0.0), seg[0], seg[1], (seg[1][0], 0.0)])
        lines.append(f'  <polygon points="{poly}" fill="{t["sky_fill"]}" opacity="0.10"/>')
        lines.append(f'  <polyline points="{_pts(seg)}" fill="none" stroke="{t["sky"]}" stroke-width="3" stroke-linecap="round"/>')
        lines.append(f'  <circle cx="{_tx(seg[0][0]):.1f}" cy="{_ty(seg[0][1]):.1f}" r="3.5" fill="{t["sky"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')
        lines.append(f'  <circle cx="{_tx(seg[1][0]):.1f}" cy="{_ty(seg[1][1]):.1f}" r="4.5" fill="{t["emerald"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')

    for t_end, t_next, peak_k in ((13, 14, relay_k), (26, 27, round(relay_k - 0.3, 1))):
        x_e, y_e = _tx(t_end), _ty(peak_k)
        x_n, y_n = _tx(t_next), _ty(3.2)
        lines.append(f'  <line x1="{x_e:.1f}" y1="{y_e + 5:.1f}" x2="{x_n:.1f}" y2="{y_n - 5:.1f}" stroke="{t["emerald"]}" stroke-width="2" stroke-dasharray="4,3"/>')

    for bx, blabel in ((_tx(9.5), "Baton 1"), (_tx(22), "Baton 2"), (_tx(35.5), "Baton 3")):
        lines.extend("  " + ln for ln in pill(bx - 32, 332, 64, 21, blabel, fill=t["sky_soft"], stroke=t["sky_border"], text_fill=t["sky"], size=10.5, weight=700, rx=10))

    # Continuous / /compact trajectory separated cleanly from Baton 1
    cont_pts = [
        (1, 20.0), (5, 44.0), (10, 74.0), (15, 99.0), (19, 115.0),
        (20, 72.0), (23, 98.0), (27, 118.0), (31, 131.0), (35, 143.0), (40, cont_k),
    ]
    lines.append(f'  <polyline points="{_pts(cont_pts)}" fill="none" stroke="{t["rose"]}" stroke-width="2.8" stroke-linejoin="round" stroke-linecap="round"/>')
    lines.append(f'  <circle cx="{_tx(19):.1f}" cy="{_ty(115.0):.1f}" r="4.5" fill="{t["orange"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')
    lines.append(f'  <circle cx="{_tx(40):.1f}" cy="{_ty(cont_k):.1f}" r="5" fill="{t["rose"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')

    # Adaptive Q/I/C/M callout strictly above 120k line and left of Constraint decay pill
    lines.append(f'  <rect x="86" y="106" width="238" height="42" rx="7" fill="{t["emerald_soft"]}" stroke="{t["emerald_border"]}" stroke-width="1.2"/>')
    lines.append("  " + text_el(96, 123, "Adaptive Q/I/C/M Scaling", fill=t["emerald"], size=10.3, weight=700))
    lines.append("  " + text_el(96, 139, "U>=132k -> 120k | C=64k -> 55-56k (0 comp.)", fill=t["text"], size=9.6, weight=600))

    # Annotation capsules with zero crossing
    lines.append(f'  <line x1="398" y1="138" x2="{_tx(19) - 3:.1f}" y2="{_ty(115.0) - 4:.1f}" stroke="{t["rose"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(334, 114, 128, 24, "Constraint decay", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=10.5, weight=700, rx=12))

    lines.append(f'  <line x1="600" y1="138" x2="{_tx(30):.1f}" y2="{_ty(128.0) - 4:.1f}" stroke="{t["rose"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(516, 114, 168, 24, "No SHA-256 drift check", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=10.5, weight=700, rx=12))

    lines.append(f'  <line x1="766" y1="173" x2="{_tx(35):.1f}" y2="{_ty(143.0) + 5:.1f}" stroke="{t["amber"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(682, 173, 174, 22, f"Full re-read ({reread_kb:.1f} KB)", fill=t["amber_soft"], stroke=t["amber_border"], text_fill=t["amber"], size=10.5, weight=700, rx=11))

    # Baton Relay callout strictly left of Baton 3 slope, pointing cleanly left to Baton 2 peak
    lines.append(f'  <line x1="602" y1="217" x2="{_tx(26) + 5:.1f}" y2="{_ty(relay_k - 0.3):.1f}" stroke="{t["emerald"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(602, 206, 226, 23, f"Peak <= {relay_k:.1f}k (Q=120k) \u00b7 <= 4096 B", fill=t["emerald_soft"], stroke=t["emerald_border"], text_fill=t["emerald"], size=10.1, weight=700, rx=11.5))

    lines.append("  " + text_el(_tx(40) - 6, _ty(cont_k) - 10, f"~{cont_k:.1f}k peak", fill=t["rose"], size=11, weight=700, anchor="end", mono=True))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
