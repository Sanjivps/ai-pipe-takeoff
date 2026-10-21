#!/usr/bin/env python
"""Fail when the synthetic accuracy report regresses against the committed baseline (CI).

    backend/.venv/bin/python backend/scripts/check_accuracy.py            # run evaluate.py, compare
    backend/.venv/bin/python backend/scripts/check_accuracy.py --update   # accept the current numbers
    backend/.venv/bin/python backend/scripts/check_accuracy.py --rows rows.json   # compare saved rows

Runs every variant of ``scripts/evaluate.py`` (the real pipeline behind the HTTP API, LLM
off) and compares each row with ``scripts/accuracy_baseline.json``. A variant regresses when

* |LF err| grows, or recall / system / size / fixture precision / fixture recall drop, or the
  false-positive share grows, by more than ``--tolerance`` percentage points (default 0.5);
* fewer views get the right scale, or the fitting count moves further from the truth;
* a value the baseline measured turns into "no scale" / "manual", or a baseline variant
  disappears.

Improvements never fail; run with ``--update`` and commit the baseline to lock them in (and
to add new variants). A Markdown table goes to ``$GITHUB_STEP_SUMMARY`` when set.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "accuracy_baseline.json"
METRICS = ("lf_err", "recall", "system", "size", "fp", "scale", "fittings", "fixtures")


def _pct(value: str) -> Optional[float]:
    m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)%\s*", value or "")
    return float(m.group(1)) if m else None


def _ratio(value: str) -> Optional[tuple[int, int]]:
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", value or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _pr(value: str) -> Optional[tuple[float, float]]:
    parts = [p.strip() for p in (value or "").split("/")]
    if len(parts) != 2:
        return None
    p = 100.0 if parts[0] == "–" else _pct(parts[0])  # "– / 0.0%": no fixtures detected
    r = _pct(parts[1])
    return None if p is None or r is None else (p, r)


def compare_value(metric: str, base: str, cur: str, tol: float) -> Optional[str]:
    """A sentence when ``cur`` is worse than ``base``, else None."""
    if base == cur:
        return None
    if metric in ("lf_err", "recall", "system", "size", "fp"):
        b, c = _pct(base), _pct(cur)
        if b is None:
            return None  # baseline had no number ("manual", "no scale", "–"): nothing to keep
        if c is None:
            return f"{metric} was {base}, now {cur!r}"
        worse = {"lf_err": abs(c) - abs(b), "fp": c - b}.get(metric, b - c)
        return f"{metric} {base} -> {cur}" if worse > tol else None
    if metric in ("scale", "fittings"):
        b, c = _ratio(base), _ratio(cur)
        if b is None:
            return None
        if c is None:
            return f"{metric} was {base}, now {cur!r}"
        if metric == "scale":
            return f"scale {base} -> {cur}" if c[0] < b[0] else None
        return f"fittings {base} -> {cur}" if abs(c[0] - c[1]) > abs(b[0] - b[1]) else None
    if metric == "fixtures":
        b, c = _pr(base), _pr(cur)
        if b is None:
            return None
        if c is None:
            return f"fixtures was {base}, now {cur!r}"
        if b[0] - c[0] > tol or b[1] - c[1] > tol:
            return f"fixtures P/R {base} -> {cur}"
    return None


def compare(baseline: dict[str, dict[str, str]], current: dict[str, dict[str, str]], tol: float) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    notes: list[str] = []
    for name, base in baseline.items():
        cur = current.get(name)
        if cur is None:
            problems.append(f"{name}: missing from the report")
            continue
        for metric in METRICS:
            msg = compare_value(metric, base.get(metric, ""), cur.get(metric, ""), tol)
            if msg:
                problems.append(f"{name}: {msg}")
            elif base.get(metric) != cur.get(metric):
                notes.append(f"{name}: {metric} {base.get(metric)} -> {cur.get(metric)}")
    for name in current.keys() - baseline.keys():
        notes.append(f"{name}: new variant (not in the baseline; --update adds it)")
    return problems, notes


def run_rows(names: list[str]) -> dict[str, dict[str, str]]:
    sys.path.insert(0, str(HERE))
    import logging

    import evaluate  # noqa: E402  (backend/scripts/evaluate.py)

    logging.disable(logging.WARNING)
    rows, _notes = evaluate.evaluate(names or list(evaluate.ALL_VARIANTS), False)
    return {r["name"]: {k: r.get(k, "") for k in ("truth_lf", *METRICS)} for r in rows if not r["name"].startswith(" ")}


def summary_table(baseline: dict, current: dict, problems: list[str]) -> str:
    bad = {p.split(":", 1)[0] for p in problems}
    lines = ["| Variant | " + " | ".join(METRICS) + " | |", "|---" * (len(METRICS) + 2) + "|"]
    for name in sorted(set(baseline) | set(current)):
        cur = current.get(name, {})
        lines.append(f"| {name} | " + " | ".join(cur.get(m, "–") or "–" for m in METRICS)
                     + f" | {'REGRESSED' if name in bad else 'ok'} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", help="variants (default: all of evaluate.py)")
    ap.add_argument("--baseline", type=Path, default=BASELINE)
    ap.add_argument("--tolerance", type=float, default=0.5, help="percentage points (default 0.5)")
    ap.add_argument("--update", action="store_true", help="write the current numbers as the new baseline")
    ap.add_argument("--rows", type=Path, help="compare these saved rows instead of running evaluate.py")
    ap.add_argument("--save-rows", type=Path, help="also save the measured rows (JSON) here")
    args = ap.parse_args(argv)

    current = json.loads(args.rows.read_text()) if args.rows else run_rows(args.names)
    if args.save_rows:
        args.save_rows.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.update:
        merged = {**(json.loads(args.baseline.read_text()) if args.baseline.exists() and args.names else {}), **current}
        args.baseline.write_text(json.dumps(merged, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {args.baseline} ({len(merged)} variants)")
        return 0

    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    if args.names:
        baseline = {k: v for k, v in baseline.items() if k in args.names}
    problems, notes = compare(baseline, current, args.tolerance)
    table = summary_table(baseline, current, problems)
    print(table)
    for n in notes:
        print(f"  note: {n}")
    for p in problems:
        print(f"  REGRESSION: {p}")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write("## Accuracy vs baseline\n\n" + table + "\n\n")
            f.write("".join(f"* REGRESSION: {p}\n" for p in problems) + "".join(f"* {n}\n" for n in notes))
    if problems:
        print(f"\n{len(problems)} regression(s) against {args.baseline.name}. If intended, run with --update and commit it.")
        return 1
    print(f"\nno regressions against {args.baseline.name} ({len(baseline)} variants)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
