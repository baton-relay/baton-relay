#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Three-panel synthetic SWE benchmark SVG renderer grounded in summary_v1.json."""

from __future__ import annotations

from typing import Any

from _fig_theme import THEMES, pill, svg_open, text_el


def _pct(v: float) -> str:
    p = v * 100.0
    if abs(p - round(p)) < 0.05:
        return f"{round(p):.0f}%"
    return f"{p:.1f}%"


def render_benchmark(theme_name: str, summary: dict[str, Any]) -> str:
    t = THEMES[theme_name]
    w, h = 960, 520
    by_arm = summary["by_arm"]
    by_task = summary["by_task"]
    n_tasks = len(summary["repeats_per_task"])
    n_rep = next(iter(summary["repeats_per_task"].values()))
    n_arms = len(by_arm)
    tot = summary["total_events"]

    lines: list[str] = [
        svg_open(w, h, "Offline Synthetic SWE Benchmark"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(24, 31, "Offline Synthetic SWE Benchmark (summary_v1.json)", fill=t["text"], size=16.5, weight=700),
        "  " + text_el(24, 49, f"Paired {n_tasks}-task synthetic harness (N = {n_rep} seeds/task, 120k budget, synthetic_token_model)", fill=t["text_sec"], size=11.2),
    ]
    lines.extend(
        "  " + ln
        for ln in pill(
            732, 16, 204, 24, "OFFLINE SYNTHETIC MODEL",
            fill=t["card"], stroke=t["border"], text_fill=t["slate"], size=9.8, weight=700, mono=True,
        )
    )

    panels = [(24, "A. Reliability Gates (%)"), (332, "B. Context & Token Cost (k tok)"), (640, "C. Bounded --focus Re-Read Volume")]
    for px, title in panels:
        lines.append(f'  <rect x="{px}" y="66" width="296" height="408" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>')
        lines.append("  " + text_el(px + 14, 90, title, fill=t["text"], size=13, weight=700))
        lines.append(f'  <line x1="{px + 12}" y1="100" x2="{px + 284}" y2="100" stroke="{t["border_subtle"]}" stroke-width="1"/>')

    # Panel A: 4 reliability gates x 4 arms
    pa_x = 24
    arm_colors_a = [("relay", "relay", t["emerald"]), ("manual_relay", "manual_relay", t["slate"]), ("native_compact", "native_compact", t["orange"]), ("continuous", "continuous", t["rose"])]
    gates = [("Pass Rate", "pass_rate"), ("Constraint Retention", "constraint_retention_rate"), ("Drift Block", "drift_block_rate"), ("Terminal Gate", "terminal_gate_rate")]
    for gi, (g_lbl, g_key) in enumerate(gates):
        gy = 120 + gi * 88
        lines.append("  " + text_el(pa_x + 14, gy, g_lbl, fill=t["text"], size=11, weight=700))
        for ai, (arm_k, arm_lbl, col) in enumerate(arm_colors_a):
            ry = gy + 10 + ai * 16
            val = float(by_arm[arm_k][g_key])
            bw = max(4.0, val * 130.0) if val > 0 else 0.0
            lines.append("  " + text_el(pa_x + 98, ry + 9, arm_lbl, fill=t["text_sec"], size=9.8, anchor="end", mono=True))
            lines.append(f'  <rect x="{pa_x + 104}" y="{ry}" width="130" height="11" rx="2.5" fill="{t["track"]}"/>')
            if bw > 0:
                lines.append(f'  <rect x="{pa_x + 104}" y="{ry}" width="{bw:.1f}" height="11" rx="2.5" fill="{col}"/>')
            lines.append("  " + text_el(pa_x + 282, ry + 9.5, _pct(val), fill=col if arm_k == "relay" else t["text"], size=10, weight=700 if arm_k == "relay" else 600, anchor="end", mono=True))

    # Panel B: Context & Token Cost with dedicated right-aligned value column
    pb_x = 332
    arms_b = [("relay", "relay", t["emerald"]), ("ablation_no_lookahead", "no_lookahead", t["amber"]), ("native_compact", "native_compact", t["orange"]), ("continuous", "continuous", t["rose"])]
    max_k = 240.0
    trk_x, trk_w = pb_x + 96, 126.0
    lim_x = trk_x + (120.0 / max_k) * trk_w
    lines.append("  " + text_el(pb_x + 14, 120, "Mean Peak Context (k tok)", fill=t["text"], size=11, weight=700))
    for ai, (arm_k, arm_lbl, col) in enumerate(arms_b):
        ry = 132 + ai * 20
        kval = float(by_arm[arm_k]["peak_context_tokens_mean"]) / 1000.0
        bw = (kval / max_k) * trk_w
        lines.append("  " + text_el(pb_x + 90, ry + 10, arm_lbl, fill=t["text_sec"], size=9.6, anchor="end", mono=True))
        lines.append(f'  <rect x="{trk_x}" y="{ry}" width="{trk_w:g}" height="12" rx="3" fill="{t["track"]}"/>')
        lines.append(f'  <rect x="{trk_x}" y="{ry}" width="{bw:.1f}" height="12" rx="3" fill="{col}"/>')
        lines.append("  " + text_el(pb_x + 282, ry + 10, f"{kval:.1f}k", fill=col if arm_k == "relay" else t["text"], size=10, weight=700 if arm_k == "relay" else 600, anchor="end", mono=True))

    lines.append(f'  <line x1="{lim_x:.1f}" y1="129" x2="{lim_x:.1f}" y2="210" stroke="{t["rose"]}" stroke-width="1.4" stroke-dasharray="3,2"/>')
    lines.append("  " + text_el(lim_x, 223, "120k limit", fill=t["rose"], size=9.5, weight=700, anchor="middle", mono=True))

    lines.append("  " + text_el(pb_x + 14, 248, "Mean Billed Tokens (k tok)", fill=t["text"], size=11, weight=700))
    for ai, (arm_k, arm_lbl, col) in enumerate(arms_b):
        ry = 259 + ai * 20
        kval = float(by_arm[arm_k]["total_billed_tokens_mean"]) / 1000.0
        bw = (kval / max_k) * trk_w
        lines.append("  " + text_el(pb_x + 90, ry + 10, arm_lbl, fill=t["text_sec"], size=9.6, anchor="end", mono=True))
        lines.append(f'  <rect x="{trk_x}" y="{ry}" width="{trk_w:g}" height="12" rx="3" fill="{t["track"]}"/>')
        lines.append(f'  <rect x="{trk_x}" y="{ry}" width="{bw:.1f}" height="12" rx="3" fill="{col}"/>')
        lines.append("  " + text_el(pb_x + 282, ry + 10, f"{kval:.1f}k", fill=col if arm_k == "relay" else t["text"], size=10, weight=700 if arm_k == "relay" else 600, anchor="end", mono=True))

    dp_k = (float(by_arm["ablation_no_lookahead"]["peak_context_tokens_mean"]) - float(by_arm["relay"]["peak_context_tokens_mean"])) / 1000.0
    db_k = (float(by_arm["ablation_no_lookahead"]["total_billed_tokens_mean"]) - float(by_arm["relay"]["total_billed_tokens_mean"])) / 1000.0
    rk = float(by_arm["relay"]["peak_context_tokens_mean"]) / 1000.0
    lines.append(f'  <rect x="{pb_x + 14}" y="356" width="268" height="102" rx="8" fill="{t["amber_soft"]}" stroke="{t["amber_border"]}" stroke-width="1.2"/>')
    lines.append("  " + text_el(pb_x + 26, 378, "Lookahead Ablation Impact", fill=t["amber"], size=11.5, weight=700))
    lines.append("  " + text_el(pb_x + 26, 400, f"+{dp_k:.1f}k peak tokens without lookahead", fill=t["text"], size=10.5, weight=600))
    lines.append("  " + text_el(pb_x + 26, 420, f"+{db_k:.1f}k billed tokens without lookahead", fill=t["text"], size=10.5))
    lines.append("  " + text_el(pb_x + 26, 440, f"relay holds mean peak at {rk:.1f}k (< 120k)", fill=t["text_sec"], size=10.5))

    # Panel C: Bounded --focus Re-Read Volume
    pc_x = 640
    rr_relay = float(by_arm["relay"]["reread_bytes_mean"])
    rr_base = float(by_arm["ablation_no_focus"]["reread_bytes_mean"])
    rr_pct = (1.0 - rr_relay / rr_base) * 100.0
    bt_relay = float(by_task["build-log-triage"]["relay"]["reread_bytes_mean"])
    bt_base = float(by_task["build-log-triage"]["ablation_no_focus"]["reread_bytes_mean"])
    bt_pct = (1.0 - bt_relay / bt_base) * 100.0
    bill_cut = (1.0 - float(by_task["build-log-triage"]["relay"]["total_billed_tokens_mean"]) / float(by_task["build-log-triage"]["ablation_no_focus"]["total_billed_tokens_mean"])) * 100.0

    groups_c = [
        (120, "Overall Mean Re-Read (3 Tasks)", rr_relay, rr_base, rr_pct),
        (238, "build-log-triage Single-Task Re-Read", bt_relay, bt_base, bt_pct),
    ]
    for gy, gtitle, rv, bv, red_pct in groups_c:
        lines.append("  " + text_el(pc_x + 14, gy, gtitle, fill=t["text"], size=11, weight=700))
        lines.append("  " + text_el(pc_x + 14, gy + 21, "relay (--focus)", fill=t["emerald"], size=10.5, weight=700, mono=True))
        lines.append("  " + text_el(pc_x + 282, gy + 21, f"{round(rv):,} B  (-{red_pct:.1f}%)", fill=t["emerald"], size=10.5, weight=700, anchor="end", mono=True))
        lines.append(f'  <rect x="{pc_x + 14}" y="{gy + 27}" width="268" height="14" rx="3" fill="{t["track"]}"/>')
        lines.append(f'  <rect x="{pc_x + 14}" y="{gy + 27}" width="{max(5.0, 268.0 * rv / bv):.1f}" height="14" rx="3" fill="{t["emerald_fill"]}"/>')
        lines.append("  " + text_el(pc_x + 14, gy + 61, "no_focus / baselines", fill=t["text_sec"], size=10.5, mono=True))
        lines.append("  " + text_el(pc_x + 282, gy + 61, f"{round(bv):,} B", fill=t["rose"], size=10.5, weight=700, anchor="end", mono=True))
        lines.append(f'  <rect x="{pc_x + 14}" y="{gy + 67}" width="268" height="14" rx="3" fill="{t["rose_fill"]}"/>')

    lines.append(f'  <rect x="{pc_x + 14}" y="356" width="268" height="102" rx="8" fill="{t["sky_soft"]}" stroke="{t["sky_border"]}" stroke-width="1.2"/>')
    lines.append("  " + text_el(pc_x + 26, 378, "Bounded --focus Slice Contract", fill=t["sky"], size=11.5, weight=700))
    lines.append("  " + text_el(pc_x + 26, 400, "Streams <= 60 lines (<= 2 MiB scan cap)", fill=t["text"], size=10.5))
    lines.append("  " + text_el(pc_x + 26, 420, "Verifies exact slice_sha256 on resume", fill=t["text"], size=10.5))
    lines.append("  " + text_el(pc_x + 26, 440, f"Cuts build-log-triage billed by {bill_cut:.1f}%", fill=t["text_sec"], size=10.5, weight=600))

    lines.append("  " + text_el(w / 2, 493, f"Synthetic SWE benchmark: {n_tasks} tasks x {n_rep} paired seeds x {n_arms} arms = {tot} events (origin={summary['origin']}, usage_kind={summary['usage_kind']})", fill=t["text_muted"], size=10.2, anchor="middle"))
    lines.append("  " + text_el(w / 2, 509, "Offline deterministic replay: python3 -B bench/harness.py --mode replay", fill=t["text_muted"], size=10.2, anchor="middle", mono=True))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
