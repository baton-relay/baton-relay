#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Horizontal zero-axis optimization bounds dumbbell chart (EN + ZH, light + dark)."""

from __future__ import annotations

from typing import Any

from _fig_i18n_zh import OPT_BOUNDS_ZH
from _fig_theme import THEMES, svg_open, text_el

_EN = {
    "aria": "Best-Case vs Worst-Case Optimization Bounds across 36 Live Paired Seeds",
    "title": "Best-Case vs. Worst-Case Optimization Bounds (T2 Relay vs. Baseline, 36 Paired Seeds)",
    "subtitle": "All 5 headline metrics across P2/P3A/P3B + Desktop: green (<0%) = T2 gain, amber (>0%) = local inversion; 36/36 seeds 0 compactions",
    "zone_better": "< 0% Better (T2 Gain)",
    "zone_worse": "> 0% Inversion (dsh only)",
    "hdr_metric": "Metric & Paired Win Rate",
    "hdr_best": "Best Gain",
    "hdr_wmean": "Worst Mean (C / D)",
    "hdr_wseed": "Worst Seed",
    "leg_best_alt": "Best (vs Cont./Desk.)",
    "leg_best_auto": "Best (vs Auto)",
    "leg_cdx_wm": "Codex Worst Mean",
    "leg_dsh_wm": "dsh Worst Mean",
    "leg_wseed": "Worst Seed (dsh)",
    "rows": {
        "peak": ("Peak Context", "34/36 win · Codex 18/18"),
        "uncached": ("Uncached Input", "36/36 win · 100%"),
        "billed": ("Raw Billed Input", "30/36 win · Codex 18/18"),
        "eff10": ("Eff. API Cost (@0.10x)", "34/36 win · Codex 18/18"),
        "wall": ("Wall-Clock Time", "21/36 faster · Codex 16/18"),
    },
    "foot_1": "Failure floor: 36/36 seeds 0 compactions, averting 2/2 Codex C=64k C0 timeouts (>900s, 39 comp.); offline worst relay still -43.4% vs best native_compact.",
    "foot_2": "*dsh P2 cache s27 wall-clock +172.0% (hop cold-start outlier, shown clipped right); same seed still cuts uncached -23.9%. Source: live_summary_v1.json.",
}


def _eff10(entry: dict[str, Any]) -> float:
    return float(entry["uncached"]) + 0.10 * (float(entry["billed"]) - float(entry["uncached"]))


def _pct(new_v: float, base_v: float) -> float:
    return round((new_v / base_v - 1.0) * 100.0, 1)


def _fmt_pct(v: float) -> str:
    return f"{v:+.1f}%"


def _extract_rows(live: dict[str, Any]) -> list[dict[str, Any]]:
    p3b = live["p3b"]
    dp = live["desktop_parity"]
    wc = live["worst_case_vs_auto"]
    mc = wc["worst_mean_cells"]
    ex = wc["extreme_single_seeds"]

    cdx_q50_t2 = p3b["codex"]["baton_t2"]["50000"]
    cdx_q50_auto = p3b["codex"]["host_auto"]["50000"]
    cdx_q160_t2 = p3b["codex"]["baton_t2"]["160000"]
    cdx_q160_auto = p3b["codex"]["host_auto"]["160000"]
    cdx_cont = p3b["codex"]["continuous"]
    dsh_q50_t2 = p3b["dsh"]["baton_t2"]["50000"]
    dsh_q50_auto = p3b["dsh"]["host_auto"]["50000"]
    dsh_desk = dp["dsh_desktop"]["task_window"]
    cdx_q120_t2 = p3b["codex"]["baton_t2"]["120000"]

    return [
        {
            "key": "peak",
            "best_alt": _pct(cdx_q50_t2["peak"], cdx_cont["peak"]),
            "best_auto": _pct(cdx_q50_t2["peak"], cdx_q50_auto["peak"]),
            "cdx_wm": _pct(cdx_q160_t2["peak"], cdx_q160_auto["peak"]),
            "dsh_wm": _pct(dsh_q50_t2["peak"], dsh_q50_auto["peak"]),
            "wseed": float(ex["dsh_worst_peak_seed"]["delta_pct"]["peak"]),
            "best_col": _fmt_pct(_pct(cdx_q50_t2["peak"], cdx_cont["peak"])),
        },
        {
            "key": "uncached",
            "best_alt": None,
            "best_auto": _pct(cdx_q50_t2["uncached"], cdx_q50_auto["uncached"]),
            "cdx_wm": _pct(cdx_q160_t2["uncached"], cdx_q160_auto["uncached"]),
            "dsh_wm": float(mc["dsh_worst_latency_mean_cell"]["delta_pct"]["uncached"]),
            "wseed": float(ex["dsh_worst_uncached_seed"]["delta_pct"]["uncached"]),
            "best_col": _fmt_pct(_pct(cdx_q50_t2["uncached"], cdx_q50_auto["uncached"])),
        },
        {
            "key": "billed",
            "best_alt": _pct(cdx_q120_t2["billed"], dsh_desk["billed"]),
            "best_auto": _pct(cdx_q50_t2["billed"], cdx_q50_auto["billed"]),
            "cdx_wm": float(mc["codex_worst_mean_cell"]["delta_pct"]["billed"]),
            "dsh_wm": float(mc["dsh_worst_billed_mean_cell"]["delta_pct"]["billed"]),
            "wseed": float(ex["dsh_worst_billed_seed"]["delta_pct"]["billed"]),
            "best_col": _fmt_pct(_pct(cdx_q120_t2["billed"], dsh_desk["billed"])),
        },
        {
            "key": "eff10",
            "best_alt": None,
            "best_auto": _pct(_eff10(cdx_q50_t2), _eff10(cdx_q50_auto)),
            "cdx_wm": _pct(_eff10(cdx_q160_t2), _eff10(cdx_q160_auto)),
            "dsh_wm": float(mc["dsh_worst_billed_mean_cell"]["delta_pct"]["eff10"]),
            "wseed": float(ex["dsh_worst_billed_seed"]["delta_pct"]["eff10"]),
            "best_col": _fmt_pct(_pct(_eff10(cdx_q50_t2), _eff10(cdx_q50_auto))),
        },
        {
            "key": "wall",
            "best_alt": None,
            "best_auto": _pct(cdx_q50_t2["elapsed_s"], cdx_q50_auto["elapsed_s"]),
            "cdx_wm": float(mc["codex_worst_mean_cell"]["delta_pct"]["elapsed_s"]),
            "dsh_wm": float(mc["dsh_worst_latency_mean_cell"]["delta_pct"]["elapsed_s"]),
            "wseed": float(ex["dsh_worst_latency_seed"]["delta_pct"]["elapsed_s"]),
            "best_col": _fmt_pct(_pct(cdx_q50_t2["elapsed_s"], cdx_q50_auto["elapsed_s"])),
        },
    ]


def _diamond(cx: float, cy: float, r: float, *, fill: str, stroke: str, sw: float = 1.4) -> str:
    pts = f"{cx:.1f},{cy - r:.1f} {cx + r:.1f},{cy:.1f} {cx:.1f},{cy + r:.1f} {cx - r:.1f},{cy:.1f}"
    return f'  <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw:g}"/>'


def render_optimization_bounds(theme_name: str, live: dict[str, Any], lang: str = "en") -> str:
    is_zh = lang == "zh"
    tr = OPT_BOUNDS_ZH if is_zh else _EN
    t = dict(THEMES[theme_name])
    t["amber_text"] = "#B45309" if theme_name == "light" else t["amber"]
    w, h = 920, 316
    rows = _extract_rows(live)

    # Axis geometry: -90% .. +80% over x=188..596 (width 408px, 2.4px per %)
    ax_x0, ax_w = 188.0, 408.0
    v_min, v_max = -90.0, 80.0

    def sx(val: float) -> float:
        clamped = max(v_min, min(v_max, val))
        return ax_x0 + (clamped - v_min) / (v_max - v_min) * ax_w

    x_zero = sx(0.0)
    y_top, y_bot = 104.0, 254.0

    lines: list[str] = [
        svg_open(w, h, tr["aria"]),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(22, 28, tr["title"], fill=t["text"], size=14.8 if is_zh else 14.6, weight=700, zh=is_zh),
        "  " + text_el(22, 46, tr["subtitle"], fill=t["text_sec"], size=9.8 if is_zh else 9.7, zh=is_zh),
    ]

    # Top compact legend row (y=64)
    leg_xs = (22, 178, 330, 476, 614) if is_zh else (22, 186, 312, 464, 606)
    # 1. Best vs Cont/Desk (hollow emerald diamond)
    lines.append(_diamond(leg_xs[0] + 5, 64, 4.4, fill=t["canvas"], stroke=t["emerald"], sw=1.6))
    lines.append("  " + text_el(leg_xs[0] + 14, 68, tr["leg_best_alt"], fill=t["text_sec"], size=9.2, weight=600, zh=is_zh))
    # 2. Best vs Auto (solid emerald circle)
    lines.append(f'  <circle cx="{leg_xs[1] + 5}" cy="64" r="4.2" fill="{t["emerald"]}"/>')
    lines.append("  " + text_el(leg_xs[1] + 14, 68, tr["leg_best_auto"], fill=t["text_sec"], size=9.2, weight=600, zh=is_zh))
    # 3. Codex Worst Mean (solid sky circle)
    lines.append(f'  <circle cx="{leg_xs[2] + 5}" cy="64" r="4.2" fill="{t["sky"]}"/>')
    lines.append("  " + text_el(leg_xs[2] + 14, 68, tr["leg_cdx_wm"], fill=t["text_sec"], size=9.2, weight=600, zh=is_zh))
    # 4. dsh Worst Mean (amber diamond)
    lines.append(_diamond(leg_xs[3] + 5, 64, 4.4, fill=t["amber"], stroke=t["canvas"], sw=1.0))
    lines.append("  " + text_el(leg_xs[3] + 14, 68, tr["leg_dsh_wm"], fill=t["text_sec"], size=9.2, weight=600, zh=is_zh))
    # 5. Worst Seed (rose circle)
    lines.append(f'  <circle cx="{leg_xs[4] + 5}" cy="64" r="4.0" fill="{t["rose"]}"/>')
    lines.append("  " + text_el(leg_xs[4] + 14, 68, tr["leg_wseed"], fill=t["text_sec"], size=9.2, weight=600, zh=is_zh))

    # Main plot background zones (<0% emerald tint, >0% amber tint)
    lines.extend([
        f'  <rect x="{ax_x0:g}" y="{y_top:g}" width="{x_zero - ax_x0:.1f}" height="{y_bot - y_top:g}" fill="{t["emerald_fill"]}" opacity="0.06"/>',
        f'  <rect x="{x_zero:.1f}" y="{y_top:g}" width="{ax_x0 + ax_w - x_zero:.1f}" height="{y_bot - y_top:g}" fill="{t["amber_fill"]}" opacity="0.07"/>',
        f'  <rect x="22" y="{y_top:g}" width="876" height="{y_bot - y_top:g}" rx="6" fill="none" stroke="{t["border_subtle"]}" stroke-width="1"/>',
    ])

    # Column headers above plot (y=94)
    lines.extend([
        "  " + text_el(26, 94, tr["hdr_metric"], fill=t["text_muted"], size=8.8, weight=700, zh=is_zh),
        "  " + text_el((ax_x0 + x_zero) / 2.0, 94, tr["zone_better"], fill=t["emerald"], size=8.6, weight=700, anchor="middle", zh=is_zh),
        "  " + text_el((x_zero + ax_x0 + ax_w) / 2.0, 94, tr["zone_worse"], fill=t["amber_text"], size=8.6, weight=700, anchor="middle", zh=is_zh),
        "  " + text_el(660, 94, tr["hdr_best"], fill=t["emerald"], size=8.8, weight=700, anchor="end", zh=is_zh),
        "  " + text_el(796, 94, tr["hdr_wmean"], fill=t["text_muted"], size=8.8, weight=700, anchor="end", zh=is_zh),
        "  " + text_el(892, 94, tr["hdr_wseed"], fill=t["text_muted"], size=8.8, weight=700, anchor="end", zh=is_zh),
    ])

    # Vertical grid lines and bottom ticks
    for tick in (-80, -60, -40, -20, 0, 20, 40, 60, 80):
        tx = sx(float(tick))
        if tick == 0:
            lines.append(f'  <line x1="{tx:.1f}" y1="{y_top:g}" x2="{tx:.1f}" y2="{y_bot:g}" stroke="{t["text_sec"]}" stroke-width="1.5" stroke-dasharray="4,3"/>')
        else:
            lines.append(f'  <line x1="{tx:.1f}" y1="{y_top:g}" x2="{tx:.1f}" y2="{y_bot:g}" stroke="{t["grid"]}" stroke-width="1"/>')
        tlbl = "0%" if tick == 0 else f"{tick:+d}%"
        lines.append("  " + text_el(tx, y_bot + 13, tlbl, fill=t["text"] if tick == 0 else t["text_muted"], size=8.2, weight=700 if tick == 0 else 400, anchor="middle", mono=True))

    # Right table column divider
    lines.append(f'  <line x1="604" y1="{y_top:g}" x2="604" y2="{y_bot:g}" stroke="{t["border_subtle"]}" stroke-width="1"/>')

    # Render 5 rows
    row_h = 30.0
    for idx, row in enumerate(rows):
        cy = y_top + 15.0 + idx * row_h
        if idx > 0:
            sep_y = y_top + idx * row_h
            lines.append(f'  <line x1="22" y1="{sep_y:.1f}" x2="898" y2="{sep_y:.1f}" stroke="{t["border_subtle"]}" stroke-width="0.9"/>')
        if idx % 2 == 1:
            lines.append(f'  <rect x="23" y="{y_top + idx * row_h + 0.5:.1f}" width="164" height="{row_h - 1:.1f}" fill="{t["card"]}" opacity="0.65"/>')
            lines.append(f'  <rect x="605" y="{y_top + idx * row_h + 0.5:.1f}" width="292" height="{row_h - 1:.1f}" fill="{t["card"]}" opacity="0.65"/>')

        lbl_main, lbl_sub = tr["rows"][row["key"]]
        lines.append("  " + text_el(28, cy - 1.0, lbl_main, fill=t["text"], size=9.5 if is_zh else 9.4, weight=700, zh=is_zh))
        lines.append("  " + text_el(28, cy + 10.5, lbl_sub, fill=t["text_muted"], size=7.9, zh=is_zh))

        x_ba = sx(row["best_auto"])
        x_cm = sx(row["cdx_wm"])
        x_dm = sx(row["dsh_wm"])
        clipped_ws = row["wseed"] > v_max
        x_ws = sx(row["wseed"])

        # Extension from best_alt (if present) to best_auto
        if row["best_alt"] is not None:
            x_alt = sx(row["best_alt"])
            lines.append(f'  <line x1="{x_alt:.1f}" y1="{cy:.1f}" x2="{x_ba:.1f}" y2="{cy:.1f}" stroke="{t["emerald"]}" stroke-width="2.0" stroke-dasharray="3,2"/>')

        # Solid Codex gain band: best_auto -> cdx_wm
        lines.append(f'  <line x1="{x_ba:.1f}" y1="{cy:.1f}" x2="{x_cm:.1f}" y2="{cy:.1f}" stroke="{t["sky"]}" stroke-width="4.2" stroke-linecap="round" opacity="0.85"/>')

        # Connector from cdx_wm -> dsh_wm -> wseed
        span_end = x_ws - 4.0 if clipped_ws else x_ws
        lines.append(f'  <line x1="{x_cm:.1f}" y1="{cy:.1f}" x2="{span_end:.1f}" y2="{cy:.1f}" stroke="{t["amber"] if row["wseed"] > 0 else t["emerald"]}" stroke-width="1.8" stroke-dasharray="3,2"/>')

        # Markers
        if row["best_alt"] is not None:
            lines.append(_diamond(sx(row["best_alt"]), cy, 4.5, fill=t["canvas"], stroke=t["emerald"], sw=1.7))
        lines.append(f'  <circle cx="{x_ba:.1f}" cy="{cy:.1f}" r="4.4" fill="{t["emerald"]}" stroke="{t["canvas"]}" stroke-width="1.2"/>')
        lines.append(f'  <circle cx="{x_cm:.1f}" cy="{cy:.1f}" r="4.4" fill="{t["sky"]}" stroke="{t["canvas"]}" stroke-width="1.2"/>')
        lines.append(_diamond(x_dm, cy, 4.6, fill=t["amber"], stroke=t["canvas"], sw=1.1))

        if clipped_ws:
            # Right-edge arrow marker for outlier (+172.0%*)
            ax = ax_x0 + ax_w - 2.0
            lines.append(f'  <polygon points="{ax:.1f},{cy:.1f} {ax - 7.5:.1f},{cy - 4.2:.1f} {ax - 7.5:.1f},{cy + 4.2:.1f}" fill="{t["rose"]}"/>')
        else:
            ws_col = t["rose"] if row["wseed"] > 0 else t["emerald"]
            lines.append(f'  <circle cx="{x_ws:.1f}" cy="{cy:.1f}" r="4.0" fill="{ws_col}" stroke="{t["canvas"]}" stroke-width="1.1"/>')

        # Right numeric ledger columns (guaranteed zero overlap)
        wm_str = f"{_fmt_pct(row['cdx_wm'])} / {_fmt_pct(row['dsh_wm'])}"
        ws_str = f"{_fmt_pct(row['wseed'])}*" if clipped_ws else _fmt_pct(row["wseed"])
        ws_txt_col = t["rose"] if row["wseed"] > 0 else t["emerald"]
        wm_txt_col = t["amber_text"] if row["dsh_wm"] > 0 else t["emerald"]
        lines.append("  " + text_el(660, cy + 3.5, row["best_col"], fill=t["emerald"], size=8.9, weight=700, anchor="end", mono=True))
        lines.append("  " + text_el(796, cy + 3.5, wm_str, fill=wm_txt_col, size=8.6, weight=600, anchor="end", mono=True))
        lines.append("  " + text_el(892, cy + 3.5, ws_str, fill=ws_txt_col, size=8.9, weight=700, anchor="end", mono=True))

    # Footer notes
    lines.extend([
        "  " + text_el(22, 286, tr["foot_1"], fill=t["text_sec"], size=8.6 if is_zh else 8.4, zh=is_zh),
        "  " + text_el(22, 302, tr["foot_2"], fill=t["text_muted"], size=8.5 if is_zh else 8.3, zh=is_zh),
        "</svg>",
    ])
    return "\n".join(lines) + "\n"
