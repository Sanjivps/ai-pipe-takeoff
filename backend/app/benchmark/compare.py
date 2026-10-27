"""Compare the project takeoff with an estimator's manual takeoff.

Rows are keyed by ``(category, system, item type, size, existing)``:

* **pipe** — LF by system and size (a manual line without a system is compared with our
  unclassified pipe, ``UNKNOWN``);
* **fitting** — EA by type and size, per system when most manual fitting lines name one,
  otherwise across systems (estimators often list fittings without a system);
* **valve** — EA by size, same rule for the system;
* **fixture** — EA by fixture type.

Hangers are not compared (the takeoff derives them from pipe length), nor are computed
couplings unless the manual takeoff lists couplings, nor the vertical pipe, riser-only
fittings and VTRs read from single-storey riser diagrams (``app.takeoff.vertical_drops``,
heights assumed until entered) unless the manual takeoff lists vertical pipe. Each row gets a
status: ``match`` (within tolerance), ``over`` / ``under`` (ours more / less than the
manual takeoff), ``missing`` (only in the manual takeoff) or ``extra`` (only in ours).

Pure functions over schema objects; no DB access.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional, Sequence

from app.schemas import Takeoff, TakeoffLine
from app.takeoff import vertical_drops
from app.schemas_audit import ItemRef
from app.schemas_benchmark import (
    AcceptanceCheck,
    BenchmarkSettings,
    Comparison,
    ComparisonRow,
    ComparisonTotal,
    CorrectionEffort,
    ManualLine,
    ManualRef,
)
from app.benchmark.parse import REASONS
from app.systems import FITTING_TYPES, FIXTURE_TYPES, SYSTEMS, VALVE_TYPES, size_label

CATEGORY_ORDER = ("pipe", "fitting", "valve", "fixture")
CATEGORY_LABELS = {"pipe": "Pipe", "fitting": "Fittings", "valve": "Valves", "fixture": "Fixtures"}
STATUS_ORDER = ("match", "over", "under", "missing", "extra")
STATUS_LABELS = {
    "match": "Match",
    "over": "Over",
    "under": "Under",
    "missing": "Only in manual",
    "extra": "Only in takeoff",
}
_SYSTEM_RANK = {code: i for i, code in enumerate(SYSTEMS)}
_FITTING_RANK = {code: i for i, code in enumerate(FITTING_TYPES)}
_FIXTURE_RANK = {code: i for i, code in enumerate(FIXTURE_TYPES)}
#: Share of manual fitting / valve lines that must name a system for a per-system comparison.
BY_SYSTEM_MIN_SHARE = 0.5

Key = tuple[str, Optional[str], Optional[str], Optional[float], bool]


def system_name(code: Optional[str]) -> Optional[str]:
    if code is None:
        return None
    s = SYSTEMS.get(code)
    return s.name if s else code


def fitting_name(code: Optional[str]) -> str:
    if not code:
        return "Fitting"
    return FITTING_TYPES.get(code, code.replace("_", " ").capitalize())


def fixture_name(code: Optional[str]) -> str:
    if not code:
        return "Fixture"
    f = FIXTURE_TYPES.get(code)
    return f.name if f else code.replace("_", " ").capitalize()


def item_name(category: str, item_type: Optional[str]) -> Optional[str]:
    if category == "fitting":
        return fitting_name(item_type)
    if category == "fixture":
        return fixture_name(item_type)
    if category == "valve":
        return "Valve"
    return None


def key_string(key: Key) -> str:
    category, system, item_type, size, existing = key
    size_s = "" if size is None else f"{size:g}"
    return f"{category}|{system or '*'}|{item_type or ''}|{size_s}|{'E' if existing else 'N'}"


def _clean_size(size: Optional[float]) -> Optional[float]:
    if size is None or not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0:
        return None
    return round(float(size), 4)


def _in_sentence(name: str) -> str:
    """A type name after a size or "Existing": 'Tee' -> 'tee', 'Water closet' -> 'water closet';
    an acronym keeps its case ('P/T port', 'WC')."""
    if len(name) > 1 and name[0].isupper() and not (name[1].isupper() or name[1] == "/"):
        return name[0].lower() + name[1:]
    return name


def row_label(category: str, system: Optional[str], item_type: Optional[str], size: Optional[float], existing: bool) -> str:
    """'2" Domestic Cold Water', '1/2" tee — Domestic Hot Water', '3/4" valve', 'Floor drain',
    'Existing 4" wye': the type is lower case after a size, as in '1/2" 90° elbow' (system
    names are proper names and keep their case)."""
    size_text = size_label(size)
    proper = False  # the label starts with a system name
    if category == "pipe":
        name = system_name(system)
        if name:
            label = f"{size_text} {name}" if size_text else f"{name}, no size"
            proper = not size_text
        else:  # no system ("No system" rows)
            label = f"{size_text} pipe, no system" if size_text else "Pipe, no system, no size"
    elif category == "fitting":
        name = fitting_name(item_type)
        label = f"{size_text} {_in_sentence(name)}" if size_text else name
    elif category == "valve":
        label = f"{size_text} valve" if size_text else "Valve, no size"
    else:
        label = fixture_name(item_type)
    if category in ("fitting", "valve") and system:
        label = f"{label} — {system_name(system)}"
    if existing:
        label = f"Existing {label if proper else _in_sentence(label)}"
    return label


# ----------------------------------------------------------------------- tolerance

@dataclass(frozen=True)
class Tolerance:
    pct: float
    abs: float = 0.0

    def describe(self, unit: str) -> str:
        if self.abs > 0 and self.pct > 0:
            return f"±{self.pct:g}% or ±{self.abs:g} {unit}"
        if self.pct > 0:
            return f"±{self.pct:g}%"
        if self.abs > 0:
            return f"±{self.abs:g} {unit}"
        return "exact"


def tolerance_for(category: str, settings: BenchmarkSettings) -> Tolerance:
    if category == "pipe":
        return Tolerance(settings.pipe_tolerance_pct, settings.pipe_tolerance_lf)
    if category == "fitting":
        return Tolerance(settings.fitting_tolerance_pct)
    if category == "valve":
        return Tolerance(settings.valve_tolerance_pct)
    return Tolerance(settings.fixture_tolerance_pct)


def status_of(ours: float, theirs: float, tol: Tolerance) -> str:
    if theirs <= 1e-9 and ours <= 1e-9:
        return "match"
    if theirs <= 1e-9:
        return "extra"
    if ours <= 1e-9:
        return "missing"
    diff = ours - theirs
    if abs(diff) <= max(theirs * tol.pct / 100.0, tol.abs) + 1e-6:
        return "match"
    return "over" if diff > 0 else "under"


def pct_of(diff: float, theirs: float) -> Optional[float]:
    return round(100.0 * diff / theirs, 1) if theirs > 1e-9 else None


# ------------------------------------------------------------------------ building

@dataclass
class _Acc:
    ours: float = 0.0
    theirs: float = 0.0
    our_sheets: dict[str, float] = field(default_factory=dict)
    our_descriptions: list[str] = field(default_factory=list)
    our_materials: set[str] = field(default_factory=set)
    our_items: dict[str, ItemRef] = field(default_factory=dict)
    refs: list[ManualRef] = field(default_factory=list)
    manual_materials: list[str] = field(default_factory=list)


def effective_include_existing(lines: Iterable[ManualLine], settings: BenchmarkSettings, project_default: bool) -> bool:
    """The setting when given; otherwise on when the manual takeoff lists existing work."""
    if settings.include_existing is not None:
        return bool(settings.include_existing)
    if any(line.existing and line.compared for line in lines):
        return True
    return bool(project_default)


def granularity(lines: Sequence[ManualLine]) -> dict[str, str]:
    """``"system"`` or ``"all"`` per fitting / valve category (see module docstring)."""
    out: dict[str, str] = {}
    for cat in ("fitting", "valve"):
        cat_lines = [line for line in lines if line.compared and line.category == cat]
        if not cat_lines:
            out[cat] = "system"
            continue
        named = sum(1 for line in cat_lines if line.system)
        out[cat] = "system" if named / len(cat_lines) >= BY_SYSTEM_MIN_SHARE else "all"
    return out


def _our_key(line: TakeoffLine, gran: dict[str, str]) -> Optional[Key]:
    size = _clean_size(line.size_in)
    if line.category == "pipe":
        return ("pipe", line.system or "UNKNOWN", None, size, bool(line.existing))
    if line.category == "fitting":
        cat = "valve" if line.item_type in VALVE_TYPES else "fitting"  # ball / gate / check ... valves too
        system = (line.system or "UNKNOWN") if gran[cat] == "system" else None
        item = "valve" if cat == "valve" else (line.item_type or "other")
        return (cat, system, item, size, bool(line.existing))
    if line.category == "fixture":
        if line.item_type == "valve":
            system = "UNKNOWN" if gran["valve"] == "system" else None
            return ("valve", system, "valve", None, False)
        return ("fixture", None, line.item_type or "other", None, False)
    return None  # hangers


def _manual_key(line: ManualLine, gran: dict[str, str]) -> Optional[Key]:
    size = _clean_size(line.size_in)
    if line.category == "pipe":
        return ("pipe", line.system or "UNKNOWN", None, size, line.existing)
    if line.category in ("fitting", "valve"):
        system = (line.system or "UNKNOWN") if gran[line.category] == "system" else None
        return (line.category, system, line.item_type or ("valve" if line.category == "valve" else "other"), size, line.existing)
    if line.category == "fixture":
        return ("fixture", None, line.item_type or "other", None, False)
    return None


def _sort_key(key: Key) -> tuple:
    category, system, item_type, size, existing = key
    rank_item = (
        _FITTING_RANK.get(item_type or "", 99) if category == "fitting"
        else _FIXTURE_RANK.get(item_type or "", 99) if category == "fixture" else 0
    )
    return (
        CATEGORY_ORDER.index(category),
        existing,
        _SYSTEM_RANK.get(system or "", 98) if system else 99,
        rank_item,
        size if size is not None else 999.0,
    )


#: A manual takeoff row naming vertical pipe (not a drop-ear elbow, a riser clamp or a stack fitting).
_VERTICAL_RE = re.compile(r"\b(?:VERTICAL|VERT|RISERS?(?![\s-]*CLAMPS?)|STACKS?|DROPS?(?![\s-]*EARS?)|VTR)\b")


def names_vertical(text: Optional[str]) -> bool:
    """A manual takeoff row that names vertical pipe ('4" CI STACK', 'VERTICAL', 'VTR')."""
    return bool(_VERTICAL_RE.search((text or "").upper()))


def compare(
    lines: Sequence[ManualLine],
    takeoff: Takeoff,
    settings: BenchmarkSettings,
    *,
    include_existing: bool,
    benchmark_id: str,
    project_id: str,
) -> Comparison:
    """Rows, totals and agreement figures (correction effort and acceptance are added later)."""
    gran = granularity(lines)
    accs: dict[Key, _Acc] = defaultdict(_Acc)
    notes: list[str] = []
    # Computed couplings (app.takeoff.vertical) are compared only when the manual takeoff lists couplings.
    manual_couplings = any(line.compared and line.item_type == "coupling" for line in lines)
    # ... and so is the vertical pipe read from single-storey riser diagrams (app.takeoff.vertical_drops)
    manual_vertical = any(line.compared and names_vertical(line.text) for line in lines)

    left_couplings = 0.0  # what is left out, so the notes can say so
    left_vertical_lf, left_vertical_ea = 0.0, 0.0
    for tl in takeoff.lines:
        if tl.item_type == "coupling" and getattr(tl, "basis", None) and not manual_couplings:
            left_couplings += float(tl.quantity or 0.0)
            continue
        if not manual_vertical and vertical_drops.is_drop_line(tl):
            if tl.unit == "LF":
                left_vertical_lf += float(tl.quantity or 0.0)
            else:
                left_vertical_ea += float(tl.quantity or 0.0)
            continue
        key = _our_key(tl, gran)
        if key is None:
            continue
        acc = accs[key]
        acc.ours += float(tl.quantity or 0.0)
        for label, qty in (tl.by_sheet or {}).items():
            acc.our_sheets[label] = round(acc.our_sheets.get(label, 0.0) + float(qty), 2)
        for label in tl.sheets:
            acc.our_sheets.setdefault(label, 0.0)
        if tl.description not in acc.our_descriptions:
            acc.our_descriptions.append(tl.description)
        if tl.material:
            acc.our_materials.add(tl.material)
        for ref in getattr(tl, "item_refs", None) or []:
            acc.our_items.setdefault(ref.id, ref)

    not_compared: list[ManualLine] = []
    for line in lines:
        if not line.compared:
            not_compared.append(line)
            continue
        if line.existing and not include_existing:
            skipped = line.model_copy(update={"compared": False, "reason_code": "existing", "reason": REASONS["existing"]})
            not_compared.append(skipped)
            continue
        key = _manual_key(line, gran)
        if key is None or line.quantity is None:
            not_compared.append(line)
            continue
        acc = accs[key]
        acc.theirs += float(line.quantity)
        acc.refs.append(
            ManualRef(worksheet=line.worksheet, row=line.row, text=line.text, quantity=line.quantity, sheet_ref=line.sheet_ref)
        )
        if line.material and line.material not in acc.manual_materials:
            acc.manual_materials.append(line.material)

    rows: list[ComparisonRow] = []
    for key in sorted(accs, key=_sort_key):
        acc = accs[key]
        category, system, item_type, size, existing = key
        if acc.ours <= 1e-9 and acc.theirs <= 1e-9:
            continue
        unit = "LF" if category == "pipe" else "EA"
        digits = 2 if unit == "LF" else 3
        ours = round(acc.ours, digits)
        theirs = round(acc.theirs, digits)
        diff = round(ours - theirs, digits)
        rows.append(
            ComparisonRow(
                key=key_string(key),
                category=category,  # type: ignore[arg-type]
                system=system,
                system_name=system_name(system),
                size_in=size,
                size_label=size_label(size),
                item_type=item_type if category != "pipe" else None,
                item_name=item_name(category, item_type),
                existing=existing,
                label=row_label(category, system, item_type, size, existing),
                unit=unit,  # type: ignore[arg-type]
                ours=ours,
                theirs=theirs,
                difference=diff,
                difference_pct=pct_of(diff, theirs),
                status=status_of(ours, theirs, tolerance_for(category, settings)),  # type: ignore[arg-type]
                our_sheets=sorted(acc.our_sheets),
                our_by_sheet={k: v for k, v in sorted(acc.our_sheets.items()) if v},
                our_descriptions=acc.our_descriptions,
                our_items=list(acc.our_items.values()),
                manual_refs=acc.refs,
                manual_materials=acc.manual_materials,
                our_material=next(iter(acc.our_materials)) if len(acc.our_materials) == 1 else None,
            )
        )

    for cat, label in (("fitting", "Fittings"), ("valve", "Valves")):
        if gran[cat] == "all":
            notes.append(
                f"{label} are compared by type and size across systems: most {label.lower()} in the manual "
                "takeoff do not name a system."
            )
    if any(r.category == "pipe" and r.system == "UNKNOWN" for r in rows):
        notes.append(
            "Pipe without a system (in either takeoff) is compared on the No system rows. "
            "Set the system on the drawing or in the manual takeoff to compare it by system."
        )
    if left_couplings:
        n = int(round(left_couplings))
        notes.append(
            f"Couplings are not compared: the manual takeoff lists none, and the takeoff's {n} "
            f"{'coupling is' if n == 1 else 'couplings are'} calculated by rule (per stick and fitting end). "
            "List couplings in the manual takeoff to compare them."
        )
    if left_vertical_lf or left_vertical_ea:
        parts = []
        if left_vertical_lf:
            parts.append(f"{left_vertical_lf:,.1f} LF of vertical pipe")
        if left_vertical_ea:
            n = int(round(left_vertical_ea))
            parts.append(f"{n} {'fitting or VTR' if n == 1 else 'fittings and VTRs'}")
        notes.append(
            f"Lines read from the riser diagrams ({' and '.join(parts)}) are not compared: the manual takeoff "
            "names no vertical pipe. Write it as vertical, riser, stack or VTR in the manual takeoff to compare it."
        )
    notes.append("Hangers are not compared: the takeoff calculates them from pipe length and spacing.")

    status_counts = {s: 0 for s in STATUS_ORDER}
    for r in rows:
        status_counts[r.status] += 1

    return Comparison(
        benchmark_id=benchmark_id,
        project_id=project_id,
        generated_at=datetime.now(timezone.utc),
        settings=settings,
        include_existing=include_existing,
        granularity=gran,  # type: ignore[arg-type]
        notes=notes,
        rows=rows,
        systems=system_totals(rows, settings),
        categories=category_totals(rows, settings),
        status_counts=status_counts,
        pipe_agreement_pct=agreement([r for r in rows if r.category == "pipe"]),
        count_agreement_pct=agreement([r for r in rows if r.category != "pipe"]),
        not_compared=not_compared,
        left_out_vertical_ft=round(left_vertical_lf, 2),
        left_out_vertical_items=int(round(left_vertical_ea)),
        left_out_couplings=int(round(left_couplings)),
        takeoff_warnings=list(takeoff.warnings),
    )


def _total(key: str, label: str, unit: str, rows: Sequence[ComparisonRow], tol: Tolerance) -> ComparisonTotal:
    digits = 2 if unit == "LF" else 3
    ours = round(sum(r.ours for r in rows), digits)
    theirs = round(sum(r.theirs for r in rows), digits)
    diff = round(ours - theirs, digits)
    return ComparisonTotal(
        key=key,
        label=label,
        unit=unit,  # type: ignore[arg-type]
        ours=ours,
        theirs=theirs,
        difference=diff,
        difference_pct=pct_of(diff, theirs),
        status=status_of(ours, theirs, tol),  # type: ignore[arg-type]
        rows=len(rows),
        rows_matched=sum(1 for r in rows if r.status == "match"),
    )


def system_totals(rows: Sequence[ComparisonRow], settings: BenchmarkSettings) -> list[ComparisonTotal]:
    """Pipe LF per system (new and existing together)."""
    by_system: dict[str, list[ComparisonRow]] = defaultdict(list)
    for r in rows:
        if r.category == "pipe":
            by_system[r.system or "UNKNOWN"].append(r)
    tol = tolerance_for("pipe", settings)
    return [
        _total(code, system_name(code) or code, "LF", group, tol)
        for code, group in sorted(by_system.items(), key=lambda kv: _SYSTEM_RANK.get(kv[0], 99))
    ]


def category_totals(rows: Sequence[ComparisonRow], settings: BenchmarkSettings) -> list[ComparisonTotal]:
    out = []
    for cat in CATEGORY_ORDER:
        group = [r for r in rows if r.category == cat]
        if group:
            out.append(_total(cat, CATEGORY_LABELS[cat], "LF" if cat == "pipe" else "EA", group, tolerance_for(cat, settings)))
    return out


def agreement(rows: Sequence[ComparisonRow]) -> Optional[float]:
    """Sum of min(ours, theirs) over sum of max(ours, theirs), in % (100 = identical)."""
    hi = sum(max(r.ours, r.theirs) for r in rows)
    if hi <= 1e-9:
        return None
    lo = sum(min(r.ours, r.theirs) for r in rows)
    return round(100.0 * lo / hi, 1)


# ---------------------------------------------------------------------- acceptance

def _within(pct: Optional[float], limit: float) -> bool:
    return pct is not None and abs(pct) <= limit + 1e-9


def _within_lf(ours: float, theirs: float, limit_pct: float, floor_lf: float) -> bool:
    """Within ``limit_pct`` of the manual LF, or within the whole-foot rounding allowance."""
    if theirs <= 1e-9:
        return ours <= floor_lf + 1e-9
    return abs(ours - theirs) <= max(theirs * limit_pct / 100.0, floor_lf) + 1e-6


def _fmt_pct(pct: Optional[float]) -> str:
    if pct is None:
        return "—"
    return "0.0%" if abs(pct) < 0.05 else f"{pct:+.1f}%"


def acceptance(
    comparison: Comparison,
    settings: BenchmarkSettings,
    correction: Optional[CorrectionEffort] = None,
    flagged_items: Optional[int] = None,
) -> list[AcceptanceCheck]:
    """Proposed production acceptance checks, measured on this project (see docs/ACCEPTANCE.md)."""
    rows = comparison.rows
    checks: list[AcceptanceCheck] = []
    pipe_rows = [r for r in rows if r.category == "pipe"]

    # 1. Total pipe LF
    ours = sum(r.ours for r in pipe_rows)
    theirs = sum(r.theirs for r in pipe_rows)
    pct = pct_of(ours - theirs, theirs)
    checks.append(AcceptanceCheck(
        id="total_lf",
        criterion="Total pipe length",
        threshold=f"Within ±{settings.accept_total_lf_pct:g}% of the manual takeoff",
        method="Sum of pipe LF in both takeoffs (same sheets, new work unless existing is included).",
        measured=(f"{ours:,.0f} LF vs {theirs:,.0f} LF ({_fmt_pct(pct)})" if theirs else "No pipe in the manual takeoff"),
        passed=_within(pct, settings.accept_total_lf_pct) if theirs else None,
    ))

    # 2. Per system
    systems = comparison.systems
    floor = settings.pipe_tolerance_lf
    ok = [s for s in systems if _within_lf(s.ours, s.theirs, settings.accept_system_lf_pct, floor)]
    worst = max(systems, key=lambda s: abs(s.difference_pct) if s.difference_pct is not None else 1e9, default=None)
    checks.append(AcceptanceCheck(
        id="system_lf",
        criterion="Pipe length per system",
        threshold=f"Every system within ±{settings.accept_system_lf_pct:g}%" + (f" (or ±{floor:g} LF)" if floor else ""),
        method="Pipe LF grouped by system (sanitary, vent, domestic water, gas …), takeoff vs manual.",
        measured=(
            f"{len(ok)} of {len(systems)} systems within"
            + (f"; largest difference {worst.label} {_fmt_pct(worst.difference_pct)}" if worst and len(ok) < len(systems) else "")
            if systems else "No pipe compared"
        ),
        passed=(len(ok) == len(systems)) if systems else None,
    ))

    # 3. Per system and size (rows above the minimum length)
    sized = [r for r in pipe_rows if max(r.ours, r.theirs) >= settings.accept_size_min_lf]
    ok_sized = [r for r in sized if _within_lf(r.ours, r.theirs, settings.accept_size_lf_pct, floor)]
    checks.append(AcceptanceCheck(
        id="size_lf",
        criterion="Pipe length per system and size",
        threshold=(
            f"Every size within ±{settings.accept_size_lf_pct:g}% "
            f"(sizes with at least {settings.accept_size_min_lf:g} LF)"
        ),
        method="Pipe LF grouped by system and nominal size, takeoff vs manual.",
        measured=f"{len(ok_sized)} of {len(sized)} sizes within" if sized else "No pipe size long enough to compare",
        passed=(len(ok_sized) == len(sized)) if sized else None,
    ))

    # 4. Fixtures exact per type
    fixtures = [r for r in rows if r.category == "fixture"]
    exact = [r for r in fixtures if abs(r.difference) < 1e-9]
    checks.append(AcceptanceCheck(
        id="fixtures",
        criterion="Fixture counts",
        threshold="Exact for every fixture type",
        method="Fixtures and plumbing equipment counted by type, takeoff vs manual.",
        measured=f"{len(exact)} of {len(fixtures)} types exact" if fixtures else "No fixtures compared",
        passed=(len(exact) == len(fixtures)) if fixtures else None,
    ))

    # 5. Fittings per type (all sizes and systems)
    by_type: dict[str, list[ComparisonRow]] = defaultdict(list)
    for r in rows:
        if r.category == "fitting":
            by_type[r.item_type or "other"].append(r)
    type_ok = 0
    for group in by_type.values():
        o = sum(r.ours for r in group)
        t = sum(r.theirs for r in group)
        if _within(pct_of(o - t, t), settings.accept_fitting_type_pct):
            type_ok += 1
    checks.append(AcceptanceCheck(
        id="fittings",
        criterion="Fitting counts per type",
        threshold=f"Every fitting type within ±{settings.accept_fitting_type_pct:g}% (all sizes together)",
        method="Elbows, tees, wyes, reducers … counted by type, takeoff vs manual.",
        measured=f"{type_ok} of {len(by_type)} types within" if by_type else "No fittings compared",
        passed=(type_ok == len(by_type)) if by_type else None,
    ))

    # 6. Valves
    valves = [r for r in rows if r.category == "valve"]
    if valves:
        v_ours = sum(r.ours for r in valves)
        v_theirs = sum(r.theirs for r in valves)
        checks.append(AcceptanceCheck(
            id="valves",
            criterion="Valve counts",
            threshold="Exact per size, or listed as a known limitation",
            method="Valves counted by size, takeoff vs manual.",
            measured=f"{v_ours:g} vs {v_theirs:g} valves",
            passed=all(abs(r.difference) < 1e-9 for r in valves),
        ))

    # 7. Nothing invented
    extra = [r for r in rows if r.status == "extra"]
    extra_lf = sum(r.ours for r in extra if r.unit == "LF")
    extra_ea = sum(r.ours for r in extra if r.unit == "EA")
    checks.append(AcceptanceCheck(
        id="no_invention",
        criterion="No invented quantities",
        threshold="Every quantity only in the takeoff is confirmed on the drawings by the estimator",
        method="Rows marked Only in takeoff are opened on their sheet and confirmed or deleted.",
        measured=(
            f"{len(extra)} {'row' if len(extra) == 1 else 'rows'} to confirm ({extra_lf:,.0f} LF, {extra_ea:,.0f} EA)"
            if extra else "None"
        ),
        passed=None if extra else True,
    ))

    # 8. Uncertainty flagged
    checks.append(AcceptanceCheck(
        id="flags",
        criterion="Uncertainty is flagged, not guessed",
        threshold="Items with inferred sizes, unknown systems or low confidence are flagged for review",
        method="Count of items the review queue flags; spot-check that the differences above were flagged.",
        measured=f"{flagged_items:,} items flagged for review" if flagged_items is not None else "Not measured",
        passed=None,
    ))

    # 9. Review time
    minutes: Optional[float] = None
    sheets_with_time = 0
    if correction is not None and correction.source == "history":
        timed = [s for s in correction.sheets if s.active_minutes]
        sheets_with_time = len(timed)
        if timed:
            minutes = sum(s.active_minutes or 0 for s in timed) / len(timed)
    checks.append(AcceptanceCheck(
        id="review_time",
        criterion="Review and correction time",
        threshold=f"At most {settings.accept_review_minutes_per_sheet:g} minutes per plan sheet",
        method="Active time between the estimator’s recorded changes on each sheet (change history).",
        measured=(
            f"{minutes:.0f} min per sheet on average ({sheets_with_time} sheets)" if minutes is not None
            else "Measured during the pilot (no recorded review yet)"
        ),
        passed=(minutes <= settings.accept_review_minutes_per_sheet) if minutes is not None else None,
    ))

    # 10. Manual lines read
    reasons: dict[str, int] = defaultdict(int)
    for line in comparison.not_compared:
        reasons[line.reason_code or "other"] += 1
    unread = reasons.get("not_recognized", 0) + reasons.get("unknown_fitting", 0) + reasons.get("unknown_fixture", 0)
    compared = sum(len(r.manual_refs) for r in rows)
    checks.append(AcceptanceCheck(
        id="manual_read",
        criterion="Manual takeoff fully accounted for",
        threshold="Every line of the manual takeoff is compared or has a stated reason (out of scope, subtotal …)",
        method="Lines read from the uploaded spreadsheet, with the reason for each line not compared.",
        measured=f"{compared} lines compared, {len(comparison.not_compared)} not compared ({unread} not recognized)",
        passed=unread == 0,
    ))
    return checks
