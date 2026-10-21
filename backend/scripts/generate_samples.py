#!/usr/bin/env python
"""Generate the synthetic vector drawing sets + ground truth used by the test-suite.

    backend/.venv/bin/python backend/scripts/generate_samples.py              # all variants
    backend/.venv/bin/python backend/scripts/generate_samples.py set_basic    # just one
    backend/.venv/bin/python backend/scripts/generate_samples.py --out /tmp/x --list

Defaults to writing into backend/tests/fixtures/generated/ (committed files). Output is
deterministic, so regenerating must not change committed files (tests enforce it).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.fixtures.synth import VARIANTS, build_variant  # noqa: E402

DEFAULT_OUT = BACKEND / "tests" / "fixtures" / "generated"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", help="variant names (default: all)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output directory (default: {DEFAULT_OUT})")
    ap.add_argument("--list", action="store_true", help="list variants and exit")
    args = ap.parse_args(argv)
    if args.list:
        for v in VARIANTS.values():
            print(f"{v.name:16s} {v.description}")
        return 0
    unknown = [n for n in args.names if n not in VARIANTS]
    if unknown:
        ap.error(f"unknown variant(s): {', '.join(unknown)}; choose from {', '.join(VARIANTS)}")
    t0 = time.perf_counter()
    for name in args.names or list(VARIANTS):
        t = time.perf_counter()
        pdf = build_variant(name, args.out)
        print(f"{name:16s} {pdf.stat().st_size / 1024:8.0f} KB  {time.perf_counter() - t:5.2f} s  -> {pdf}")
    print(f"done in {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
