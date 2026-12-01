#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Cross-platform architecture and v0.1.0 honest verification matrix SVG renderer."""

from __future__ import annotations

from _fig_theme import THEMES, pill, svg_open, text_el


def render_cross_platform(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 960, 480
    lines: list[str] = [
        svg_open(w, h, "Cross-Platform Architecture and v0.1.0 Verification Matrix"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(24, 30, "Cross-Platform Architecture & v0.1.0 Honest Verification Matrix", fill=t["text"], size=16.0, weight=700),
        "  " + text_el(24, 49, "One stdlib-only core (baton.pyz) across 4 host tiers, separating live-verified hosts from offline contracts", fill=t["text_sec"], size=11.0),
    ]

    # Layer 1: Deterministic Core
    lines.append(f'  <rect x="24" y="64" width="912" height="86" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>')
    lines.extend("  " + ln for ln in pill(36, 74, 178, 20, "SHARED STDLIB-ONLY CORE", fill=t["sky_soft"], stroke=t["sky_border"], text_fill=t["sky"], size=9.2, weight=700, rx=5))
    lines.append("  " + text_el(224, 88, "src/baton_core/ -> dist/baton.pyz · Python 3.10+ · <= 4096 B snapshots · 0 repo files", fill=t["text_sec"], size=10.2, mono=True))

    chips = [
        ("baton_core & 4-Domain CAS", "Full SHA-256 · SQLite WAL leases", t["sky"]),
        ("Unified Q/I/C/M Policy", "hard = min(Q, K(U - M - 1))", t["emerald"]),
        ("T2 In-Hop Watchdog", "Wall / idle / watermark + tree kill", t["amber"]),
        ("128-Bit Untrusted Fence", "Passive data · ANSI/BiDi sanitized", t["slate"]),
    ]
    for idx, (ctitle, csub, col) in enumerate(chips):
        cx = 36 + idx * 225
        lines.append(f'  <rect x="{cx}" y="102" width="213" height="39" rx="7" fill="{t["canvas"]}" stroke="{t["border_subtle"]}" stroke-width="1.1"/>')
        lines.append("  " + text_el(cx + 10, 118, ctitle, fill=col, size=10.3, weight=700))
        lines.append("  " + text_el(cx + 10, 134, csub, fill=t["text_sec"], size=9.4, mono=True))

    # Connectors Layer 1 -> Layer 2
    for idx in range(4):
        ax = 133.5 + idx * 231
        lines.append(f'  <line x1="{ax:g}" y1="150" x2="{ax:g}" y2="167" stroke="{t["text_muted"]}" stroke-width="1.6"/>')
        lines.append(f'  <polygon points="{ax - 4:g},163 {ax:g},170 {ax + 4:g},163" fill="{t["text_muted"]}"/>')

    # Layer 2: Four Host Adapter Tiers
    tiers = [
        ("NATIVE PLUGIN", "emerald", "Antigravity Plugin", "dist/antigravity-plugin.zip", ["5 lifecycle hooks + Connect RPC", "Loopback auth & reconciliation", "agy plugin validate --strict OK"]),
        ("T2 OUTER LOOP", "sky", "T2 Runner + Watchdog", "dist/universal-skill/baton-relay.zip", ["t2_loop.py + t2_watchdog.py", "Codex CLI, dsh & Claude Code", "Pre-emit signal + fresh relay"]),
        ("T1 HOOKS", "amber", "Lifecycle Advisory Hooks", "adapters/universal/t1_hooks.py", ["Claude Code (PreToolUse/Stop)", "Gemini CLI (AfterModel/Tool)", "Permission-neutral injection"]),
        ("T0 FALLBACK", "slate", "Structural CLI Fallback", "baton.py / baton.pyz CLI", ["Cursor · OpenCode · Cline", "exit_gate / 12 rounds / 128 KiB", "shared-128k / shared-64k"]),
    ]
    for idx, (tag, acc, title, pkg, bullets) in enumerate(tiers):
        tx = 24 + idx * 231
        col, soft, bdr = t[acc], t[f"{acc}_soft"] if f"{acc}_soft" in t else t["card_alt"], t[f"{acc}_border"] if f"{acc}_border" in t else t["border"]
        lines.append(f'  <rect x="{tx}" y="170" width="219" height="122" rx="9" fill="{t["card"]}" stroke="{bdr}" stroke-width="1.3"/>')
        lines.extend("  " + ln for ln in pill(tx + 12, 180, 108, 19, tag, fill=soft, stroke=bdr, text_fill=col, size=9.0, weight=700, rx=5))
        lines.append("  " + text_el(tx + 12, 216, title, fill=t["text"], size=11.5, weight=700))
        lines.append("  " + text_el(tx + 12, 232, pkg, fill=col, size=9.0, weight=600, mono=True))
        for bi, bline in enumerate(bullets):
            lines.append("  " + text_el(tx + 12, 250 + bi * 15, bline, fill=t["text_sec"], size=9.6))

    # Layer 3: Honest Verification Status Matrix
    lines.append(f'  <rect x="24" y="306" width="912" height="142" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1.3"/>')
    lines.append("  " + text_el(38, 326, "v0.1.0 Honest Verification Boundary", fill=t["text"], size=11.8, weight=700))
    lines.append("  " + text_el(922, 326, "Live-Verified hosts strictly separated from offline contracts & structural fallback", fill=t["text_muted"], size=9.8, anchor="end"))

    statuses = [
        ("LIVE-VERIFIED (CORE 3)", "emerald", ["Antigravity (agy 1.5.15)", "Codex CLI & Desktop (inclusive)", "DeepSeek dsh CLI & Desktop (excl.)"], "108 CLI trials + 6-client parity"),
        ("LIVE-VERIFIED (CLAUDE)*", "emerald", ["Claude Code 2.1.330 (Plan OAuth)", "C0-C4 hooks + R3 2-hop T2 PASS", "40.8k/47.6k T1/T2 + MAX_PATH OK"], "Live T1/T2 verified · Q=120K cap"),
        ("OFFLINE CONTRACTS (PENDING)", "sky", ["Gemini CLI (AfterModel)", "gemini-1m (separate_input)", "Persists promptTokenCount"], "Contracts green · live pending"),
        ("T0 STRUCTURAL FALLBACK", "slate", ["Cursor / OpenCode / Cline", 'confidence: "unknown" telemetry', "No verified T1 host hooks"], "Manual CLI + exit_gate triggers"),
    ]
    for idx, (badge, acc, items, foot) in enumerate(statuses):
        sx = 36 + idx * 225
        col = t[acc]
        soft = t[f"{acc}_soft"] if f"{acc}_soft" in t else t["card_alt"]
        bdr = t[f"{acc}_border"] if f"{acc}_border" in t else t["border"]
        lines.append(f'  <rect x="{sx}" y="336" width="213" height="101" rx="8" fill="{t["canvas"]}" stroke="{bdr}" stroke-width="1.3"/>')
        lines.extend("  " + ln for ln in pill(sx + 10, 344, 193, 20, badge, fill=soft, stroke=bdr, text_fill=col, size=8.9, weight=700, rx=5))
        for ii, iline in enumerate(items):
            lines.append("  " + text_el(sx + 12, 380 + ii * 14, iline, fill=t["text"] if ii == 0 else t["text_sec"], size=9.6, weight=600 if ii == 0 else 400))
        lines.append("  " + text_el(sx + 12, 427, foot, fill=col, size=9.1, weight=700))

    lines.append("  " + text_el(w / 2, 466, "* Claude Code v2.1.330 live boundaries: C2 Read(limit=60) passthrough (C0 covers injection); Stop ext keys outcome=success; 1M locks Q=120K.", fill=t["text_muted"], size=9.6, anchor="middle"))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
