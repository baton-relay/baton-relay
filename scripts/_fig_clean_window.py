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

    lines: list[str] = [
        svg_open(w, h, "Clean-Window Handoff vs Auto-Compaction"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(28, 33, "Clean-Window Handoff vs. Auto-Compaction", fill=t["text"], size=16.5, weight=700),
        "  " + text_el(
            28,
            52,
            f"Unified Q/I/C/M policy \u00b7 Q=120k default ({relay_k:.1f}k peak, <= 4096 B, 0 comp.) \u00b7 scales <64k on tight C",
            fill=t["text_sec"],
            size=10.8,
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
        "  " + text_el(56, 77, "Auto-compact / /compact", fill=t["text"], size=11.0, weight=600),
        f'  <line x1="214" y1="73" x2="236" y2="73" stroke="{t["sky"]}" stroke-width="3" stroke-linecap="round"/>',
        f'  <circle cx="225" cy="73" r="3.5" fill="{t["emerald"]}"/>',
        "  " + text_el(242, 77, "Baton Relay (Q/I/C/M + Focus)", fill=t["text"], size=11.0, weight=600),
        f'  <line x1="444" y1="73" x2="468" y2="73" stroke="{t["amber"]}" stroke-width="2" stroke-dasharray="5,4"/>',
        "  " + text_el(474, 77, "100k Lookahead Trigger", fill=t["text_sec"], size=10.6),
        f'  <line x1="646" y1="73" x2="670" y2="73" stroke="{t["rose"]}" stroke-width="2" stroke-dasharray="5,4"/>',
        "  " + text_el(676, 77, "Hard Limit: min(Q, K(U-M-1))", fill=t["text_sec"], size=10.6),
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

    # Auto-compact / /compact high-water sawtooth crossing >120k with a rising residual floor
    compact_pts = [
        (1, 18.0), (5, 46.0), (10, 82.0), (14, 112.0), (17, 132.0),
        (18, 76.0), (22, 108.0), (26, 135.0),
        (27, 92.0), (31, 119.0), (34, 138.0),
        (35, 106.0), (40, 138.0),
    ]
    floor_pts = [(18, 76.0), (27, 92.0), (35, 106.0)]
    lines.append(f'  <polyline points="{_pts(floor_pts)}" fill="none" stroke="{t["amber"]}" stroke-width="1.8" stroke-dasharray="4,3" opacity="0.85"/>')
    lines.append(f'  <polyline points="{_pts(compact_pts)}" fill="none" stroke="{t["rose"]}" stroke-width="2.8" stroke-linejoin="round" stroke-linecap="round"/>')
    for px, py in ((17, 132.0), (26, 135.0), (34, 138.0)):
        lines.append(f'  <circle cx="{_tx(px):.1f}" cy="{_ty(py):.1f}" r="4.5" fill="{t["orange"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')
    for fx, fy in floor_pts:
        lines.append(f'  <circle cx="{_tx(fx):.1f}" cy="{_ty(fy):.1f}" r="3.6" fill="{t["amber"]}" stroke="{t["canvas"]}" stroke-width="1.4"/>')
    lines.append(f'  <circle cx="{_tx(40):.1f}" cy="{_ty(138.0):.1f}" r="4.5" fill="{t["rose"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')

    # Adaptive Q/I/C/M callout strictly above 120k line and left of Constraint decay pill
    lines.append(f'  <rect x="86" y="104" width="238" height="42" rx="7" fill="{t["emerald_soft"]}" stroke="{t["emerald_border"]}" stroke-width="1.2"/>')
    lines.append("  " + text_el(96, 121, "Adaptive Q/I/C/M Scaling", fill=t["emerald"], size=10.3, weight=700))
    lines.append("  " + text_el(96, 137, "U>=132k -> 120k | C=64k -> 55-56k (0 comp.)", fill=t["text"], size=9.6, weight=600))

    # Top annotation capsules pointing straight down to the 3 >120k auto-compaction triggers
    lines.append(f'  <line x1="{_tx(17):.1f}" y1="128" x2="{_tx(17):.1f}" y2="{_ty(132.0) - 5:.1f}" stroke="{t["rose"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(340, 106, 134, 22, "Constraint decay", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=10.3, weight=700, rx=11))

    lines.append(f'  <line x1="{_tx(26):.1f}" y1="128" x2="{_tx(26):.1f}" y2="{_ty(135.0) - 5:.1f}" stroke="{t["rose"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(496, 106, 172, 22, "No SHA-256 drift check", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=10.3, weight=700, rx=11))

    lines.append(f'  <line x1="{_tx(34):.1f}" y1="128" x2="{_tx(34):.1f}" y2="{_ty(138.0) - 5:.1f}" stroke="{t["rose"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(682, 106, 188, 22, "Repeated lossy compaction", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=10.3, weight=700, rx=11))

    # Rising residual floor callout in the open band between the red sawtooth and Baton 3
    lines.append(f'  <line x1="{_tx(35):.1f}" y1="{_ty(106.0) + 4.5:.1f}" x2="{_tx(35):.1f}" y2="212" stroke="{t["amber"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(634, 212, 192, 22, "Rising floor: 76k -> 92k -> 106k", fill=t["amber_soft"], stroke=t["amber_border"], text_fill=t["amber"], size=10.0, weight=700, rx=11))

    # Baton Relay clean-reset callout tucked cleanly below Baton 3 slope
    lines.append(f'  <line x1="806" y1="300" x2="{_tx(36.3):.1f}" y2="{_ty(66.5) + 4:.1f}" stroke="{t["emerald"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(728, 300, 152, 22, f"Peak {relay_k:.1f}k \u00b7 3.2k reset", fill=t["emerald_soft"], stroke=t["emerald_border"], text_fill=t["emerald"], size=10.2, weight=700, rx=11))

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
