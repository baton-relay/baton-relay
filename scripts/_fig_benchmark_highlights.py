#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""2x2 data-driven benchmark highlights infographic (EN + ZH, light + dark)."""

from __future__ import annotations

from typing import Any

from _fig_i18n_zh import BENCH_HIGHLIGHTS_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_EN = {
    "aria": "Headline Benchmark Highlights across 4 Cohorts",
    "title": "Headline Benchmark Highlights: Cross-Ecosystem, Live CLI, Synthetic SWE & Latency",
    "subtitle": "Four verified cohorts: 4 AI families (6 clients), 108 live CLI trials, 252 synthetic SWE trials, and latency/wall-clock checks",
    "c1_title": "4 AI Families / 6 Clients",
    "c1_pill": "5/5 pass · same SHA",
    "c1_sub": "journal-migration: DeepSeek, OpenAI, Anthropic*, Google vs Codex/DSH T2",
    "c1_r1_lbl": "Peak Context",
    "c1_r1_val": "-27.9%..-66.2% (89.6k vs 124-265k)",
    "c1_r2_lbl": "Billed Input",
    "c1_r2_val": "-19.9%..-80.6% (1.70M vs 2.12-8.78M)",
    "c1_note": "Trade-off: truncation only delays growth; *Claude Desktop Code = unassisted baseline",
    "c2_title": "108 Live CLI Trials",
    "c2_pill": "106/108 · 0 comp.",
    "c2_sub": "P2/P3A/P3B (Codex + dsh): 0 reg.; 2 expected Codex C=64k C0 timeouts",
    "c2_r1_lbl": "Peak vs Cont.",
    "c2_r1_val": "-52.6%..-75.6% (36/36 paired 0 comp.)",
    "c2_r2_lbl": "Billed vs Cont.",
    "c2_r2_val": "-31.2%..-60.8% (dsh uncached -25..-66%)",
    "c2_note": "Trade-off: Codex knee Q=120k (249.9s); dsh uncached -24.7%..-65.5%",
    "c3_title": "252 Synthetic SWE Trials",
    "c3_pill": "3x12 offline replay",
    "c3_sub": "summary_v1.json: cache-refactor, journal-migration, build-log-triage",
    "c3_r1_lbl": "Pass Rate",
    "c3_r1_val": "100% (36/36) vs 33.3% native_compact",
    "c3_r2_lbl": "--focus Re-Read",
    "c3_r2_val": "614 B vs 75.4 KiB (-99.2% re-read)",
    "c3_note": "Scope: programmed legacy-120k trajectory (bench/harness.py --mode replay)",
    "c4_title": "Resume Latency & Wall-Clock",
    "c4_pill": "21/36 speed wins",
    "c4_sub": "3 CLI tiers (Win Py 3.12.10) + 36 live paired wall-clock checks",
    "c4_r1_lbl": "In-Process",
    "c4_r1_val": "148.6 / 160.2 ms (p50/p95)",
    "c4_r2_lbl": "Cold baton.py",
    "c4_r2_val": "275.0 / 306.9 ms (p50/p95)",
    "c4_r3_lbl": "Cold baton.pyz",
    "c4_r3_val": "302.8 / 381.2 ms (p50/p95)",
    "c4_note": "Caveat: never <80 ms cold CLI; Codex 16/18 faster, dsh 5/18 (hop cold-start)",
}


def _card_shell(
    x: float,
    y: float,
    w: float,
    h: float,
    accent: str,
    title: str,
    badge: str,
    sub: str,
    note: str,
    t: dict[str, str],
    tone_soft: str,
    tone_border: str,
    tone_text: str,
    is_zh: bool,
) -> list[str]:
    pw = 114 if is_zh else 120
    lines = [
        f'  <rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="8" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1"/>',
        f'  <rect x="{x + 1:g}" y="{y + 8:g}" width="3.5" height="{h - 16:g}" rx="1.75" fill="{accent}"/>',
        "  " + text_el(x + 13, y + 20, title, fill=t["text"], size=11.0 if is_zh else 10.9, weight=700, zh=is_zh),
    ]
    for el in pill(
        x + w - pw - 10,
        y + 7,
        pw,
        17,
        badge,
        fill=tone_soft,
        stroke=tone_border,
        text_fill=tone_text,
        size=8.2 if is_zh else 8.1,
        weight=700,
        mono=not is_zh,
        zh=is_zh,
        rx=8.5,
    ):
        lines.append("  " + el)
    lines.append("  " + text_el(x + 13, y + 34, sub, fill=t["text_muted"], size=8.1 if is_zh else 8.0, zh=is_zh))
    lines.append(
        f'  <rect x="{x + 11:g}" y="{y + h - 22:g}" width="{w - 22:g}" height="16.5" rx="4" '
        f'fill="{t["canvas"]}" stroke="{t["border_subtle"]}" stroke-width="0.8"/>'
    )
    lines.append(
        "  "
        + text_el(
            x + 17,
            y + h - 10.7,
            note,
            fill=t["amber_text"],
            size=7.9 if is_zh else 7.7,
            weight=600,
            zh=is_zh,
        )
    )
    return lines


def _paired_bar_row(
    x: float,
    y: float,
    lbl: str,
    val: str,
    base_frac: float,
    t2_frac: float,
    *,
    base_col: str,
    t2_col: str,
    t: dict[str, str],
    is_zh: bool,
) -> list[str]:
    bx = x + 98
    bw = 110.0
    vx = x + 216
    b1 = max(4.0, bw * base_frac)
    b2 = max(3.0, bw * t2_frac)
    return [
        "  " + text_el(x + 13, y + 11, lbl, fill=t["text_sec"], size=8.6 if is_zh else 8.4, weight=600, zh=is_zh),
        f'  <rect x="{bx:g}" y="{y + 1:g}" width="{bw:g}" height="5.5" rx="2.5" fill="{t["track"]}"/>',
        f'  <rect x="{bx:g}" y="{y + 1:g}" width="{b1:.1f}" height="5.5" rx="2.5" fill="{base_col}" opacity="0.72"/>',
        f'  <rect x="{bx:g}" y="{y + 8.5:g}" width="{bw:g}" height="5.5" rx="2.5" fill="{t["track"]}"/>',
        f'  <rect x="{bx:g}" y="{y + 8.5:g}" width="{b2:.1f}" height="5.5" rx="2.5" fill="{t2_col}"/>',
        "  " + text_el(vx, y + 11, val, fill=t["text"], size=8.1 if is_zh else 8.0, weight=700, mono=not is_zh, zh=is_zh),
    ]


def _latency_row(
    x: float,
    y: float,
    lbl: str,
    val: str,
    p50_ms: float,
    p95_ms: float,
    col: str,
    t: dict[str, str],
    is_zh: bool,
) -> list[str]:
    bx = x + 92
    bw = 134.0
    vx = x + 234
    max_ms = 400.0
    w50 = max(4.0, min(bw, bw * (p50_ms / max_ms)))
    w95 = max(w50, min(bw, bw * (p95_ms / max_ms)))
    return [
        "  " + text_el(x + 13, y + 8.8, lbl, fill=t["text_sec"], size=8.1 if is_zh else 8.0, weight=600, zh=is_zh),
        f'  <rect x="{bx:g}" y="{y + 1.8:g}" width="{bw:g}" height="8" rx="3" fill="{t["track"]}"/>',
        f'  <rect x="{bx:g}" y="{y + 1.8:g}" width="{w95:.1f}" height="8" rx="3" fill="{col}" opacity="0.32"/>',
        f'  <rect x="{bx:g}" y="{y + 1.8:g}" width="{w50:.1f}" height="8" rx="3" fill="{col}"/>',
        "  " + text_el(vx, y + 8.8, val, fill=t["text"], size=7.9 if is_zh else 7.8, weight=700, mono=not is_zh, zh=is_zh),
    ]


def _latency_axis_and_ref(x: float, y_top: float, y_axis: float, t: dict[str, str]) -> list[str]:
    bx = x + 92
    bw = 134.0
    max_ms = 400.0
    x80 = bx + bw * (80.0 / max_ms)
    x200 = bx + bw * (200.0 / max_ms)
    x400 = bx + bw
    return [
        f'  <line x1="{x80:.1f}" y1="{y_top:g}" x2="{x80:.1f}" y2="{y_axis + 2:g}" stroke="{t["canvas"]}" stroke-width="2.6" opacity="0.88"/>',
        f'  <line x1="{x80:.1f}" y1="{y_top:g}" x2="{x80:.1f}" y2="{y_axis + 2:g}" stroke="{t["rose"]}" stroke-width="1.35" stroke-dasharray="2.5,1.8"/>',
        f'  <line x1="{bx:g}" y1="{y_axis:g}" x2="{x400:g}" y2="{y_axis:g}" stroke="{t["border"]}" stroke-width="0.9"/>',
        f'  <line x1="{bx:g}" y1="{y_axis:g}" x2="{bx:g}" y2="{y_axis + 2.5:g}" stroke="{t["border"]}" stroke-width="0.9"/>',
        f'  <line x1="{x200:.1f}" y1="{y_axis:g}" x2="{x200:.1f}" y2="{y_axis + 2.5:g}" stroke="{t["border"]}" stroke-width="0.9"/>',
        f'  <line x1="{x400:g}" y1="{y_axis:g}" x2="{x400:g}" y2="{y_axis + 2.5:g}" stroke="{t["border"]}" stroke-width="0.9"/>',
        "  " + text_el(bx, y_axis + 10.2, "0", fill=t["text_muted"], size=7.1, mono=True),
        "  " + text_el(x80, y_axis + 10.2, "80ms", fill=t["rose"], size=7.2, weight=700, anchor="middle", mono=True),
        "  " + text_el(x200, y_axis + 10.2, "200", fill=t["text_muted"], size=7.1, anchor="middle", mono=True),
        "  " + text_el(x400, y_axis + 10.2, "400ms", fill=t["text_muted"], size=7.1, anchor="end", mono=True),
    ]


def render_benchmark_highlights(
    theme_name: str,
    summary: dict[str, Any] | None = None,
    live: dict[str, Any] | None = None,
    lang: str = "en",
) -> str:
    """Render deterministic 2x2 benchmark highlights infographic (920x320)."""
    _ = (summary, live)
    is_zh = lang == "zh"
    tr = BENCH_HIGHLIGHTS_ZH if is_zh else _EN
    t = dict(THEMES[theme_name])
    t["amber_text"] = "#B45309" if theme_name == "light" else t["amber"]
    w, h = 920, 320

    lines: list[str] = [
        svg_open(w, h, tr["aria"]),
        f'  <rect x="1.5" y="1.5" width="{w - 3}" height="{h - 3}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.6"/>',
        "  " + text_el(20, 26, tr["title"], fill=t["text"], size=14.4 if is_zh else 14.2, weight=700, zh=is_zh),
        "  " + text_el(20, 42, tr["subtitle"], fill=t["text_sec"], size=9.4 if is_zh else 9.3, zh=is_zh),
    ]

    cw, ch = 434.0, 122.0
    x1, x2 = 20.0, 466.0
    y1, y2 = 54.0, 186.0

    # Card 1: 4 AI Families / 6 Clients
    lines.extend(
        _card_shell(
            x1, y1, cw, ch, t["emerald"],
            tr["c1_title"], tr["c1_pill"], tr["c1_sub"], tr["c1_note"],
            t, t["emerald_soft"], t["emerald_border"], t["emerald"], is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x1, y1 + 45, tr["c1_r1_lbl"], tr["c1_r1_val"], 1.0, 89.6 / 265.4,
            base_col=t["rose"], t2_col=t["emerald"], t=t, is_zh=is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x1, y1 + 71, tr["c1_r2_lbl"], tr["c1_r2_val"], 1.0, 1.70 / 8.78,
            base_col=t["rose"], t2_col=t["emerald"], t=t, is_zh=is_zh,
        )
    )

    # Card 2: 108 Live CLI Trials
    lines.extend(
        _card_shell(
            x2, y1, cw, ch, t["sky"],
            tr["c2_title"], tr["c2_pill"], tr["c2_sub"], tr["c2_note"],
            t, t["sky_soft"], t["sky_border"], t["sky"], is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x2, y1 + 45, tr["c2_r1_lbl"], tr["c2_r1_val"], 1.0, 1.0 - 0.756,
            base_col=t["slate"], t2_col=t["sky"], t=t, is_zh=is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x2, y1 + 71, tr["c2_r2_lbl"], tr["c2_r2_val"], 1.0, 1.0 - 0.608,
            base_col=t["slate"], t2_col=t["sky"], t=t, is_zh=is_zh,
        )
    )

    # Card 3: 252 Synthetic SWE Trials
    lines.extend(
        _card_shell(
            x1, y2, cw, ch, t["emerald"],
            tr["c3_title"], tr["c3_pill"], tr["c3_sub"], tr["c3_note"],
            t, t["emerald_soft"], t["emerald_border"], t["emerald"], is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x1, y2 + 45, tr["c3_r1_lbl"], tr["c3_r1_val"], 0.333, 1.0,
            base_col=t["rose"], t2_col=t["emerald"], t=t, is_zh=is_zh,
        )
    )
    lines.extend(
        _paired_bar_row(
            x1, y2 + 71, tr["c3_r2_lbl"], tr["c3_r2_val"], 1.0, 0.008,
            base_col=t["rose"], t2_col=t["emerald"], t=t, is_zh=is_zh,
        )
    )

    # Card 4: Resume Latency & Wall-Clock
    lines.extend(
        _card_shell(
            x2, y2, cw, ch, t["amber"],
            tr["c4_title"], tr["c4_pill"], tr["c4_sub"], tr["c4_note"],
            t, t["amber_soft"], t["amber_border"], t["amber_text"], is_zh,
        )
    )
    lines.extend(
        _latency_row(x2, y2 + 41, tr["c4_r1_lbl"], tr["c4_r1_val"], 148.6, 160.2, t["emerald"], t, is_zh)
    )
    lines.extend(
        _latency_row(x2, y2 + 55, tr["c4_r2_lbl"], tr["c4_r2_val"], 275.0, 306.9, t["sky"], t, is_zh)
    )
    lines.extend(
        _latency_row(x2, y2 + 69, tr["c4_r3_lbl"], tr["c4_r3_val"], 302.8, 381.2, t["amber"], t, is_zh)
    )
    lines.extend(_latency_axis_and_ref(x2, y2 + 41.5, y2 + 83.5, t))

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
