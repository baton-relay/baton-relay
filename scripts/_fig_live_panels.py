#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Panels A and B renderers for fig-live-benchmarks SVG."""

from __future__ import annotations

from typing import Any

from _fig_theme import text_el


def render_panel_a(t: dict[str, str], p3a: dict[str, Any]) -> list[str]:
    px = 24
    out = [
        f'  <rect x="{px}" y="68" width="296" height="466" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
        "  " + text_el(px + 14, 91, "A. Compaction Ceiling Sweep (P3A)", fill=t["text"], size=12.6, weight=700),
        f'  <line x1="{px + 12}" y1="101" x2="{px + 284}" y2="101" stroke="{t["border_subtle"]}" stroke-width="1"/>',
        "  " + text_el(px + 14, 117, "Mean compactions across C = 64k / 96k / 128k (Q=120k)", fill=t["text_sec"], size=10.2),
    ]
    engines = [("codex", "Codex CLI (codex-cli 0.171)", 138), ("dsh", "DeepSeek CLI (dsh 0.2.2)", 300)]
    arms = [("C0", t["rose"]), ("T1", t["amber"]), ("T2", t["emerald"])]
    max_comp = 40.0
    trk_x, trk_w = px + 80, 120.0
    for eng_key, eng_lbl, y0 in engines:
        out.append("  " + text_el(px + 14, y0, eng_lbl, fill=t["text"], size=11, weight=700))
        eng_data = p3a[eng_key]
        ry = y0 + 10
        for ck, clbl in (("64000", "64k"), ("96000", "96k"), ("128000", "128k")):
            out.append("  " + text_el(px + 14, ry + 23, f"C={clbl}", fill=t["text_muted"], size=9.6, weight=700, mono=True))
            for ak, col in arms:
                row = eng_data[ak][ck]
                comp = float(row["compactions"])
                bw = max(4.0, min(trk_w, comp / max_comp * trk_w)) if comp > 0 else 0.0
                out.append("  " + text_el(px + 74, ry + 9, ak, fill=t["text_sec"], size=9.4, weight=700 if ak == "T2" else 500, anchor="end", mono=True))
                out.append(f'  <rect x="{trk_x}" y="{ry}" width="{trk_w:g}" height="10" rx="2.5" fill="{t["track"]}"/>')
                if bw > 0:
                    out.append(f'  <rect x="{trk_x}" y="{ry}" width="{bw:.1f}" height="10" rx="2.5" fill="{col}"/>')
                if row.get("timeout"):
                    val_txt = f"{comp:.1f}* (>900s)"
                    vcol = t["rose"]
                elif ak == "T2":
                    pk_k = float(row["peak"]) / 1000.0
                    val_txt = f"0.00 ({pk_k:.1f}k)"
                    vcol = t["emerald"]
                else:
                    val_txt = f"{comp:.1f}x"
                    vcol = t["text"]
                out.append("  " + text_el(px + 284, ry + 9, val_txt, fill=vcol, size=9.4, weight=700 if ak == "T2" or row.get("timeout") else 600, anchor="end", mono=True))
                ry += 14
            ry += 7

    out.extend([
        f'  <rect x="{px + 14}" y="460" width="268" height="62" rx="8" fill="{t["emerald_soft"]}" stroke="{t["emerald_border"]}" stroke-width="1.2"/>',
        "  " + text_el(px + 24, 478, "T2 Zero-Compaction Invariant", fill=t["emerald"], size=11, weight=700),
        "  " + text_el(px + 24, 496, "0.00 compactions across C = 64k / 96k / 128k", fill=t["text"], size=10.0, weight=600),
        "  " + text_el(px + 24, 513, "At C=64k: 56.1k / 55.1k peak (-59% vs T1)", fill=t["text_sec"], size=10.0),
    ])
    return out


def _plot_pareto_sub(
    t: dict[str, str],
    data: dict[str, Any],
    *,
    px: int,
    py0: int,
    py1: int,
    title: str,
    max_m: float,
    knee_note: str,
    y_ticks: tuple[int, ...],
    is_dsh: bool = False,
) -> list[str]:
    x0, x1 = px + 44, px + 282
    out = ["  " + text_el(px + 14, py0 - 9, title, fill=t["text"], size=10.8, weight=700)]
    out.append(f'  <rect x="{x0}" y="{py0}" width="{x1 - x0}" height="{py1 - py0}" rx="4" fill="{t["canvas"]}" stroke="{t["border_subtle"]}" stroke-width="1"/>')

    def sx(pk_k: float) -> float:
        return x0 + max(0.0, min(1.0, (pk_k - 40.0) / 250.0)) * (x1 - x0)

    def sy(bill_m: float) -> float:
        return py1 - max(0.0, min(1.0, bill_m / max_m)) * (py1 - py0)

    for ym in y_ticks:
        yy = sy(float(ym))
        out.append(f'  <line x1="{x0}" y1="{yy:.1f}" x2="{x1}" y2="{yy:.1f}" stroke="{t["grid"]}" stroke-width="0.9"/>')
        out.append("  " + text_el(x0 - 5, yy + 3.5, f"{ym}M", fill=t["text_muted"], size=9.0, anchor="end", mono=True))
    for xk in (60, 120, 180, 240):
        xx = sx(float(xk))
        out.append(f'  <line x1="{xx:.1f}" y1="{py0}" x2="{xx:.1f}" y2="{py1}" stroke="{t["grid"]}" stroke-width="0.7"/>')
        out.append("  " + text_el(xx, py1 + 11, f"{xk}k", fill=t["text_muted"], size=8.8, anchor="middle", mono=True))

    qs = ("50000", "90000", "120000", "160000")
    ha_pts = [(data["host_auto"][q]["peak"] / 1000.0, data["host_auto"][q]["billed"] / 1e6) for q in qs]
    t2_pts = [(data["baton_t2"][q]["peak"] / 1000.0, data["baton_t2"][q]["billed"] / 1e6) for q in qs]
    c_pt = (data["continuous"]["peak"] / 1000.0, data["continuous"]["billed"] / 1e6)

    out.append(f'  <polyline points="{" ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in ha_pts)}" fill="none" stroke="{t["amber"]}" stroke-width="1.8" stroke-dasharray="4,3"/>')
    for x, y in ha_pts:
        out.append(f'  <circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.2" fill="{t["amber"]}" stroke="{t["canvas"]}" stroke-width="1"/>')

    out.append(f'  <polyline points="{" ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in t2_pts)}" fill="none" stroke="{t["emerald"]}" stroke-width="2.2"/>')
    for idx, (x, y) in enumerate(t2_pts):
        r = 4.5 if (not is_dsh and idx == 2) or (is_dsh and idx == 3) else 3.4
        out.append(f'  <circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="{r}" fill="{t["emerald"]}" stroke="{t["canvas"]}" stroke-width="1.2"/>')

    cx, cy = sx(c_pt[0]), sy(c_pt[1])
    out.append(f'  <rect x="{cx - 4:.1f}" y="{cy - 4:.1f}" width="8" height="8" rx="1.5" fill="{t["rose"]}" stroke="{t["canvas"]}" stroke-width="1.2"/>')
    out.append("  " + text_el(cx - 7, cy + 3, "continuous", fill=t["rose"], size=8.8, weight=700, anchor="end"))
    if is_dsh:
        out.append("  " + text_el(sx(ha_pts[3][0]) - 6, sy(ha_pts[3][1]) - 5, "host-auto", fill=t["amber"], size=8.8, weight=700, anchor="end"))
        out.append("  " + text_el(sx(t2_pts[3][0]) + 7, sy(t2_pts[3][1]) + 14, knee_note, fill=t["emerald"], size=8.8, weight=700))
    else:
        out.append("  " + text_el(sx(ha_pts[0][0]) + 6, sy(ha_pts[0][1]) + 3, "host-auto", fill=t["amber"], size=8.8, weight=700))
        out.append("  " + text_el(sx(t2_pts[2][0]) - 2, sy(t2_pts[2][1]) + 15, knee_note, fill=t["emerald"], size=8.8, weight=700))
    return out


def render_panel_b(t: dict[str, str], p3b: dict[str, Any]) -> list[str]:
    px = 332
    out = [
        f'  <rect x="{px}" y="68" width="296" height="466" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
        "  " + text_el(px + 14, 91, "B. Quality Budget Pareto (P3B)", fill=t["text"], size=12.6, weight=700),
        f'  <line x1="{px + 12}" y1="101" x2="{px + 284}" y2="101" stroke="{t["border_subtle"]}" stroke-width="1"/>',
        "  " + text_el(px + 14, 117, "Billed Input (M) vs. Peak Context (k) · Q=50k..160k", fill=t["text_sec"], size=10.2),
        f'  <circle cx="{px + 22}" cy="131" r="3.5" fill="{t["emerald"]}"/>',
        "  " + text_el(px + 29, 134, "baton T2", fill=t["text_sec"], size=9.2, weight=600),
        f'  <circle cx="{px + 98}" cy="131" r="3.5" fill="{t["amber"]}"/>',
        "  " + text_el(px + 105, 134, "host-auto", fill=t["text_sec"], size=9.2, weight=600),
        f'  <rect x="{px + 174}" y="127.5" width="7" height="7" rx="1.2" fill="{t["rose"]}"/>',
        "  " + text_el(px + 185, 134, "continuous (400k)", fill=t["text_sec"], size=9.2, weight=600),
    ]
    out.extend(_plot_pareto_sub(t, p3b["codex"], px=px, py0=160, py1=268, title="Codex CLI (Q=120k Pareto knee)", max_m=6.4, knee_note="T2 Q=120k knee", y_ticks=(0, 2, 4, 6), is_dsh=False))
    out.extend(_plot_pareto_sub(t, p3b["dsh"], px=px, py0=306, py1=416, title="DeepSeek CLI (dsh)", max_m=7.6, knee_note="T2 Q=160k (3.32M)", y_ticks=(0, 2, 4, 6), is_dsh=True))
    out.append("  " + text_el(px + 163, 446, "Peak Context Occupancy (k tokens)", fill=t["text_muted"], size=9.2, anchor="middle"))
    out.extend([
        f'  <rect x="{px + 14}" y="460" width="268" height="62" rx="8" fill="{t["sky_soft"]}" stroke="{t["sky_border"]}" stroke-width="1.2"/>',
        "  " + text_el(px + 24, 478, "P3B Savings vs. Continuous & Host-Auto", fill=t["sky"], size=11, weight=700),
        "  " + text_el(px + 24, 496, "-52.6% to -75.6% peak | -31.2% to -60.8% billed", fill=t["text"], size=10.0, weight=600),
        "  " + text_el(px + 24, 513, "0 compactions; uncached -24.7% to -81.4%", fill=t["text_sec"], size=10.0),
    ])
    return out
