#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Two-panel worst-case vs. auto-compaction SVG renderer grounded in live_summary_v1.json."""

from __future__ import annotations

import html
from typing import Any

from _fig_theme import FONT_MONO, THEMES, pill, svg_open, text_el


def _fmt_k(val: float) -> str:
    return f"{val / 1000.0:.1f}k"


def _fmt_m(val: float) -> str:
    return f"{val / 1e6:.2f}M"


def _fmt_pct(val: float) -> str:
    return f"{val:+.1f}%"


def _render_panel_a(t: dict[str, str], wc: dict[str, Any]) -> list[str]:
    px, py, pw, ph = 24, 66, 446, 462
    ps = wc["paired_live_seeds"]
    wr = ps["win_rates"]
    order = (
        "zero_compactions",
        "uncached_input",
        "effective_cost_10pct_cache",
        "peak_context",
        "effective_cost_25pct_cache",
        "raw_billed_input",
        "wall_clock_time",
    )
    out = [
        f'  <rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
        "  " + text_el(px + 14, py + 23, f"A. Paired Win Rates across {ps['total_pairs']} Live Seeds (T2 vs. Auto)", fill=t["text"], size=12.4, weight=700),
        f'  <line x1="{px + 12}" y1="{py + 33}" x2="{px + pw - 12}" y2="{py + 33}" stroke="{t["border_subtle"]}" stroke-width="1"/>',
        "  " + text_el(
            px + 14,
            py + 49,
            f"{ps['codex_pairs']} Codex + {ps['dsh_pairs']} dsh pairs (T2 < Auto; {ps['auto_timeout_t2_ok_pairs']} Codex 64k timeouts = T2 win)",
            fill=t["text_sec"],
            size=9.9,
        ),
    ]

    bar_x = px + 14
    bar_w = float(pw - 28)
    for idx, key in enumerate(order):
        item = wr[key]
        ry = py + 68 + idx * 45
        wins, tot = int(item["t2_wins"]), int(item["total"])
        pct = float(item["win_rate_pct"])
        cw, ct = int(item["codex_wins"]), int(item["codex_total"])
        dw, dt = int(item["dsh_wins"]), int(item["dsh_total"])
        bar_col = t["emerald"] if wins == tot else (t["sky"] if wins >= 30 else t["amber"])
        txt_col = t["amber_text"] if wins < 30 else bar_col
        bw = max(5.0, bar_w * (wins / tot))
        rtxt = f"{wins}/{tot} ({pct:.1f}%) · C:{cw}/{ct} D:{dw}/{dt}"
        out.append("  " + text_el(bar_x, ry, item["label"], fill=t["text"], size=10.3, weight=700))
        out.append("  " + text_el(bar_x + bar_w, ry, rtxt, fill=txt_col, size=9.8, weight=700, anchor="end", mono=True))
        out.append(f'  <rect x="{bar_x}" y="{ry + 5}" width="{bar_w:g}" height="9" rx="2.5" fill="{t["track"]}"/>')
        out.append(f'  <rect x="{bar_x}" y="{ry + 5}" width="{bw:.1f}" height="9" rx="2.5" fill="{bar_col}"/>')
        out.append("  " + text_el(bar_x, ry + 26, item["note"], fill=t["text_sec"], size=9.1))

    zc = wr["zero_compactions"]
    uc = wr["uncached_input"]
    ec10 = wr["effective_cost_10pct_cache"]
    pk = wr["peak_context"]
    rb = wr["raw_billed_input"]
    fy = py + ph - 74
    out.extend([
        f'  <rect x="{bar_x}" y="{fy}" width="{bar_w:g}" height="62" rx="8" fill="{t["emerald_soft"]}" stroke="{t["emerald_border"]}" stroke-width="1.2"/>',
        "  " + text_el(bar_x + 10, fy + 18, "Unconditional Floor", fill=t["emerald"], size=10.8, weight=700),
        "  " + text_el(
            bar_x + 10,
            fy + 35,
            f"{zc['t2_wins']}/{zc['total']} zero compactions & {uc['t2_wins']}/{uc['total']} lower uncached; Codex {rb['codex_wins']}/{rb['codex_total']} billed",
            fill=t["text"],
            size=9.7,
            weight=600,
        ),
        "  " + text_el(
            bar_x + 10,
            fy + 51,
            f"All peak/cost/billed inversions are dsh-only (only {ec10['dsh_total'] - ec10['dsh_wins']}/{ec10['dsh_total']} @0.10x; {pk['dsh_total'] - pk['dsh_wins']}/{pk['dsh_total']} peak)",
            fill=t["text_sec"],
            size=9.5,
        ),
    ])
    return out


def _render_mean_card(
    t: dict[str, str],
    *,
    cx: float,
    cy: float,
    cw: float,
    title: str,
    badge: str,
    accent: str,
    cell: dict[str, Any],
    show_elapsed_right: bool = False,
) -> list[str]:
    col = t["amber_text"] if accent == "amber" else t[accent]
    soft = t[f"{accent}_soft"]
    bdr = t[f"{accent}_border"]
    t2 = cell["t2"]
    au = cell["auto"]
    dp = cell["delta_pct"]
    out = [
        f'  <rect x="{cx:g}" y="{cy:g}" width="{cw:g}" height="69" rx="7" fill="{t["canvas"]}" stroke="{bdr}" stroke-width="1.2"/>',
        "  " + text_el(cx + 10, cy + 18, title, fill=t["text"], size=10.1, weight=700),
    ]
    bw = 136 if show_elapsed_right or accent == "amber" else 118
    out.extend(
        "  " + ln
        for ln in pill(cx + cw - bw - 10, cy + 5, bw, 18, badge, fill=soft, stroke=bdr, text_fill=col, size=8.4, weight=700, mono=True, rx=4.5)
    )
    r1_l = f"Peak {_fmt_k(t2['peak'])}/{_fmt_k(au['peak'])} ({_fmt_pct(dp['peak'])})"
    r1_r = f"Billed {_fmt_m(t2['billed'])}/{_fmt_m(au['billed'])} ({_fmt_pct(dp['billed'])})"
    r2_l = f"Uncached {round(t2['uncached']/1000):.0f}k/{round(au['uncached']/1000):.0f}k ({_fmt_pct(dp['uncached'])})"
    eff_col = t["emerald"] if dp["eff10"] < 0 else (t["amber_text"] if dp["eff10"] > 0 else t["text_sec"])
    eff_part = f"Eff@0.10x {_fmt_pct(dp['eff10'])}"
    if show_elapsed_right:
        tail_part = f"{t2['elapsed_s']:.1f}/{au['elapsed_s']:.1f}s ({_fmt_pct(dp['elapsed_s'])})"
        tail_col = t["amber_text"] if dp["elapsed_s"] > 0 else t["emerald"]
        tail_w = 700 if dp["elapsed_s"] > 0 else 600
    else:
        tail_part = f"Comp {t2['compactions']:.0f} vs {au['compactions']:.1f}"
        tail_col = t["text_sec"]
        tail_w = 600
    out.append("  " + text_el(cx + 10, cy + 38, r1_l, fill=col if dp["peak"] > 0 else t["text_sec"], size=8.9, weight=600 if dp["peak"] > 0 else 400, mono=True))
    out.append("  " + text_el(cx + cw - 10, cy + 38, r1_r, fill=col if dp["billed"] > 0 else t["text"], size=8.9, weight=700 if dp["billed"] > 0 else 600, anchor="end", mono=True))
    out.append("  " + text_el(cx + 10, cy + 56, r2_l, fill=t["emerald"], size=8.9, weight=600, mono=True))
    out.append(
        f'  <text x="{cx + cw - 10:g}" y="{cy + 56:g}" font-family="{FONT_MONO}" font-size="8.9" font-weight="600" text-anchor="end">'
        f'<tspan fill="{eff_col}">{html.escape(eff_part)}</tspan>'
        f'<tspan fill="{t["text_muted"]}"> | </tspan>'
        f'<tspan fill="{tail_col}" font-weight="{tail_w}">{html.escape(tail_part)}</tspan></text>'
    )
    return out


def _render_panel_b(t: dict[str, str], wc: dict[str, Any]) -> list[str]:
    px, py, pw, ph = 482, 66, 454, 462
    ix, iw = px + 14, pw - 28
    mc = wc["worst_mean_cells"]
    deg = wc["degraded_t1_c64k"]
    off = wc["offline_synthetic_bounds"]

    out = [
        f'  <rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
        "  " + text_el(ix, py + 23, "B. Worst Mean Cells by Engine & Degraded / Offline Floors", fill=t["text"], size=12.4, weight=700),
        f'  <line x1="{px + 12}" y1="{py + 33}" x2="{px + pw - 12}" y2="{py + 33}" stroke="{t["border_subtle"]}" stroke-width="1"/>',
    ]

    cm = mc["codex_worst_mean_cell"]
    db = mc["dsh_worst_billed_mean_cell"]
    dl = mc["dsh_worst_latency_mean_cell"]
    out.extend(_render_mean_card(
        t, cx=ix, cy=112, cw=iw,
        title=f"1. Codex Worst Mean ({cm['suite'].upper()} {cm['condition']}, journal)",
        badge="ALL METRICS WIN", accent="emerald", cell=cm,
    ))
    out.extend(_render_mean_card(
        t, cx=ix, cy=188, cw=iw,
        title=f"2. dsh Worst Billed ({db['suite'].upper()} {db['condition']}, journal)",
        badge=f"{_fmt_pct(db['delta_pct']['billed'])} BILLED · 0 COMP", accent="amber", cell=db,
    ))
    out.extend(_render_mean_card(
        t, cx=ix, cy=264, cw=iw,
        title=f"3. dsh Worst Latency ({dl['suite'].upper()} {dl['condition']}, cache)",
        badge=f"{_fmt_pct(dl['delta_pct']['elapsed_s'])} TIME · {_fmt_pct(dl['delta_pct']['eff10'])} EFF",
        accent="amber", cell=dl, show_elapsed_right=True,
    ))

    # Degraded T1 box
    cdx_t1, cdx_au = deg["codex"]["t1"], deg["codex"]["auto"]
    cdx_n = int(deg["codex"]["n_pairs"])
    dsh_t1, dsh_au, dsh_dp = deg["dsh"]["t1"], deg["dsh"]["auto"], deg["dsh"]["delta_pct"]
    dy = 341
    out.extend([
        f'  <rect x="{ix}" y="{dy}" width="{iw}" height="68" rx="8" fill="{t["sky_soft"]}" stroke="{t["sky_border"]}" stroke-width="1.2"/>',
        "  " + text_el(ix + 10, dy + 17, "Degraded Arm: T1 Ceiling-Blind @ C=64k vs. C0 (P3A)", fill=t["sky"], size=10.2, weight=700),
        "  " + text_el(
            ix + 10, dy + 35,
            f"Codex: T1 {cdx_t1['done']} ok ({_fmt_k(cdx_t1['peak'])}, {_fmt_m(cdx_t1['billed'])}, {cdx_t1['compactions']:.1f} comp) vs C0 {cdx_n}/{cdx_n} TO (>{cdx_au['elapsed_s_min']:.0f}s, >{_fmt_m(cdx_au['billed_before_timeout_min'])})",
            fill=t["text"], size=9.1,
        ),
        "  " + text_el(
            ix + 10, dy + 53,
            f"dsh: T1 {_fmt_k(dsh_t1['peak'])}/{_fmt_k(dsh_au['peak'])} ({_fmt_pct(dsh_dp['peak'])}), {_fmt_m(dsh_t1['billed'])}/{_fmt_m(dsh_au['billed'])} ({_fmt_pct(dsh_dp['billed'])}), {_fmt_pct(dsh_dp['eff10'])} eff10, {_fmt_pct(dsh_dp['elapsed_s'])} t",
            fill=t["text_sec"], size=9.1,
        ),
    ])

    # Offline synthetic worst-vs-best floor box
    oy = 418
    best_nc_k = off["best_native_compact_billed"] / 1000.0
    out.extend([
        f'  <rect x="{ix}" y="{oy}" width="{iw}" height="98" rx="8" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.2"/>',
        "  " + text_el(ix + 10, oy + 18, f"Offline Synthetic Floor (n={off['n']}; vs. best native_compact {best_nc_k:.1f}k)", fill=t["text"], size=10.2, weight=700),
    ])
    arm_rows = [
        ("relay", "relay", t["emerald"]),
        ("ablation_no_lookahead", "no_lookahead", t["amber_text"]),
        ("ablation_no_focus", "no_focus", t["sky"]),
        ("native_compact", "native_compact", t["rose"]),
    ]
    for idx, (ak, albl, acol) in enumerate(arm_rows):
        row = off["arms"][ak]
        ry = oy + 37 + idx * 16
        tail = f"base (max {_fmt_pct(row['worst_billed_vs_best_auto_pct'])})" if ak == "native_compact" else f"worst {_fmt_pct(row['worst_billed_vs_best_auto_pct'])}"
        r_str = (
            f"{row['passed']}/{row['total']} pass | pk {row['peak_min']/1000:.1f}-{row['peak_max']/1000:.1f}k | "
            f"bill {row['billed_min']/1000:.1f}-{row['billed_max']/1000:.1f}k | {tail}"
        )
        out.append("  " + text_el(ix + 10, ry, albl, fill=acol, size=8.6, weight=700, mono=True))
        out.append("  " + text_el(ix + iw - 10, ry, r_str, fill=t["text_sec"] if ak != "native_compact" else t["rose"], size=8.4, anchor="end", mono=True))
    return out


def render_worst_case(theme_name: str, live: dict[str, Any]) -> str:
    t = dict(THEMES[theme_name])
    t["amber_text"] = "#B45309" if theme_name == "light" else t["amber"]
    if theme_name == "dark":
        t["track"] = "#30363D"
    w, h = 960, 600
    wc = live["worst_case_vs_auto"]
    ps = wc["paired_live_seeds"]
    ex = wc["extreme_single_seeds"]

    s_cdx = ex["codex_worst_seed"]
    s_db = ex["dsh_worst_billed_seed"]
    s_dl = ex["dsh_worst_latency_seed"]
    s_dp = ex["dsh_worst_peak_seed"]
    s_du = ex["dsh_worst_uncached_seed"]

    foot1 = (
        f"Worst seeds: Codex {s_cdx['suite'].upper()} s27 ({_fmt_pct(s_cdx['delta_pct']['peak'])} pk, "
        f"{_fmt_pct(s_cdx['delta_pct']['billed'])} bill, {_fmt_pct(s_cdx['delta_pct']['eff10'])} eff10, "
        f"{_fmt_pct(s_cdx['delta_pct']['elapsed_s'])} t) · dsh {s_db['suite'].upper()} {s_db['condition']} s27 "
        f"({_fmt_pct(s_db['delta_pct']['peak'])} pk, {_fmt_pct(s_db['delta_pct']['billed'])} bill, "
        f"{_fmt_pct(s_db['delta_pct']['eff10'])} eff10, {_fmt_pct(s_db['delta_pct']['uncached'])} uc)"
    )
    foot2 = (
        f"dsh P2 cache s27 ({_fmt_pct(s_dl['delta_pct']['peak'])} pk, {_fmt_pct(s_dl['delta_pct']['billed'])} bill, "
        f"{_fmt_pct(s_dl['delta_pct']['eff10'])} eff10, {_fmt_pct(s_dl['delta_pct']['elapsed_s'])} t) · "
        f"dsh P3B Q=50k s26 ({_fmt_pct(s_dp['delta_pct']['peak'])} pk: {_fmt_k(s_dp['t2']['peak'])} vs {_fmt_k(s_dp['auto']['peak'])}, "
        f"{s_dp['t2']['compactions']} vs {s_dp['auto']['compactions']} comp) · dsh P2 s28 ({_fmt_pct(s_du['delta_pct']['uncached'])} uc)"
    )
    foot3 = f"Source: bench/results/live_summary_v1.json[\"worst_case_vs_auto\"] · eff = {wc['effective_cost_formula']} for alpha in {{0.10, 0.25}}"

    lines: list[str] = [
        svg_open(w, h, "Worst-Case vs Auto-Compaction"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(24, 31, f"Worst-Case vs. Auto-Compaction ({ps['total_pairs']} Paired Live Seeds & Offline Bounds)", fill=t["text"], size=16.0, weight=700),
        "  " + text_el(
            24, 50,
            f"T2 Baton Relay vs. C0 / host-auto across P2 + P3A + P3B ({ps['total_pairs']} unique pairs; {ps['auto_timeout_t2_ok_pairs']} expected Codex C0 timeouts @ 64k)",
            fill=t["text_sec"], size=10.8,
        ),
    ]
    lines.extend(_render_panel_a(t, wc))
    lines.extend(_render_panel_b(t, wc))
    lines.append("  " + text_el(w / 2, 549, foot1, fill=t["text_muted"], size=9.1, anchor="middle"))
    lines.append("  " + text_el(w / 2, 566, foot2, fill=t["text_muted"], size=9.1, anchor="middle"))
    lines.append("  " + text_el(w / 2, 583, foot3, fill=t["text_muted"], size=9.0, anchor="middle", mono=True))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
