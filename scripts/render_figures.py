#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic zero-dependency SVG figure generator and --check verifier."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from _fig_benchmark import render_benchmark  # noqa: E402
from _fig_benchmark_highlights import render_benchmark_highlights  # noqa: E402
from _fig_clean_window import render_clean_window  # noqa: E402
from _fig_cross_platform import render_cross_platform  # noqa: E402
from _fig_diagrams import render_banner, render_tamper_demo  # noqa: E402
from _fig_four_ai_robustness import render_four_ai_robustness  # noqa: E402
from _fig_live_benchmarks import render_live_benchmarks  # noqa: E402
from _fig_mechanism_flow import render_mechanism_flow  # noqa: E402
from _fig_optimization_bounds import render_optimization_bounds  # noqa: E402
from _fig_theme import load_summary  # noqa: E402
from _fig_three_pillars import render_three_pillars  # noqa: E402
from _fig_token_savings import render_token_savings  # noqa: E402
from _fig_vs_comparison import render_vs_comparison  # noqa: E402
from _fig_worst_case import render_worst_case  # noqa: E402


def build_all_figures(summary_path: Path, live_summary_path: Path | None = None) -> dict[str, bytes]:
    """Render all light and dark SVG figures deterministically as LF UTF-8 bytes."""
    summary = load_summary(summary_path)
    live_path = live_summary_path or (summary_path.parent / "live_summary_v1.json")
    live_summary = load_summary(live_path)
    figures: dict[str, bytes] = {}
    for theme in ("light", "dark"):
        figures[f"banner-{theme}.svg"] = render_banner(theme).encode("utf-8")
        figures[f"banner-zh-{theme}.svg"] = render_banner(theme, lang="zh").encode("utf-8")
        figures[f"fig-clean-window-{theme}.svg"] = render_clean_window(theme, summary).encode("utf-8")
        figures[f"fig-clean-window-zh-{theme}.svg"] = render_clean_window(theme, summary, lang="zh").encode("utf-8")
        figures[f"fig-three-pillars-{theme}.svg"] = render_three_pillars(theme).encode("utf-8")
        figures[f"fig-three-pillars-zh-{theme}.svg"] = render_three_pillars(theme, lang="zh").encode("utf-8")
        figures[f"fig-vs-comparison-{theme}.svg"] = render_vs_comparison(theme).encode("utf-8")
        figures[f"fig-vs-comparison-zh-{theme}.svg"] = render_vs_comparison(theme, lang="zh").encode("utf-8")
        figures[f"fig-token-savings-{theme}.svg"] = render_token_savings(theme, summary, live_summary).encode("utf-8")
        figures[f"fig-token-savings-zh-{theme}.svg"] = render_token_savings(theme, summary, live_summary, lang="zh").encode("utf-8")
        figures[f"fig-mechanism-flow-{theme}.svg"] = render_mechanism_flow(theme).encode("utf-8")
        figures[f"fig-mechanism-flow-zh-{theme}.svg"] = render_mechanism_flow(theme, lang="zh").encode("utf-8")
        figures[f"fig-tamper-demo-{theme}.svg"] = render_tamper_demo(theme).encode("utf-8")
        figures[f"fig-four-ai-robustness-{theme}.svg"] = render_four_ai_robustness(theme, live_summary).encode("utf-8")
        figures[f"fig-four-ai-robustness-zh-{theme}.svg"] = render_four_ai_robustness(theme, live_summary, lang="zh").encode("utf-8")
        figures[f"fig-benchmark-highlights-{theme}.svg"] = render_benchmark_highlights(theme, summary, live_summary).encode("utf-8")
        figures[f"fig-benchmark-highlights-zh-{theme}.svg"] = render_benchmark_highlights(theme, summary, live_summary, lang="zh").encode("utf-8")
        figures[f"fig-optimization-bounds-{theme}.svg"] = render_optimization_bounds(theme, live_summary).encode("utf-8")
        figures[f"fig-optimization-bounds-zh-{theme}.svg"] = render_optimization_bounds(theme, live_summary, lang="zh").encode("utf-8")
        figures[f"fig-live-benchmarks-{theme}.svg"] = render_live_benchmarks(theme, live_summary).encode("utf-8")
        figures[f"fig-worst-case-vs-auto-{theme}.svg"] = render_worst_case(theme, live_summary).encode("utf-8")
        figures[f"fig-cross-platform-{theme}.svg"] = render_cross_platform(theme).encode("utf-8")
        figures[f"fig-benchmark-{theme}.svg"] = render_benchmark(theme, summary).encode("utf-8")
    return dict(sorted(figures.items()))


def check_figures(out_dir: Path, expected: dict[str, bytes]) -> list[str]:
    """Verify every committed SVG matches the deterministic render byte-for-byte."""
    errors: list[str] = []
    if not out_dir.is_dir():
        return [f"Missing output directory: {out_dir}"]
    for name, exp_bytes in expected.items():
        fp = out_dir / name
        if not fp.is_file() or fp.is_symlink():
            errors.append(f"Missing or invalid SVG: {fp}")
            continue
        actual = fp.read_bytes()
        if actual != exp_bytes:
            errors.append(
                f"Byte mismatch for {name}: expected {len(exp_bytes)} B, got {len(actual)} B"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Render or verify deterministic baton-relay SVG figures")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root path")
    parser.add_argument("--summary", type=Path, default=None, help="Path to summary_v1.json")
    parser.add_argument("--live-summary", type=Path, default=None, help="Path to live_summary_v1.json")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (default: docs/assets)")
    parser.add_argument("--check", action="store_true", help="Verify committed SVGs match byte-for-byte")
    args = parser.parse_args(argv)

    repo_res = args.repo_root.resolve()
    summary_path = (args.summary or (repo_res / "bench" / "results" / "summary_v1.json")).resolve()
    live_path = (args.live_summary or (repo_res / "bench" / "results" / "live_summary_v1.json")).resolve()
    out_dir = (args.out_dir or (repo_res / "docs" / "assets")).resolve()

    expected = build_all_figures(summary_path, live_path)
    if args.check:
        errors = check_figures(out_dir, expected)
        if errors:
            for err in errors:
                sys.stderr.write(f"[FAIL] {err}\n")
            return 1
        print(f"[OK] Verified {len(expected)} deterministic SVG figures in {out_dir}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, raw in expected.items():
        (out_dir / name).write_bytes(raw)
    print(f"[OK] Rendered {len(expected)} deterministic SVG figures to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
