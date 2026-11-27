#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Clean-window lookahead trajectory SVG renderer."""

from __future__ import annotations

import math
from typing import Any

from _fig_theme import THEMES, pill, svg_open, text_el


def _tx(turn: float) -> float:
    return 74.0 + (turn - 1.0) / 39.0 * 812.0


def _ty(k_tok: float) -> float:
    return 362.0 - (k_tok / 160.0) * 264.0


def _pts(pairs: list[tuple[float, float]]) -> str:
    return " ".join(f"{_tx(x):.1f},{_ty(y):.1f}" for x, y in pairs)


def _arrow_head(x1: float, y1: float, x2: float, y2: float, fill: str, size: float = 7.5) -> str:
    ang = math.atan2(y2 - y1, x2 - x1)
    a1 = ang + math.pi * 0.82
    a2 = ang - math.pi * 0.82
    p1 = (x2 + size * math.cos(a1), y2 + size * math.sin(a1))
    p2 = (x2 + size * math.cos(a2), y2 + size * math.sin(a2))
    pts = f"{x2:.1f},{y2:.1f} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}"
    return f'  <polygon points="{pts}" fill="{fill}"/>'


def _diamond(cx: float, cy: float, r: float, *, fill: str, stroke: str, stroke_width: float = 1.6) -> str:
    pts = f"{cx:.1f},{cy - r:.1f} {cx + r:.1f},{cy:.1f} {cx:.1f},{cy + r:.1f} {cx - r:.1f},{cy:.1f}"
    return f'  <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:g}"/>'


def _callout_card(
    x: float,
    y: float,
    w: float,
    h: float,
    line1: str,
    line2: str,
    *,
    fill: str,
    stroke: str,
    c1: str,
    c2: str,
    s1: float = 9.4,
    s2: float = 9.0,
) -> list[str]:
    return [
        f'  <rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.1"/>',
        "  " + text_el(x + 8, y + 13.5, line1, fill=c1, size=s1, weight=700),
        "  " + text_el(x + 8, y + 26.5, line2, fill=c2, size=s2, weight=600),
    ]


def render_clean_window(theme_name: str, summary: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 920, 478
    by_arm = summary["by_arm"]
    relay_k = round(by_arm["relay"]["peak_context_tokens_mean"] / 1000.0, 1)
    relay_billed_k = round(by_arm["relay"]["total_billed_tokens_mean"] / 1000.0, 1)
    compact_billed_k = round(by_arm["native_compact"]["total_billed_tokens_mean"] / 1000.0, 1)
    billed_save_pct = (
        (by_arm["native_compact"]["total_billed_tokens_mean"] - by_arm["relay"]["total_billed_tokens_mean"])
        / by_arm["native_compact"]["total_billed_tokens_mean"]
        * 100.0
    )
    reread_b = round(by_arm["relay"]["reread_bytes_mean"])

    lines: list[str] = [
        svg_open(w, h, "Clean-Window Two-Tier Lookahead Relay vs Auto-Compaction"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(28, 32, "Clean-Window Lookahead Relay vs. Auto-Compaction", fill=t["text"], size=16.2, weight=700),
        "  " + text_el(
            28,
            51,
            f"Two-tier lookahead (Strategic plan <75k + Tactical slope 75k-100k) \u00b7 Q=120k ({relay_k:.1f}k peak, <=4 KiB, 0 comp.)",
            fill=t["text_sec"],
            size=10.2,
        ),
        *[
            "  " + ln
            for ln in pill(
                638, 15, 256, 24, "hard = min(Q, K(U - M - 1))",
                fill=t["card"], stroke=t["border"], text_fill=t["sky"], size=10.3, weight=600, mono=True,
            )
        ],
        # Compact single-row legend (7 items, balanced across x=28..886)
        f'  <line x1="28" y1="72" x2="46" y2="72" stroke="{t["rose"]}" stroke-width="2.8" stroke-linecap="round"/>',
        f'  <circle cx="37" cy="72" r="3.0" fill="{t["rose"]}"/>',
        "  " + text_el(52, 76, "Auto-compact", fill=t["text"], size=10.1, weight=600),
        f'  <line x1="136" y1="72" x2="154" y2="72" stroke="{t["sky"]}" stroke-width="2.8" stroke-linecap="round"/>',
        f'  <circle cx="145" cy="72" r="3.0" fill="{t["sky"]}"/>',
        "  " + text_el(160, 76, "Baton work", fill=t["text"], size=10.1, weight=600),
        _diamond(238, 72, 4.6, fill=t["emerald_soft"], stroke=t["emerald"], stroke_width=1.6),
        "  " + text_el(249, 76, "Plan exit_gate", fill=t["text"], size=10.1, weight=600),
        f'  <line x1="340" y1="72" x2="358" y2="72" stroke="{t["emerald"]}" stroke-width="3.6" stroke-linecap="round"/>',
        f'  <circle cx="358" cy="72" r="3.1" fill="{t["emerald"]}"/>',
        "  " + text_el(366, 76, "Pack (+1 turn)", fill=t["text"], size=10.1, weight=600),
        f'  <line x1="458" y1="72" x2="476" y2="72" stroke="{t["amber"]}" stroke-width="2.0" stroke-dasharray="4,3"/>',
        _arrow_head(458, 72, 480, 72, t["amber"], size=5.8),
        "  " + text_el(486, 76, "Tactical slope (H<=3)", fill=t["text_sec"], size=10.0),
        f'  <rect x="614" y="66" width="15" height="12" rx="2" fill="{t["amber_fill"]}" opacity="0.22" stroke="{t["amber"]}" stroke-width="0.9"/>',
        "  " + text_el(635, 76, "75k-100k band", fill=t["text_sec"], size=10.0),
        f'  <line x1="734" y1="72" x2="754" y2="72" stroke="{t["rose"]}" stroke-width="1.8" stroke-dasharray="5,3"/>',
        "  " + text_el(760, 76, "120k hard limit", fill=t["text_sec"], size=10.0),
    ]

    # Auto-compact shaded area (lowest z-order) showing high cumulative billed context
    compact_pts = [
        (1, 24.0), (6, 86.0), (12, 134.0),
        (13, 82.0), (20, 136.0),
        (21, 98.0), (29, 138.0),
        (30, 114.0), (40, 142.0),
    ]
    compact_area = [(1, 0.0), *compact_pts, (40, 0.0)]
    lines.append(f'  <polygon points="{_pts(compact_area)}" fill="{t["rose_fill"]}" opacity="0.055"/>')

    # 75k-100k Lookahead monitor band
    y120, y100, y75 = _ty(120), _ty(100), _ty(75)
    lines.append(
        f'  <rect x="74" y="{y100:.1f}" width="812" height="{y75 - y100:.1f}" '
        f'fill="{t["amber_fill"]}" opacity="0.09"/>'
    )

    # Horizontal grid + Y-axis labels
    for yk in (0, 40, 80, 120, 160):
        yy = _ty(yk)
        stroke = t["border"] if yk == 0 else t["grid"]
        lines.append(f'  <line x1="74" y1="{yy:.1f}" x2="886" y2="{yy:.1f}" stroke="{stroke}" stroke-width="1"/>')
        lines.append("  " + text_el(64, yy + 4, f"{yk}k", fill=t["text_muted"], size=10.3, anchor="end", mono=True))
    lines.append(
        "  "
        + text_el(
            19, 230, "Context Occupancy (k tokens)",
            fill=t["text_sec"], size=11.2, weight=600, anchor="middle", extra='transform="rotate(-90 19 230)"',
        )
    )

    # Threshold reference lines (120k hard, 100k soft, 75k monitor floor, 3.2k resume floor)
    lines.append(f'  <line x1="74" y1="{y120:.1f}" x2="886" y2="{y120:.1f}" stroke="{t["rose"]}" stroke-width="1.5" stroke-dasharray="6,4"/>')
    lines.append("  " + text_el(80, y120 - 5, "120k Hard Limit", fill=t["rose"], size=10.2, weight=700))
    lines.append(f'  <line x1="74" y1="{y100:.1f}" x2="886" y2="{y100:.1f}" stroke="{t["amber"]}" stroke-width="1.5" stroke-dasharray="6,4"/>')
    lines.append("  " + text_el(80, y100 - 5, "100k Soft Limit", fill=t["amber"], size=10.2, weight=700))
    lines.append(f'  <line x1="74" y1="{y75:.1f}" x2="886" y2="{y75:.1f}" stroke="{t["amber"]}" stroke-width="1.1" stroke-dasharray="4,4" opacity="0.72"/>')
    lines.append("  " + text_el(80, y75 - 4, "75k", fill=t["amber"], size=9.6, weight=700, mono=True))
    lines.append("  " + text_el(880, 214, "75k-100k Tactical Monitor", fill=t["amber"], size=9.8, weight=700, anchor="end"))
    lines.append("  " + text_el(880, 228, "Slope H<=3 \u00b7 Pack fits M=12k", fill=t["text_sec"], size=9.1, weight=600, anchor="end"))

    y32 = _ty(3.2)
    lines.append(f'  <line x1="{_tx(1):.1f}" y1="{y32:.1f}" x2="{_tx(27):.1f}" y2="{y32:.1f}" stroke="{t["emerald"]}" stroke-width="1.0" stroke-dasharray="2,3" opacity="0.55"/>')

    # X-axis ticks + title
    for turn in (1, 5, 10, 15, 20, 25, 30, 35, 40):
        xx = _tx(turn)
        lines.append(f'  <line x1="{xx:.1f}" y1="362" x2="{xx:.1f}" y2="367" stroke="{t["border"]}" stroke-width="1"/>')
        lbl = f"Turn {turn}" if turn == 1 else str(turn)
        lines.append("  " + text_el(xx, 381, lbl, fill=t["text_muted"], size=10.3, anchor="middle", mono=True))
    lines.append("  " + text_el(480, 400, "Task Execution Progress (Turns)", fill=t["text_sec"], size=11.2, weight=600, anchor="middle"))

    # Two-tier Baton Relay cycles: (mode, work_seg, pack_seg_or_None, proj_ray_or_None)
    # Baton 1: Strategic baton_plan exit_gate (<75k, default target ~70k -> 68k + Pack +1 turn -> 71.5k)
    # Baton 2: Tactical slope lookahead (passes 75k with H=4.1>3, triggers H=2.0<=3 @ 88k -> Pack +1 turn -> 92.0k)
    # Baton 3: Terminal gate natural finish at 64k (no extra pack)
    baton_specs = [
        ("strategic", [(1, 3.2), (9, 68.0)], [(9, 68.0), (10, 71.5)], None),
        ("tactical", [(11, 3.2), (25, 88.0)], [(25, 88.0), (26, relay_k)], ((25, 88.0), (27.4, 102.5))),
        ("terminal", [(27, 3.2), (40, 64.0)], None, None),
    ]
    for mode, work, pack, proj in baton_specs:
        poly = _pts([(work[0][0], 0.0), work[0], work[1], (work[1][0], 0.0)])
        lines.append(f'  <polygon points="{poly}" fill="{t["sky_fill"]}" opacity="0.13"/>')
        lines.append(f'  <polyline points="{_pts(work)}" fill="none" stroke="{t["sky"]}" stroke-width="3.0" stroke-linecap="round"/>')
        lines.append(f'  <circle cx="{_tx(work[0][0]):.1f}" cy="{_ty(work[0][1]):.1f}" r="3.6" fill="{t["sky"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')
        if pack:
            pack_poly = _pts([(pack[0][0], 0.0), pack[0], pack[1], (pack[1][0], 0.0)])
            lines.append(f'  <polygon points="{pack_poly}" fill="{t["emerald_fill"]}" opacity="0.22"/>')
            lines.append(f'  <polyline points="{_pts(pack)}" fill="none" stroke="{t["emerald"]}" stroke-width="3.8" stroke-linecap="round"/>')
            if mode == "strategic":
                lines.append(_diamond(_tx(pack[0][0]), _ty(pack[0][1]), 5.2, fill=t["emerald_soft"], stroke=t["emerald"], stroke_width=1.8))
            else:
                lines.append(f'  <circle cx="{_tx(pack[0][0]):.1f}" cy="{_ty(pack[0][1]):.1f}" r="4.0" fill="{t["amber"]}" stroke="{t["canvas"]}" stroke-width="1.4"/>')
            lines.append(f'  <circle cx="{_tx(pack[1][0]):.1f}" cy="{_ty(pack[1][1]):.1f}" r="4.4" fill="{t["emerald"]}" stroke="{t["canvas"]}" stroke-width="1.5"/>')
        else:
            # Terminal gate natural completion marker
            ex, ey = _tx(work[1][0]), _ty(work[1][1])
            lines.append(f'  <circle cx="{ex:.1f}" cy="{ey:.1f}" r="6.8" fill="{t["emerald_soft"]}" stroke="{t["emerald"]}" stroke-width="1.5"/>')
            lines.append(f'  <circle cx="{ex:.1f}" cy="{ey:.1f}" r="3.4" fill="{t["emerald"]}"/>')
        if proj:
            (px1, py1), (px2, py2) = proj
            x1, y1, x2, y2 = _tx(px1), _ty(py1), _tx(px2), _ty(py2)
            lines.append(f'  <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{t["amber"]}" stroke-width="2.0" stroke-dasharray="4,3"/>')
            lines.append(_arrow_head(x1, y1, x2, y2, t["amber"], size=7.2))

    # Baton 2 safe-pass 75k check marker (turn 22.85 where slope 6.06k/turn gives H=4.13 > 3)
    lines.append(f'  <circle cx="{_tx(22.85):.1f}" cy="{_ty(75.0):.1f}" r="3.8" fill="{t["canvas"]}" stroke="{t["sky"]}" stroke-width="2.0"/>')

    # Clean-window drop lines from pack-end to 3.2k next-baton resume
    for t_end, t_next, peak_k in ((10, 11, 71.5), (26, 27, relay_k)):
        x_e, y_e = _tx(t_end), _ty(peak_k)
        x_n, y_n = _tx(t_next), _ty(3.2)
        lines.append(f'  <line x1="{x_e:.1f}" y1="{y_e + 5:.1f}" x2="{x_n:.1f}" y2="{y_n - 5:.1f}" stroke="{t["emerald"]}" stroke-width="1.9" stroke-dasharray="4,3"/>')

    # Auto-compact rising residual floor and sawtooth curve
    floor_pts = [(13, 82.0), (21, 98.0), (30, 114.0)]
    lines.append(f'  <polyline points="{_pts(floor_pts)}" fill="none" stroke="{t["amber"]}" stroke-width="1.6" stroke-dasharray="4,3" opacity="0.82"/>')
    lines.append(f'  <polyline points="{_pts(compact_pts)}" fill="none" stroke="{t["rose"]}" stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round"/>')
    for px, py in ((12, 134.0), (20, 136.0), (29, 138.0)):
        lines.append(f'  <circle cx="{_tx(px):.1f}" cy="{_ty(py):.1f}" r="4.3" fill="{t["orange"]}" stroke="{t["canvas"]}" stroke-width="1.4"/>')
    for fx, fy in floor_pts:
        lines.append(f'  <circle cx="{_tx(fx):.1f}" cy="{_ty(fy):.1f}" r="3.5" fill="{t["amber"]}" stroke="{t["canvas"]}" stroke-width="1.3"/>')
    lines.append(f'  <circle cx="{_tx(40):.1f}" cy="{_ty(142.0):.1f}" r="4.3" fill="{t["rose"]}" stroke="{t["canvas"]}" stroke-width="1.4"/>')

    # Top-left policy card + 3 auto-compact failure capsules
    lines.extend(
        _callout_card(
            80, 101, 184, 34, "Adaptive Q/I/C/M Policy", "U>=132k->120k | C=64k->55k",
            fill=t["emerald_soft"], stroke=t["emerald_border"], c1=t["emerald"], c2=t["text"], s1=9.6, s2=9.1,
        )
    )
    for lx, pk_y, bx, bw, blbl in (
        (_tx(12), 134.0, 278, 124, "Constraint decay"),
        (_tx(20), 136.0, 416, 158, "No SHA-256 drift check"),
        (_tx(29), 138.0, 588, 166, "Repeated lossy compact"),
    ):
        lines.append(f'  <line x1="{lx:.1f}" y1="124" x2="{lx:.1f}" y2="{_ty(pk_y) - 5:.1f}" stroke="{t["rose"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
        lines.extend("  " + ln for ln in pill(bx, 103, bw, 21, blbl, fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=9.8, weight=700, rx=10.5))

    # Rising residual floor pill cleanly tucked between 120k and 100k on the right
    lines.append(f'  <line x1="{_tx(30) + 4:.1f}" y1="{_ty(114.0):.1f}" x2="716" y2="181" stroke="{t["amber"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(716, 171, 166, 20, "Rising floor: 82->98->114k", fill=t["amber_soft"], stroke=t["amber_border"], text_fill=t["amber"], size=9.6, weight=700, rx=10))

    # Baton 1 strategic plan exit_gate (<75k) + explicit pack tail callout
    lines.append(f'  <line x1="274" y1="248" x2="{_tx(10) + 4:.1f}" y2="{_ty(71.5) + 1:.1f}" stroke="{t["emerald"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    lines.extend(
        _callout_card(
            274, 243, 152, 34, "Strategic: exit_gate @ 68k", "Plan ~70k -> Pack +1 (<75k)",
            fill=t["emerald_soft"], stroke=t["emerald_border"], c1=t["emerald"], c2=t["text_sec"], s1=9.1, s2=8.9,
        )
    )

    # Baton 2 tactical safe-pass check at 75k
    lines.append(f'  <line x1="{_tx(22.85):.1f}" y1="285" x2="{_tx(22.85):.1f}" y2="{_ty(75.0) + 4.5:.1f}" stroke="{t["sky"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    lines.extend(
        _callout_card(
            454, 285, 142, 34, "Tactical check: H>3 @ 75k", "Safe -> continues to 88k",
            fill=t["sky_soft"], stroke=t["sky_border"], c1=t["sky"], c2=t["text_sec"], s1=9.1, s2=8.9,
        )
    )

    # Baton 2 tactical slope lookahead trigger + 92.0k peak + pack tail callout
    lines.append(f'  <line x1="626" y1="252" x2="{_tx(26) + 4:.1f}" y2="{_ty(relay_k) + 2:.1f}" stroke="{t["emerald"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    lines.extend(
        _callout_card(
            626, 244, 168, 34, f"Tactical: H<=3 @ 88k -> {relay_k:.1f}k", "Pack +1 turn (in M=12k)",
            fill=t["card"], stroke=t["emerald_border"], c1=t["amber"], c2=t["emerald"], s1=9.1, s2=8.9,
        )
    )

    # Baton 3 terminal gate natural finish callout (generous clearance below Baton 3 slope)
    lines.append(f'  <line x1="866" y1="308" x2="{_tx(40) - 2:.1f}" y2="{_ty(64.0) + 7:.1f}" stroke="{t["emerald"]}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    lines.extend(
        _callout_card(
            786, 308, 96, 32, "Terminal gate", "64k \u00b7 done",
            fill=t["emerald_soft"], stroke=t["emerald_border"], c1=t["emerald"], c2=t["text_sec"], s1=9.3, s2=9.0,
        )
    )

    # Baton labels (strictly inside blue work spans) + explicit 3.2k Resume cost pill along clean floor
    lines.extend("  " + ln for ln in pill(138, 337, 60, 19, "Baton 1", fill=t["sky_soft"], stroke=t["sky_border"], text_fill=t["sky"], size=9.8, weight=700, rx=9.5))
    lines.append(f'  <line x1="332" y1="348" x2="{_tx(11) + 4:.1f}" y2="{_ty(3.2) - 1:.1f}" stroke="{t["emerald"]}" stroke-width="1.3" stroke-dasharray="3,2"/>')
    lines.extend("  " + ln for ln in pill(332, 338, 182, 19, "Resume: 3.2k (snapshot + --focus)", fill=t["emerald_soft"], stroke=t["emerald_border"], text_fill=t["emerald"], size=8.8, weight=700, rx=9.5))
    lines.extend("  " + ln for ln in pill(519, 337, 54, 19, "Baton 2", fill=t["sky_soft"], stroke=t["sky_border"], text_fill=t["sky"], size=9.8, weight=700, rx=9.5))
    lines.extend("  " + ln for ln in pill(716, 337, 58, 19, "Baton 3", fill=t["sky_soft"], stroke=t["sky_border"], text_fill=t["sky"], size=9.8, weight=700, rx=9.5))

    # Bottom Area Cost Ledger strip
    lines.append(f'  <rect x="28" y="414" width="864" height="48" rx="8" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.1"/>')
    lines.append(f'  <line x1="322" y1="422" x2="322" y2="454" stroke="{t["border"]}" stroke-width="1"/>')
    lines.append(f'  <line x1="628" y1="422" x2="628" y2="454" stroke="{t["border"]}" stroke-width="1"/>')
    lines.append("  " + text_el(42, 432, "Area Cost Ledger (Shaded = Billed Context)", fill=t["text"], size=9.8, weight=700))
    lines.append("  " + text_el(42, 450, f"Relay {relay_billed_k:.1f}k vs. Compact {compact_billed_k:.1f}k (-{billed_save_pct:.1f}%)", fill=t["sky"], size=9.6, weight=700))
    lines.append("  " + text_el(336, 432, "Explicit Handoff Overhead (Paid Twice)", fill=t["text"], size=9.8, weight=700))
    lines.append("  " + text_el(336, 450, "2x (Pack +1 turn, <=4 KiB) + 2x 3.2k Resume", fill=t["emerald"], size=9.6, weight=700))
    lines.append("  " + text_el(642, 432, "Clean-Window Guarantee", fill=t["text"], size=9.8, weight=700))
    lines.append("  " + text_el(642, 450, f"0 comp. \u00b7 100% SHA-256 \u00b7 {reread_b} B re-read", fill=t["emerald"], size=9.6, weight=700))

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
