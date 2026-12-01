#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Banner and 60-second offline tamper-guard SVG diagram renderers."""

from __future__ import annotations

from _fig_i18n_zh import BANNER_ZH
from _fig_theme import THEMES, logo_mark, pill, svg_open, text_el


def render_banner(theme_name: str, lang: str = "en") -> str:
    is_zh = lang == "zh"
    t = THEMES[theme_name]
    w, h = 760, 116
    aria = BANNER_ZH["aria"] if is_zh else "Baton Relay banner"
    sub = (
        BANNER_ZH["subtitle"]
        if is_zh
        else "Proactive Clean-Window Handoff \u00b7 <= 4 KB Snapshot \u00b7 Full SHA-256 \u00b7 Cross-Platform \u00b7 Zero Dependencies"
    )
    lines: list[str] = [
        svg_open(w, h, aria),
        "  <defs>",
        '    <linearGradient id="bannerBg" x1="0" y1="0" x2="1" y2="1">',
        f'      <stop offset="0%" stop-color="{t["canvas"]}"/>',
        f'      <stop offset="100%" stop-color="{t["card"]}"/>',
        "    </linearGradient>",
        "  </defs>",
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="14" fill="url(#bannerBg)" stroke="{t["border"]}" stroke-width="1.5"/>',
    ]
    lines.extend("  " + ln for ln in logo_mark(22, 16, 0.65625, t["logo_border"]))
    lines.extend([
        "  " + text_el(128, 52, "Baton Relay", fill=t["text"], size=33, weight=750, extra='letter-spacing="-0.6"'),
        f'  <rect x="128" y="61" width="56" height="3" rx="1.5" fill="{t["sky_fill"]}"/>',
        f'  <rect x="188" y="61" width="32" height="3" rx="1.5" fill="{t["emerald_fill"]}"/>',
        "  " + text_el(
            128,
            86,
            sub,
            fill=t["text_sec"],
            size=11.2 if is_zh else 11.3,
            weight=500,
            zh=is_zh,
        ),
        "</svg>",
    ])
    return "\n".join(lines) + "\n"


def render_tamper_demo(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 920, 360
    lines: list[str] = [
        svg_open(w, h, "60-Second Offline Tamper-Guard Demo Flow"),
        f'  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{t["canvas"]}" stroke="{t["border"]}" stroke-width="1.5"/>',
        "  " + text_el(26, 33, "60-Second Offline Tamper-Guard Flow", fill=t["text"], size=16.5, weight=700),
        "  " + text_el(
            26,
            53,
            "Isolated temp Git worktree \u00b7 zero API calls \u00b7 fixed-HEAD drift guard and single-claim CAS",
            fill=t["text_sec"],
            size=11.5,
        ),
    ]
    lines.extend(
        "  " + ln
        for ln in pill(
            682, 16, 212, 26, "python3 -B baton.pyz demo",
            fill=t["card"], stroke=t["border"], text_fill=t["sky"], size=11, weight=600, mono=True,
        )
    )

    cards = [
        {
            "x": 26, "step": "STEP 1", "tag": "PACK", "accent": "sky",
            "cmd": "$ baton.pyz pack",
            "top_lines": ["<= 4096 B snapshot.md", "manifest.json (v1)", "Git HEAD + branch", "Full 64-hex SHA-256", "--focus slice digest"],
            "box": None,
            "footer": "status: ready (exit 0)",
        },
        {
            "x": 250, "step": "STEP 2", "tag": "TAMPER", "accent": "rose",
            "cmd": "$ baton.pyz resume",
            "top_lines": ["Mutate tracked file", "(Git HEAD unchanged)"],
            "box": ("BLOCKED", "ARTIFACT_DRIFT", "exit 4"),
            "footer": "status stays ready",
        },
        {
            "x": 474, "step": "STEP 3", "tag": "RESTORE", "accent": "emerald",
            "cmd": "$ baton.pyz resume",
            "top_lines": ["Restore exact bytes"],
            "box": ("VERIFIED (exit 0)", "128-bit fence:", "<<<BATON_UNTRUSTED_", "DATA:<nonce>...>>>"),
            "footer": "ready -> in_progress",
        },
        {
            "x": 698, "step": "STEP 4", "tag": "REPLAY", "accent": "amber",
            "cmd": "$ baton.pyz resume",
            "top_lines": ["Duplicate resume call", "(same handoff_id)"],
            "box": ("BLOCKED", "ALREADY_CLAIMED", "exit 7"),
            "footer": "single-claim enforced",
        },
    ]

    for idx, c in enumerate(cards):
        cx, cy, cw, ch = c["x"], 72, 198, 240
        acc = c["accent"]
        col = t[acc]
        soft = t[f"{acc}_soft"]
        bdr = t[f"{acc}_border"]
        lines.append(
            f'  <rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="10" fill="{t["card"]}" stroke="{bdr}" stroke-width="1.5"/>'
        )
        lines.extend("  " + ln for ln in pill(cx + 12, cy + 12, 54, 20, c["step"], fill=soft, stroke=bdr, text_fill=col, size=9.5, weight=700, rx=5))
        lines.append("  " + text_el(cx + cw - 12, cy + 26, c["tag"], fill=col, size=11, weight=700, anchor="end"))
        lines.append(f'  <line x1="{cx + 12}" y1="{cy + 40}" x2="{cx + cw - 12}" y2="{cy + 40}" stroke="{t["border_subtle"]}" stroke-width="1"/>')
        lines.append("  " + text_el(cx + 12, cy + 58, c["cmd"], fill=t["sky"], size=11, weight=600, mono=True))

        ly = cy + 80
        for row in c["top_lines"]:
            is_sub = row.startswith("(")
            lines.append("  " + text_el(cx + 12, ly, row, fill=t["text_muted"] if is_sub else t["text"], size=10.5 if is_sub else 11, mono=not is_sub and row.startswith("--")))
            ly += 19

        if c["box"] is not None:
            bx, by, bw, bh = cx + 12, cy + 124, cw - 24, 68
            lines.append(f'  <rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="7" fill="{soft}" stroke="{bdr}" stroke-width="1.2"/>')
            b_items = c["box"]
            if len(b_items) == 3:
                lines.append("  " + text_el(bx + bw / 2, by + 20, b_items[0], fill=col, size=11.5, weight=700, anchor="middle"))
                lines.append("  " + text_el(bx + bw / 2, by + 39, b_items[1], fill=t["text"], size=11, weight=700, anchor="middle", mono=True))
                lines.append("  " + text_el(bx + bw / 2, by + 57, b_items[2], fill=col, size=10.5, weight=600, anchor="middle", mono=True))
            else:
                lines.append("  " + text_el(bx + bw / 2, by + 16, b_items[0], fill=col, size=10.5, weight=700, anchor="middle"))
                lines.append("  " + text_el(bx + bw / 2, by + 31, b_items[1], fill=t["text_sec"], size=9.8, anchor="middle"))
                lines.append("  " + text_el(bx + bw / 2, by + 46, b_items[2], fill=t["text"], size=9.5, weight=600, anchor="middle", mono=True))
                lines.append("  " + text_el(bx + bw / 2, by + 59, b_items[3], fill=t["text"], size=9.5, weight=600, anchor="middle", mono=True))

        lines.extend("  " + ln for ln in pill(cx + 12, cy + ch - 38, cw - 24, 26, c["footer"], fill=soft, stroke=bdr, text_fill=col, size=10.5, weight=700, mono=True, rx=6))

        if idx < len(cards) - 1:
            ax0, ax1, ay = cx + cw + 4, cx + cw + 22, cy + ch / 2
            lines.append(f'  <line x1="{ax0}" y1="{ay:g}" x2="{ax1 - 5}" y2="{ay:g}" stroke="{t["text_muted"]}" stroke-width="2"/>')
            lines.append(f'  <polygon points="{ax1 - 6},{ay - 4:g} {ax1},{ay:g} {ax1 - 6},{ay + 4:g}" fill="{t["text_muted"]}"/>')

    lines.append(
        "  " + text_el(
            w / 2,
            339,
            "Zero files written inside target repository \u00b7 state and SQLite leases stay isolated in $BATON_STATE_DIR",
            fill=t["text_muted"],
            size=11,
            anchor="middle",
        )
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
