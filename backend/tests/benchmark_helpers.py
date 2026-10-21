"""Helpers for the manual-takeoff comparison tests: a takeoff built from the ground truth,
the synthetic manual takeoffs and their expected outcome."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.schemas import Takeoff, TakeoffLine, TakeoffSummary

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MANUAL = FIXTURES / "manual_takeoffs"
TRUTH = FIXTURES / "generated" / "set_basic.truth.json"


def expected() -> dict:
    return json.loads((MANUAL / "expected.json").read_text())


def manual_files() -> list[str]:
    return list(expected()["files"])


def line(category: str, qty: float, *, system: Optional[str] = None, size: Optional[float] = None,
         item: Optional[str] = None, existing: bool = False, tag: Optional[str] = None,
         by_sheet: Optional[dict[str, float]] = None, material: Optional[str] = None) -> TakeoffLine:
    unit = "LF" if category == "pipe" else "EA"
    return TakeoffLine(
        category=category, system=system, description=f"{category} {system or ''} {item or ''}".strip(),
        item_type=item, size_in=size, quantity=qty, unit=unit, quantity_with_waste=qty, existing=existing, tag=tag,
        sheets=sorted(by_sheet or {}), by_sheet=by_sheet or {}, material=material,
    )


def takeoff(lines: list[TakeoffLine], warnings: Optional[list[str]] = None) -> Takeoff:
    return Takeoff(
        project_id="p", generated_at=datetime.now(timezone.utc), lines=lines, summary=TakeoffSummary(),
        warnings=warnings or [],
    )


def truth_takeoff() -> Takeoff:
    """What a perfect detector would report for set_basic: counted plan views, new work."""
    truth = json.loads(TRUTH.read_text())
    pipe: dict = defaultdict(float)
    fit: dict = defaultdict(int)
    fix: dict = defaultdict(int)
    for page in truth["pages"]:
        for p in page["pipes"]:
            if p["counted"] and not p["existing"]:
                pipe[(p["system"], float(p["size_in"]))] += p["length_ft"]
        for f in page["fittings"]:
            if f["counted"] and not f["existing"]:
                fit[(f["system"], f["type"], float(f["size_in"]))] += 1
        for f in page["fixtures"]:
            if f["counted"]:
                fix[(f["type"], f["tag"])] += 1
    lines = [line("pipe", round(lf, 2), system=s, size=z) for (s, z), lf in pipe.items()]
    lines += [line("fitting", n, system=s, item=t, size=z) for (s, t, z), n in fit.items()]
    lines += [line("fixture", n, item=t, tag=tag) for (t, tag), n in fix.items()]
    return takeoff(lines)
