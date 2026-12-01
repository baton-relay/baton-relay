#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Cross-ecosystem 4-AI robustness vs. Baton Relay T2 SVG renderer."""

from __future__ import annotations

from typing import Any

from _fig_i18n_zh import FOUR_AI_ZH
from _fig_theme import THEMES, pill, svg_open, text_el

_UNASSISTED = (
    ("dsh_desktop", "DeepSeek DSH Desktop", "deepseek-flash (high)", "Full", "rose"),
    ("codex_desktop", "OpenAI Codex Desktop", "gpt-6.2-sol (high)", "Full", "rose"),
    ("claude_desktop", "Anthropic Claude Desktop*", "", "", "amber"),
    ("antigravity_desktop_hydrogen", "Google Antigravity Hydrogen", "", "", "sky"),
    ("antigravity_desktop_neon", "Google Antigravity Neon", "", "", "sky"),
    ("agy_cli_neon", "Google AGY CLI Neon", "", "", "sky"),
)


def _rows_from_live(live: dict[str, Any], is_zh: bool = False) -> tuple[list[dict[str, Any]], float, float]:
    tr = FOUR_AI_ZH if is_zh else None
    dp = live["desktop_parity"]
    p3b = live["p3b"]
    codex_t2 = p3b["codex"]["baton_t2"]["120000"]
    dsh_t2 = p3b["dsh"]["baton_t2"]["160000"]
    base_billed = float(codex_t2["billed"])
    rows: list[dict[str, Any]] = []
    hits: list[float] = []
    for key, label, fb_model, fb_trunc, tone in _UNASSISTED:
        entry = dp[key]
        tw = entry["task_window"]
        tp = entry.get("truncation_policy")
        trunc = tp["label"] if isinstance(tp, dict) else (tp or fb_trunc)
        model = entry.get("model") or fb_model
        hits.append(float(tw["cache_hit_pct"]))
        post_b = float(entry.get("post_task_delta", {}).get("billed", 0))
        if key == "dsh_desktop":
            tail = tr["post_task_fmt"].format(m=post_b / 1e6) if tr else f" +{post_b / 1e6:.1f}M post-task"
        else:
            tail = ""
        billed = float(tw["billed"])
        sub = tr["steps_fmt"].format(model=model, steps=tw["steps"]) if tr else f"{model} · {tw['steps']} steps"
        rows.append({
            "group": 0,
            "label": label,
            "sub": sub,
            "peak": float(tw["peak"]),
            "billed": billed,
            "trunc_key": trunc,
            "trunc": tr["trunc_map"].get(trunc, trunc) if tr else trunc,
            "tone": tone,
            "b_note": f"{billed / 1e6:.2f}M ({billed / base_billed:.2f}x){tail}",
        })
    dsh_task_billed = float(dp["dsh_desktop"]["task_window"]["billed"])
    dsh_pct = (float(dsh_t2["billed"]) / dsh_task_billed - 1.0) * 100.0
    rows.append({
        "group": 1,
        "label": "Codex CLI baton T2 (Q=120k)",
        "sub": tr["codex_t2_sub"] if tr else "gpt-6.2-sol (medium) · full out",
        "peak": float(codex_t2["peak"]),
        "billed": base_billed,
        "trunc_key": "0 trunc",
        "trunc": tr["trunc_map"]["0 trunc"] if tr else "0 trunc",
        "tone": "emerald",
        "b_note": tr["base_note_fmt"].format(m=base_billed / 1e6) if tr else f"{base_billed / 1e6:.2f}M (1.00x base)",
    })
    rows.append({
        "group": 1,
        "label": "DSH CLI baton T2 (Q=160k)",
        "sub": tr["dsh_t2_sub"] if tr else "deepseek-flash · full out",
        "peak": float(dsh_t2["peak"]),
        "billed": float(dsh_t2["billed"]),
        "trunc_key": "0 trunc",
        "trunc": tr["trunc_map"]["0 trunc"] if tr else "0 trunc",
        "tone": "emerald",
        "b_note": tr["dsh_note_fmt"].format(m=float(dsh_t2["billed"]) / 1e6, pct=dsh_pct) if tr else f"{float(dsh_t2['billed']) / 1e6:.2f}M ({dsh_pct:+.1f}% vs DSH)",
    })
    return rows, round(min(hits) + 1e-9, 1), round(max(hits) + 1e-9, 1)


def _tone_colors(t: dict[str, str], tone: str) -> tuple[str, str, str, str]:
    txt = t["amber_text"] if tone == "amber" else t[tone]
    return t[tone], txt, t[f"{tone}_soft"], t[f"{tone}_border"]


def _pill_width(trunc_key: str, is_zh: bool = False) -> int:
    if is_zh:
        return {"Full": 38, "~2KB spill": 66, "~10.3KB cap": 78, "0 trunc": 48}.get(trunc_key, 60)
    return {"Full": 40, "~2KB spill": 64, "~10.3KB cap": 74, "0 trunc": 52}.get(trunc_key, 60)


def render_four_ai_robustness(theme_name: str, live: dict[str, Any], lang: str = "en") -> str:
    is_zh = lang == "zh"
    tr = FOUR_AI_ZH if is_zh else None
    t = dict(THEMES[theme_name])
    t["amber_text"] = "#B45309" if theme_name == "light" else t["amber"]
    w, h = 960, 580
    dp = live["desktop_parity"]
    rows, hit_min, hit_max = _rows_from_live(live, is_zh=is_zh)
    sha8 = dp["routes_sha256"][:8]
    kb = dp["shard_bytes"] / 1000.0

    lines: list[str] = [
        svg_open(w, h, tr["aria"] if tr else "Cross-Ecosystem Algorithmic Robustness across 4 AI Families"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(24, 30, tr["title"] if tr else "Cross-Ecosystem Algorithmic Robustness: 4 AI Families (6 Clients) vs. Baton Relay (T2)", fill=t["text"], size=15.4, weight=700, zh=is_zh),
        "  " + text_el(
            24, 49,
            tr["subtitle_fmt"].format(shards=dp["shards"], kb=kb, sha8=sha8) if tr else f"Identical journal-migration (24 batches, {dp['shards']} shards, {kb:.1f} KB) | 5/5 held-out pass | routes.json SHA-256 {sha8}... | 0 compactions",
            fill=t["text_sec"], size=10.3 if is_zh else 10.5, zh=is_zh,
        ),
    ]

    py, ph = 64, 406
    cards = [
        (24, 204, tr["card_0_t"] if tr else "Ecosystem & Client", tr["card_0_s"] if tr else "Client / model · task steps"),
        (236, 346, tr["card_1_t"] if tr else "A. Task-Window Peak Context & Truncation", tr["card_1_s"] if tr else "Peak k tok vs. Q=120k relay threshold"),
        (590, 346, tr["card_2_t"] if tr else "B. Task-Window Billed Input & Dominance", tr["card_2_s_fmt"].format(hit_min=hit_min, hit_max=hit_max) if tr else f"Billed M tok ({hit_min:.1f}%-{hit_max:.1f}% cache hit)"),
    ]
    for cx, cw, ctitle, csub in cards:
        lines.extend([
            f'  <rect x="{cx}" y="{py}" width="{cw}" height="{ph}" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>',
            "  " + text_el(cx + 12, py + 21, ctitle, fill=t["text"], size=11.0, weight=700, zh=is_zh),
            f'  <line x1="{cx + 10}" y1="{py + 31}" x2="{cx + cw - 10}" y2="{py + 31}" stroke="{t["border_subtle"]}" stroke-width="1"/>',
            "  " + text_el(cx + 12, py + 46, csub, fill=t["text_sec"], size=9.2, zh=is_zh),
            f'  <rect x="{cx + 8}" y="355" width="{cw - 16}" height="68" rx="6" fill="{t["emerald_soft"]}" fill-opacity="0.55"/>',
            f'  <line x1="{cx + 10}" y1="333" x2="{cx + cw - 10}" y2="333" stroke="{t["border"]}" stroke-width="1" stroke-dasharray="4,3"/>',
        ])

    # Panel A & B vertical grids and bottom axes (y_top=134 .. y_axis=431)
    ax_x, ax_w, max_k = 248.0, 200.0, 280.0
    bx_x, bx_w, max_m = 602.0, 160.0, 10.0
    xq = ax_x + ax_w * (120.0 / max_k)

    for tk in (0, 120, 200, 280):
        tx = ax_x + ax_w * (tk / max_k)
        if tk > 0 and tk != 120:
            lines.append(f'  <line x1="{tx:.1f}" y1="134" x2="{tx:.1f}" y2="431" stroke="{t["grid"]}" stroke-width="1"/>')
        lbl = "0" if tk == 0 else f"{tk}k"
        col = t["rose"] if tk == 120 else t["text_muted"]
        lines.append(f'  <line x1="{tx:.1f}" y1="431" x2="{tx:.1f}" y2="436" stroke="{t["border"]}" stroke-width="1"/>')
        lines.append("  " + text_el(tx, 449, lbl, fill=col, size=8.4, weight=700 if tk == 120 else 400, anchor="middle", mono=True))
    lines.append(f'  <line x1="{ax_x:g}" y1="431" x2="{ax_x + ax_w:g}" y2="431" stroke="{t["border"]}" stroke-width="1.1"/>')
    for y0_q, y1_q in ((132, 329), (356, 362), (379, 431)):
        lines.append(f'  <line x1="{xq:.1f}" y1="{y0_q}" x2="{xq:.1f}" y2="{y1_q}" stroke="{t["rose"]}" stroke-width="1.4" stroke-dasharray="4,3"/>')

    for tm in (0.0, 2.5, 5.0, 7.5, 10.0):
        tx = bx_x + bx_w * (tm / max_m)
        if tm > 0:
            lines.append(f'  <line x1="{tx:.1f}" y1="134" x2="{tx:.1f}" y2="431" stroke="{t["grid"]}" stroke-width="1"/>')
        lbl = "0" if tm == 0 else f"{tm:.1f}M"
        lines.append(f'  <line x1="{tx:.1f}" y1="431" x2="{tx:.1f}" y2="436" stroke="{t["border"]}" stroke-width="1"/>')
        lines.append("  " + text_el(tx, 449, lbl, fill=t["text_muted"], size=8.4, anchor="middle", mono=True))
    lines.append(f'  <line x1="{bx_x:g}" y1="431" x2="{bx_x + bx_w:g}" y2="431" stroke="{t["border"]}" stroke-width="1.1"/>')

    # Group headers
    lines.append("  " + text_el(36, 128, tr["grp_unassisted"] if tr else "UNASSISTED (4 AI FAMILIES)", fill=t["text_muted"], size=8.2, weight=700, zh=is_zh))
    lines.extend("  " + ln for ln in pill(xq - 24, 117, 48, 15, "Q=120k", fill=t["rose_soft"], stroke=t["rose_border"], text_fill=t["rose"], size=8.0, weight=700, mono=True, rx=4))
    lines.append("  " + text_el(602, 128, tr["grp_b_hdr"] if tr else "Task billed & ratio vs. Codex T2", fill=t["text_muted"], size=8.2, weight=600, zh=is_zh))

    lines.append("  " + text_el(36, 349, tr["grp_t2"] if tr else "BATON RELAY T2 (0 TRUNC)", fill=t["emerald"], size=8.2, weight=700, zh=is_zh))
    lines.append("  " + text_el(248, 349, tr["grp_t2_a"] if tr else "Full in-window output, 0 compactions", fill=t["emerald"], size=8.2, weight=600, zh=is_zh))
    lines.append("  " + text_el(602, 349, tr["grp_t2_b"] if tr else "Model-agnostic bounded-horizon floor", fill=t["emerald"], size=8.2, weight=600, zh=is_zh))

    for idx, row in enumerate(rows):
        ry = 136 + idx * 32 if idx < 6 else 358 + (idx - 6) * 32
        fill_col, txt_col, soft_col, bdr_col = _tone_colors(t, row["tone"])
        lines.append("  " + text_el(36, ry + 11, row["label"], fill=t["text"], size=9.7, weight=700))
        lines.append("  " + text_el(36, ry + 23, row["sub"], fill=t["text_sec"], size=8.1, zh=is_zh))

        bw_a = max(4.0, ax_w * (row["peak"] / 1000.0) / max_k)
        lines.append(f'  <rect x="{ax_x:g}" y="{ry + 6}" width="{bw_a:.1f}" height="14" rx="3" fill="{fill_col}"/>')
        vx_a = ax_x + bw_a + 5.0
        lines.append("  " + text_el(vx_a, ry + 16.5, f"{row['peak'] / 1000.0:.1f}k", fill=txt_col, size=8.8, weight=700, mono=True))
        pw = _pill_width(row["trunc_key"], is_zh=is_zh)
        lines.extend("  " + ln for ln in pill(vx_a + 38, ry + 5.5, pw, 15, row["trunc"], fill=soft_col, stroke=bdr_col, text_fill=txt_col, size=7.9, weight=600, mono=not is_zh, zh=is_zh, rx=4))

        bw_b = max(4.0, bx_w * (row["billed"] / 1e6) / max_m)
        lines.append(f'  <rect x="{bx_x:g}" y="{ry + 6}" width="{bw_b:.1f}" height="14" rx="3" fill="{fill_col}"/>')
        lines.append("  " + text_el(bx_x + bw_b + 5.0, ry + 16.5, row["b_note"], fill=txt_col if idx >= 6 else t["text"], size=8.5 if is_zh else 8.7, weight=700 if idx >= 6 else 600, mono=not is_zh, zh=is_zh))

    # Left card bottom legend (2x2)
    leg = [
        (36, 441, tr["leg_full"] if tr else "Full (0 trunc)", t["rose"]),
        (124, 441, tr["leg_spill"] if tr else "~2KB spill", t["amber"]),
        (36, 456, tr["leg_cap"] if tr else "~10.3KB cap", t["sky"]),
        (124, 456, tr["leg_t2"] if tr else "T2 (0 trunc)", t["emerald"]),
    ]
    for lx, ly, llbl, lcol in leg:
        lines.append(f'  <rect x="{lx}" y="{ly - 7}" width="8" height="8" rx="2" fill="{lcol}"/>')
        lines.append("  " + text_el(lx + 12, ly, llbl, fill=t["text_sec"], size=8.1, weight=600, zh=is_zh))

    # Bottom Callout Strip & Honest Footnote
    lines.extend([
        f'  <rect x="24" y="478" width="912" height="58" rx="8" fill="{t["emerald_soft"]}" stroke="{t["emerald_border"]}" stroke-width="1.2"/>',
        "  " + text_el(36, 495, tr["callout_t"] if tr else "Orthogonal Dominance: Client Truncation Only Delays Growth; Clean-Window Baton Relay Bounds the Horizon", fill=t["emerald"], size=10.5, weight=700, zh=is_zh),
        "  " + text_el(36, 512, tr["callout_1"] if tr else "Client-side disk spill/capping (~2KB or ~10.3KB) still reaches 124.3k-130.9k peak (>Q=120k) and 1.25x-1.96x Codex T2 billed input (Full: 244k-265k, 4.11x-5.17x).", fill=t["text"], size=9.2, zh=is_zh),
        "  " + text_el(36, 527, tr["callout_2"] if tr else "Clean-window lookahead relay yields a model-agnostic bounded-horizon floor across all 4 AI ecosystems with 100% full tool output and 0 compactions.", fill=t["text_sec"], size=9.2, zh=is_zh),
        "  " + text_el(24, 553, tr["foot_1"] if tr else "*Claude Desktop Code shown as unassisted parity baseline only; Claude Code T1/T2 live-verified on v2.1.330 (Plan OAuth, C0-C4 + R3 2-hop PASS).", fill=t["text_muted"], size=8.8, zh=is_zh),
        "  " + text_el(24, 568, tr["foot_2"] if tr else "Source: bench/results/live_summary_v1.json[\"desktop_parity\"] & [\"p3b\"] | Full-session DSH Desktop hits 352.1k peak and 29.71M billed (+20.9M post-task).", fill=t["text_muted"], size=8.5, mono=not is_zh, zh=is_zh),
        "</svg>",
    ])
    return "\n".join(lines) + "\n"
