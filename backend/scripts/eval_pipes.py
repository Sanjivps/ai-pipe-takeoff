#!/usr/bin/env python
"""Accuracy report of pipe detection against the synthetic ground truth.

Runs, for every generated variant: extraction -> views (scale_views, or the truth views
with --truth-views) -> pipe labels (+ the set legend for multi-sheet sets) ->
``pipe_network.detect_pipes`` and compares the result with ``<variant>.truth.json``.

    backend/.venv/bin/python backend/scripts/eval_pipes.py                 # all vector variants
    backend/.venv/bin/python backend/scripts/eval_pipes.py plan_samestyle -v
    backend/.venv/bin/python backend/scripts/eval_pipes.py --raster samples/scan_set.pdf

Columns (LF-weighted over counted plan views; truth scale used for lengths):
  recall   share of truth LF covered by a detected pipe (parallel, within 0.3 text heights)
  system   share of truth LF covered by a pipe of the right system
  size     ... of the right size;   full: right system + size + new/existing
  keys3%   share of truth LF whose (system, size, existing) LF total is within 3 %
  LF err   (detected LF - truth LF) / truth LF;   FP: detected LF matching no truth pipe
  fittings detected/truth counts per type (types off by more than 10 % are marked *)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.pipe_helpers import (  # noqa: E402
    GENERATED,
    VECTOR_VARIANTS,
    analyze_variant,
    combine,
    fitting_errors,
    score_page,
)

_HDR = f"{'variant / sheet':24s} {'truthLF':>8s} {'recall':>7s} {'system':>7s} {'size':>7s} {'full':>7s} " \
       f"{'keys3%':>7s} {'LF err':>7s} {'FP':>6s} {'time':>6s}  fittings (det/truth)"


def _fmt_fit(truth: dict, det: dict) -> str:
    bad = fitting_errors(truth, det)
    parts = []
    for k in sorted(set(truth) | set(det)):
        mark = "*" if k in bad else ""
        parts.append(f"{k}{mark} {det.get(k, 0)}/{truth.get(k, 0)}")
    return ", ".join(parts)


def _row(name: str, m: dict, seconds: float) -> str:
    return (f"{name:24s} {m['truth_lf']:8.1f} {m['recall']:7.1%} {m['sys_acc']:7.1%} {m['size_acc']:7.1%} "
            f"{m['full_acc']:7.1%} {m['keys_within_3pct']:7.1%} {m['lf_err']:+7.1%} {m['fp_ratio']:6.1%} "
            f"{seconds:5.2f}s  {_fmt_fit(m['truth_fittings'], m['det_fittings'])}")


def evaluate(names: list[str], truth_views: bool, verbose: bool, directory: Path) -> int:
    print(_HDR)
    for name in names:
        runs = analyze_variant(name, directory, use_truth_views=truth_views)
        metrics = [score_page(r) for r in runs]
        for r, m in zip(runs, metrics):
            if verbose and m.get("counted"):
                print(_row(f"  {m['sheet']}", m, r.seconds))
                keys = sorted(set(m["truth_lf_by_key"]) | set(m["det_lf_by_key"]))
                for k in keys:
                    t, d = m["truth_lf_by_key"].get(k, 0.0), m["det_lf_by_key"].get(k, 0.0)
                    flag = "" if t and abs(d - t) <= 0.03 * t else "  <--"
                    print(f"      {k:22s} truth {t:8.2f}  det {d:8.2f}{flag}")
                for w in m["warnings"]:
                    print(f"      ! {w}")
        tot = combine(metrics)
        secs = sum(r.seconds for r in runs)
        if tot:
            tot.setdefault("keys_within_3pct", tot.get("keys_within_3pct_set", 0.0))
            print(_row(name, tot, secs))
        else:
            print(f"{name:24s} (no counted views)  {secs:.2f}s")
    return 0


def raster_check(paths: list[str]) -> int:
    from app.pipeline.pdf_extract import PDF_LOCK, extract_page, open_pdf
    from app.pipeline.pipe_network import detect_pipes

    for p in paths:
        with PDF_LOCK, open_pdf(p) as doc:
            t0 = time.perf_counter()
            n_pipes = 0
            warns = set()
            for i in range(doc.page_count):
                pd = extract_page(doc.load_page(i), i)
                res = detect_pipes(pd, [], [])
                n_pipes += len(res.pipes)
                warns.update(res.warnings)
            print(f"{p}: {doc.page_count} pages, {n_pipes} pipes, {time.perf_counter() - t0:.2f}s; "
                  f"warnings: {sorted(warns)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", help=f"variants (default: {' '.join(VECTOR_VARIANTS)})")
    ap.add_argument("--truth-views", action="store_true", help="use the truth views instead of scale_views")
    ap.add_argument("-v", "--verbose", action="store_true", help="per-sheet rows and LF by key")
    ap.add_argument("--dir", type=Path, default=GENERATED, help="directory with <variant>.pdf + .truth.json")
    ap.add_argument("--raster", nargs="+", metavar="PDF", help="only check that raster PDFs return fast and empty")
    args = ap.parse_args(argv)
    if args.raster:
        return raster_check(args.raster)
    return evaluate(args.names or list(VECTOR_VARIANTS), args.truth_views, args.verbose, args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
