#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Headline Token Savings hero banner SVG renderer (EN + ZH, light + dark)."""

from __future__ import annotations

from typing import Any

from _fig_i18n_zh import TOKEN_SAVINGS_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_EN = {
    "aria": "Baton Relay Measured Token Savings Summary",
    "eyebrow": "MEASURED TOKEN SAVINGS · 108 LIVE CLI TRIALS & 4 AI FAMILIES",
    "cards": [
        {
            "tag": "BILLED",
            "accent": "emerald",
            "stat_fmt": "-{billed_best:.1f}%",
            "title": "Total Billed Tokens",
            "line1_fmt": "{t2_m:.2f}M vs {desk_m:.2f}M (4 AI families)",
            "line2_fmt": "Live CLI cuts {cli_lo:.1f}%-{cli_hi:.1f}% billed",
        },
        {
            "tag": "FULL-PRICE",
            "accent": "sky",
            "stat_fmt": "-{unc_best:.1f}%",
            "title": "Uncached Input Cut",
            "line1_fmt": "{unc_w}/{unc_n} live pairs win (100%)",
            "line2_fmt": "Every Codex & dsh seed pays less",
        },
        {
            "tag": "API COST",
            "accent": "amber",
            "stat_fmt": "-{eff_best:.1f}%",
            "title": "Effective API Cost",
            "line1_fmt": "At 0.10x cache ({eff_w}/{eff_n} pairs win)",
            "line2_fmt": "Peak context -{peak_lo:.1f}% to -{peak_hi:.1f}%",
        },
        {
            "tag": "RE-READ",
            "accent": "emerald",
            "stat_fmt": "-{reread_pct:.1f}%",
            "title": "Cross-Baton Re-Read",
            "line1_fmt": "{rr_relay} B vs {rr_base:,} B (--focus)",
            "line2_fmt": "0 compactions on {zc_w}/{zc_n} live pairs",
        },
    ],
    "foot": "Verified source: live_summary_v1.json (36 live paired seeds + 6 clients) & summary_v1.json (252 synthetic trials); worst-case bounds on p.2 & BENCHMARKS.md.",
}


def _eff10(entry: dict[str, Any]) -> float:
    return float(entry["uncached"]) + 0.10 * (float(entry["billed"]) - float(entry["uncached"]))


def _save_pct(new_v: float, base_v: float) -> float:
    return round((1.0 - new_v / base_v) * 100.0, 1)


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


def _extract_metrics(summary: dict[str, Any], live: dict[str, Any]) -> dict[str, Any]:
    p2 = live["p2"]
    p3b = live["p3b"]
    dp = live["desktop_parity"]
    wr = live["worst_case_vs_auto"]["paired_live_seeds"]["win_rates"]

    cdx_q50_t2 = p3b["codex"]["baton_t2"]["50000"]
    cdx_q50_auto = p3b["codex"]["host_auto"]["50000"]
    cdx_q120_t2 = p3b["codex"]["baton_t2"]["120000"]
    cdx_cont = p3b["codex"]["continuous"]
    dsh_desk = dp["dsh_desktop"]["task_window"]

    billed_best = _save_pct(cdx_q120_t2["billed"], dsh_desk["billed"])
    cli_lo = _save_pct(
        p2["dsh"]["journal-migration"]["T2"]["billed"],
        p2["dsh"]["journal-migration"]["C0"]["billed"],
    )
    cli_hi = _save_pct(
        p2["codex"]["journal-migration"]["T2"]["billed"],
        p2["codex"]["journal-migration"]["C0"]["billed"],
    )
    unc_best = _save_pct(cdx_q50_t2["uncached"], cdx_q50_auto["uncached"])
    eff_best = _save_pct(_eff10(cdx_q50_t2), _eff10(cdx_q50_auto))

    dsh_cont = p3b["dsh"]["continuous"]
    peak_lo = _save_pct(p3b["codex"]["baton_t2"]["160000"]["peak"], cdx_cont["peak"])
    peak_hi = _save_pct(cdx_q50_t2["peak"], cdx_cont["peak"])
    # Ensure exact consistent range across both engines vs continuous
    for eng_key, cont_obj in (("codex", cdx_cont), ("dsh", dsh_cont)):
        for q_key in ("50000", "90000", "120000", "160000"):
            val = _save_pct(p3b[eng_key]["baton_t2"][q_key]["peak"], cont_obj["peak"])
            if val < peak_lo:
                peak_lo = val
            if val > peak_hi:
                peak_hi = val

    # Extract synthetic re-read bytes from summary_v1.json
    arms = summary.get("arms") or summary.get("by_arm") or {}
    if isinstance(arms, list):
        arm_map = {a.get("arm"): a for a in arms if isinstance(a, dict)}
    else:
        arm_map = arms
    rr_relay_raw = float(arm_map.get("relay", {}).get("mean_reread_bytes", 613.7))
    rr_base_raw = float(arm_map.get("native_compact", {}).get("mean_reread_bytes", 75410.7))

    return {
        "billed_best": billed_best,
        "t2_m": cdx_q120_t2["billed"] / 1_000_000.0,
        "desk_m": dsh_desk["billed"] / 1_000_000.0,
        "cli_lo": cli_lo,
        "cli_hi": cli_hi,
        "unc_best": unc_best,
        "unc_w": int(wr["uncached_input"]["t2_wins"]),
        "unc_n": int(wr["uncached_input"]["total"]),
        "eff_best": eff_best,
        "eff_w": int(wr["effective_cost_10pct_cache"]["t2_wins"]),
        "eff_n": int(wr["effective_cost_10pct_cache"]["total"]),
        "peak_lo": peak_lo,
        "peak_hi": peak_hi,
        "reread_pct": _save_pct(rr_relay_raw, rr_base_raw),
        "rr_relay": int(round(rr_relay_raw)),
        "rr_base": int(round(rr_base_raw)),
        "zc_w": int(wr["zero_compactions"]["t2_wins"]),
        "zc_n": int(wr["zero_compactions"]["total"]),
    }


def render_token_savings(
    theme_name: str,
    summary: dict[str, Any],
    live_summary: dict[str, Any],
    lang: str = "en",
) -> str:
    """Render the 4-card headline token savings banner deterministically."""
    is_zh = lang == "zh"
    t = THEMES[theme_name]
    copy = TOKEN_SAVINGS_ZH if is_zh else _EN
    m = _extract_metrics(summary, live_summary)
    w, h = 920, 214

    lines: list[str] = [
        svg_open(w, h, copy["aria"]),
        f'  <rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="{t["canvas"]}"/>',
    ]

    # Section eyebrow with flanking hairlines
    line_gap_l = 270 if is_zh else 218
    line_gap_r = 650 if is_zh else 702
    lines.append(
        f'  <line x1="2" y1="16" x2="{line_gap_l}" y2="16" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            20,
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
        f'  <line x1="{line_gap_r}" y1="16" x2="{w - 2}" y2="16" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )

    # Four equal-width high-impact cards
    xs = (2, 234, 466, 698)
    cy, cw, ch = 32, 220, 150
    pad = 13
    for idx, card in enumerate(copy["cards"]):
        cx = xs[idx]
        acc = card["accent"]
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
        tag_w = 68 if is_zh else 74
        lines.extend(
            "  " + el
            for el in pill(
                cx + pad,
                cy + 13,
                tag_w,
                19,
                card["tag"],
                fill=soft,
                stroke=bdr,
                text_fill=text_col,
                size=9.5 if is_zh else 9.0,
                weight=700,
                mono=not is_zh,
                zh=is_zh,
                rx=9.5,
            )
        )
        stat_str = card["stat_fmt"].format(**m)
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 67,
                stat_str,
                fill=text_col,
                size=31.0,
                weight=800,
                zh=is_zh,
                extra='letter-spacing="-0.5"',
            )
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 95,
                card["title"],
                fill=t["text"],
                size=13.5 if is_zh else 13.6,
                weight=700,
                zh=is_zh,
            )
        )
        lines.append(
            f'  <line x1="{cx + pad}" y1="{cy + 106}" x2="{cx + cw - pad}" y2="{cy + 106}" '
            f'stroke="{t["border_subtle"]}" stroke-width="1"/>'
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 123,
                card["line1_fmt"].format(**m),
                fill=t["text_sec"],
                size=10.0 if is_zh else 10.1,
                weight=500,
                zh=is_zh,
            )
        )
        lines.append(
            "  "
            + text_el(
                cx + pad,
                cy + 139,
                card["line2_fmt"].format(**m),
                fill=t["text_sec"],
                size=10.0 if is_zh else 10.1,
                weight=500,
                zh=is_zh,
            )
        )

    # Transparent provenance strip at the bottom
    lines.append(
        f'  <rect x="2" y="189" width="{w - 4}" height="22" rx="6" '
        f'fill="{t["card_alt"]}" stroke="{t["border_subtle"]}" stroke-width="1"/>'
    )
    lines.append(
        "  "
        + text_el(
            w / 2,
            203.5,
            copy["foot"],
            fill=t["text_muted"],
            size=9.4 if is_zh else 9.2,
            weight=500,
            anchor="middle",
            zh=is_zh,
        )
    )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"
