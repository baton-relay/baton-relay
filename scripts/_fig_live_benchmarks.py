#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Three-panel live benchmark SVG renderer grounded in live_summary_v1.json."""

from __future__ import annotations

from typing import Any

from _fig_live_panels import render_panel_a, render_panel_b
from _fig_theme import THEMES, svg_open, text_el


def _render_panel_c(t: dict[str, str], live: dict[str, Any]) -> list[str]:
    px = 640
    p3b = live["p3b"]
    dp = live["desktop_parity"]
    cdx = dp["codex_desktop"]
    dshd = dp["dsh_desktop"]
    out = [
        f'  <rect x="{px}" y="68" width="296" height="466" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
        "  " + text_el(px + 14, 91, "C. Desktop Parity & Prefix Tax", fill=t["text"], size=12.6, weight=700),
        f'  <line x1="{px + 12}" y1="101" x2="{px + 284}" y2="101" stroke="{t["border_subtle"]}" stroke-width="1"/>',
        "  " + text_el(px + 14, 117, "Billed Input (M tok) · journal-migration (5/5 pass)", fill=t["text_sec"], size=10.2),
    ]
    max_m = 30.5
    bar_w = 268.0
    groups = [
        (
            "Codex (CLI vs. OpenAI.Codex 475k)",
            138,
            [
                ("CLI baton T2 (Q=120k)", p3b["codex"]["baton_t2"]["120000"]["billed"] / 1e6, f"{p3b['codex']['baton_t2']['120000']['billed']/1e6:.2f}M (89.6k pk)", t["emerald"]),
                ("CLI continuous (400k)", p3b["codex"]["continuous"]["billed"] / 1e6, f"{p3b['codex']['continuous']['billed']/1e6:.2f}M (237k pk)", t["slate"]),
                ("Desktop Task (54 steps)", cdx["task_window"]["billed"] / 1e6, f"{cdx['task_window']['billed']/1e6:.2f}M (4.11x T2)", t["amber"]),
                ("Desktop Full (63 steps)", cdx["full_session"]["billed"] / 1e6, f"{cdx['full_session']['billed']/1e6:.2f}M (+2.25M)", t["rose"]),
            ],
        ),
        (
            "DeepSeek (CLI vs. dsh-desktop 1M)",
            298,
            [
                ("CLI baton T2 (Q=160k)", p3b["dsh"]["baton_t2"]["160000"]["billed"] / 1e6, f"{p3b['dsh']['baton_t2']['160000']['billed']/1e6:.2f}M (128k pk)", t["emerald"]),
                ("CLI continuous (400k)", p3b["dsh"]["continuous"]["billed"] / 1e6, f"{p3b['dsh']['continuous']['billed']/1e6:.2f}M (271k pk)", t["slate"]),
                ("Desktop Task (60 steps)", dshd["task_window"]["billed"] / 1e6, f"{dshd['task_window']['billed']/1e6:.2f}M (2.64x T2)", t["amber"]),
                ("Desktop Full (130 steps)", dshd["full_session"]["billed"] / 1e6, f"{dshd['full_session']['billed']/1e6:.2f}M (+20.9M)", t["rose"]),
            ],
        ),
    ]
    for gtitle, y0, rows in groups:
        out.append("  " + text_el(px + 14, y0, gtitle, fill=t["text"], size=10.8, weight=700))
        ry = y0 + 18
        for lbl, val_m, val_str, col in rows:
            bw = max(5.0, (val_m / max_m) * bar_w)
            out.append("  " + text_el(px + 14, ry, lbl, fill=t["text_sec"], size=9.6, weight=600 if "T2" in lbl else 400))
            out.append("  " + text_el(px + 282, ry, val_str, fill=col if "T2" in lbl or "Full" in lbl else t["text"], size=9.6, weight=700, anchor="end", mono=True))
            out.append(f'  <rect x="{px + 14}" y="{ry + 4}" width="{bar_w:g}" height="10" rx="2.5" fill="{t["track"]}"/>')
            out.append(f'  <rect x="{px + 14}" y="{ry + 4}" width="{bw:.1f}" height="10" rx="2.5" fill="{col}"/>')
            ry += 34

    out.extend([
        f'  <rect x="{px + 14}" y="460" width="268" height="62" rx="8" fill="{t["rose_soft"]}" stroke="{t["rose_border"]}" stroke-width="1.2"/>',
        "  " + text_el(px + 24, 478, "Quadratic Prefix Tax at High Waterline", fill=t["rose"], size=11, weight=700),
        "  " + text_el(px + 24, 496, "Task savings: 2.02x-4.11x vs. Desktop", fill=t["text"], size=10.0, weight=600),
        "  " + text_el(px + 24, 513, "96-97% cache hit still bills 7-9M (+20.9M tail)", fill=t["text_sec"], size=10.0),
    ])
    return out


def render_live_benchmarks(theme_name: str, live: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 960, 580
    coh = live["cli_cohort"]
    sha_short = live["desktop_parity"]["routes_sha256"][:8]
    lines: list[str] = [
        svg_open(w, h, "Live Multi-Engine Agent Benchmarks"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(24, 31, "Live Multi-Engine Agent Benchmarks (Codex & DeepSeek CLI / Desktop)", fill=t["text"], size=16.0, weight=700),
        "  " + text_el(
            24,
            50,
            f"{coh['unique_trials']} unique live CLI trials ({coh['passed_trials']}/{coh['unique_trials']} 5/5 held-out pass; 2 expected C0 timeouts @ 64k) + 2 Desktop parity runs",
            fill=t["text_sec"],
            size=11.0,
        ),
    ]
    lines.extend(render_panel_a(t, live["p3a"]))
    lines.extend(render_panel_b(t, live["p3b"]))
    lines.extend(_render_panel_c(t, live))
    lines.append("  " + text_el(w / 2, 553, "Verified externally by 5 held-out tests + test_frozen_public_files (0 frozen regressions, 0 missing telemetry fields)", fill=t["text_muted"], size=10.0, anchor="middle"))
    lines.append("  " + text_el(w / 2, 569, f"Source: bench/results/live_summary_v1.json · Desktop parity matches CLI continuous peak <3% & routes SHA-256 ({sha_short}...)", fill=t["text_muted"], size=10.0, anchor="middle", mono=True))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
