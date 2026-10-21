"""Takeoff engine: turns reviewed drawing items into a priced bill of materials.

:func:`build_takeoff` is a pure function over the API schema objects (no database,
no I/O), so the service layer, exports and tests all share exactly one
implementation of the counting rules.

Counting rules
--------------
* Only sheets with ``included=True`` contribute. Items on other sheets (or on
  sheets not passed in at all) are ignored silently.
* **Pipe** is grouped by ``(system, size, material, existing)``. ``quantity`` is
  the measured length in LF; ``quantity_with_waste`` adds the project waste
  factor; ``sticks`` is ``ceil(LF with waste / stick length)``.

  - Existing ``(E)`` pipe is left out unless ``include_existing`` (default:
    ``settings.include_existing``). When included it is reported on separate
    lines flagged ``existing`` so it never blends into new-work quantities.
  - Pipe without a measured length (NTS riser/detail views, uncalibrated
    sheets) cannot be quantified; it is excluded with one warning per sheet.
  - The material comes from the pipe's own ``material`` override when set,
    otherwise from the first matching project material rule (see
    :mod:`app.takeoff.catalog`).

* **Hangers** (when ``hanger_spacing_ft > 0``): ``ceil(LF / spacing)`` per
  ``(system, size, existing)``, based on LF *without* waste.
* **Fittings** are counted per ``(type, system, size, size2, existing)``;
  existing fittings follow the same ``include_existing`` rule as pipe (separate
  ``(E)`` lines when included). **Fixtures** are counted per ``(type, tag)``. Riser diagrams and details repeat what the plans already
  show, so *auto-detected* fittings and fixtures inside ``riser``/``detail``
  views are not counted. Items an estimator placed by hand (``source="manual"``)
  always count — that is how vertical fittings seen only on a riser get in.
* **Costs** are applied only where a price exists (> 0): pipe per LF *with*
  waste, fittings/fixtures per each. ``summary.total_cost`` is ``None`` when
  nothing is priced, so "not priced" is never confused with "$0".

Every line carries ``by_sheet`` (sheet label -> quantity before waste; hangers are
apportioned to sheets by pipe length so they add up exactly) and fixture lines
carry their plan ``tag``.

Lines are sorted by category (pipe, fitting, fixture, hanger), then by system in
:data:`app.systems.SYSTEMS` order, then by size.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from app.schemas import (
    FittingOut,
    FixtureOut,
    MaterialRule,
    PipeOut,
    ProjectSettings,
    SheetOut,
    Takeoff,
    TakeoffLine,
    TakeoffSummary,
)
from app.systems import FITTING_TYPES, FIXTURE_TYPES, SYSTEMS, size_label
from app.takeoff.catalog import (
    DEFAULT_STICK_LENGTH_FT,
    default_materials,
    find_rule_by_material,
    material_for,
)

__all__ = [
    "CATEGORY_ORDER",
    "HANGER_DESCRIPTION",
    "build_takeoff",
    "compute_takeoff",
    "fitting_name",
    "fixture_name",
    "natural_sort_key",
    "sheet_label",
    "sorted_sheet_labels",
    "system_name",
]

log = logging.getLogger(__name__)

CATEGORY_ORDER: dict[str, int] = {"pipe": 0, "fitting": 1, "fixture": 2, "hanger": 3}
HANGER_DESCRIPTION = "Pipe hanger / support"

#: View kinds whose auto-detected fittings/fixtures repeat plan content.
_REPEAT_VIEW_KINDS = frozenset({"riser", "detail"})
#: Sheet types on which a missing scale is worth a warning even with no pipe on it.
_MEASURED_SHEET_TYPES = frozenset({"plan", "enlarged_plan"})
#: Scanned sheets of these types are expected to carry takeoff items (not covers, specs, schedules...).
_RASTER_TAKEOFF_SHEET_TYPES = frozenset({"plan", "enlarged_plan", "riser", "other"})
#: More untouched scans than this are reported as one summary warning.
_RASTER_LIST_MAX = 3
_RASTER_LIST_SHOWN = 6

_SYSTEM_RANK: dict[str, int] = {code: i for i, code in enumerate(SYSTEMS)}
_FITTING_RANK: dict[str, int] = {code: i for i, code in enumerate(FITTING_TYPES)}
_FIXTURE_RANK: dict[str, int] = {code: i for i, code in enumerate(FIXTURE_TYPES)}
_EPS = 1e-6
#: A single run longer than this (ft) is corrupt data, not a pipe.
_MAX_RUN_FT = 100_000.0


# ----------------------------------------------------------------- small helpers

def natural_sort_key(text: str) -> tuple[tuple[int, int, str], ...]:
    """Sort key that orders embedded numbers numerically: P1.2 < P1.10, P-9 < P-101."""
    parts = re.split(r"(\d+)", text.strip().upper())
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p)


def sorted_sheet_labels(labels: Iterable[str]) -> list[str]:
    """Unique sheet labels in natural order."""
    return sorted(set(labels), key=natural_sort_key)


def sheet_label(sheet: SheetOut) -> str:
    """Human label of a sheet: its sheet number, else its 1-based page number."""
    number = (sheet.sheet_number or "").strip()
    return number if number else f"Page {sheet.page_index + 1}"


def system_name(code: str | None) -> str | None:
    """Display name of a system code; unknown codes are shown as-is."""
    if code is None:
        return None
    system = SYSTEMS.get(code)
    return system.name if system else code


def fitting_name(type_code: str) -> str:
    return FITTING_TYPES.get(type_code) or _humanize(type_code) or "Fitting"


def fixture_name(type_code: str) -> str:
    fixture = FIXTURE_TYPES.get(type_code)
    return fixture.name if fixture else (_humanize(type_code) or "Fixture")


def _humanize(code: str) -> str:
    return code.replace("_", " ").strip().title()


def _system_code(raw: str | None) -> str:
    code = (raw or "").strip().upper()
    return code or "UNKNOWN"


def _clean_size(size_in: float | None) -> float | None:
    """Positive finite nominal size rounded to kill float noise, else ``None``."""
    if size_in is None:
        return None
    try:
        value = float(size_in)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return round(value, 3)


def _clean_length(length_ft: float | None) -> float | None:
    """Measured length in feet, or ``None`` when it is missing or invalid."""
    if length_ft is None:
        return None
    try:
        value = float(length_ft)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _clean_amount(value: float | None, *, upper: float = math.inf) -> float:
    """Non-negative finite number (prices, percentages, spacings); 0 otherwise."""
    try:
        v = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v) or v <= 0:
        return 0.0
    return min(v, upper)


def _ceil(value: float) -> int:
    """Ceiling that ignores float noise (40.0000000001 sticks is 40, not 41)."""
    return max(0, math.ceil(value - _EPS))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _size_text(size: float | None) -> str:
    return size_label(size) or ""


def _has_scale(sheet: SheetOut) -> bool:
    def ok(ppf: float | None) -> bool:
        return ppf is not None and math.isfinite(ppf) and ppf > 0

    return ok(sheet.scale.pts_per_ft) or any(ok(v.scale.pts_per_ft) for v in sheet.views)


def _is_nts(sheet: SheetOut) -> bool:
    return sheet.scale.nts or (bool(sheet.views) and all(v.scale.nts for v in sheet.views))


# -------------------------------------------------------------- accumulators

@dataclass
class _PipeAcc:
    material: Optional[str]
    stick_length_ft: float
    unit_cost: Optional[float]
    length_ft: float = 0.0
    sheets: set[str] = field(default_factory=set)
    by_sheet: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, label: str, length: float) -> None:
        self.length_ft += length
        self.sheets.add(label)
        self.by_sheet[label] += length


@dataclass
class _CountAcc:
    count: int = 0
    sheets: set[str] = field(default_factory=set)
    by_sheet: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, label: str) -> None:
        self.count += 1
        self.sheets.add(label)
        self.by_sheet[label] += 1


def _by_sheet(values: dict[str, float], digits: int) -> dict[str, float]:
    """Per-sheet quantities in natural sheet order, rounded."""
    return {k: round(values[k], digits) for k in sorted_sheet_labels(values)}


def _apportion(total: int, weights: dict[str, float]) -> dict[str, float]:
    """Split an integer ``total`` across sheets by weight (largest remainder; sums exactly)."""
    wsum = sum(weights.values())
    if total <= 0 or wsum <= 0:
        return {}
    raw = {k: total * w / wsum for k, w in weights.items()}
    out = {k: math.floor(v) for k, v in raw.items()}
    rest = total - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), natural_sort_key(k)))[:rest]:
        out[k] += 1
    return {k: float(v) for k, v in out.items() if v > 0}


@dataclass
class _SheetTally:
    items: int = 0  # every item on the sheet, counted or not
    unmeasured_pipes: int = 0


class _Warnings:
    """Ordered, de-duplicated warning list."""

    def __init__(self) -> None:
        self._items: dict[str, None] = {}

    def add(self, message: str) -> None:
        self._items.setdefault(message, None)

    def as_list(self) -> list[str]:
        return list(self._items)


@dataclass
class _Context:
    sheets: dict[str, SheetOut]  # included sheets by id
    labels: dict[str, str]  # sheet id -> label
    repeat_views: dict[str, frozenset[int]]  # sheet id -> riser/detail view ids
    rules: Sequence[MaterialRule]
    include_existing: bool
    tallies: dict[str, _SheetTally]

    def in_repeat_view(self, sheet_id: str, view_id: Optional[int], source: str) -> bool:
        return source != "manual" and view_id is not None and view_id in self.repeat_views.get(sheet_id, ())


# ------------------------------------------------------------------ main entry

def build_takeoff(
    project_id: str,
    sheets: list[SheetOut],
    pipes: list[PipeOut],
    fittings: list[FittingOut],
    fixtures: list[FixtureOut],
    settings: ProjectSettings,
    include_existing: bool | None = None,
) -> Takeoff:
    """Compute the project takeoff (see module docstring for the rules).

    Never raises on bad item data: an item that cannot be interpreted is skipped
    and reported in ``Takeoff.warnings``.
    """
    included = {s.id: s for s in sheets if s.included}
    ctx = _Context(
        sheets=included,
        labels={sid: sheet_label(s) for sid, s in included.items()},
        repeat_views={
            sid: frozenset(v.id for v in s.views if v.kind in _REPEAT_VIEW_KINDS) for sid, s in included.items()
        },
        rules=list(settings.materials) or default_materials(),
        include_existing=settings.include_existing if include_existing is None else bool(include_existing),
        tallies=defaultdict(_SheetTally),
    )
    waste_pct = _clean_amount(settings.waste_factor_pct, upper=1000.0)
    hanger_spacing = _clean_amount(settings.hanger_spacing_ft)
    warnings = _Warnings()

    pipe_lines, hanger_lines = _pipe_lines(ctx, pipes, waste_pct, hanger_spacing, warnings)
    fitting_lines = _fitting_lines(ctx, fittings, settings, warnings)
    fixture_lines = _fixture_lines(ctx, fixtures, settings, warnings)
    lines = sorted(pipe_lines + fitting_lines + fixture_lines + hanger_lines, key=_line_sort_key)

    sheet_warnings = _Warnings()
    _sheet_warnings(ctx, sheets, sheet_warnings)
    all_warnings = sheet_warnings.as_list() + warnings.as_list()

    sheets_included = list(dict.fromkeys(ctx.labels[s.id] for s in sheets if s.id in included))
    return Takeoff(
        project_id=project_id,
        generated_at=datetime.now(timezone.utc),
        lines=lines,
        summary=_summary(lines),
        warnings=all_warnings,
        sheets_included=sheets_included,
    )


#: Name used in the architecture data-flow diagram; same function.
compute_takeoff = build_takeoff


# ----------------------------------------------------------------------- pipe

def _pipe_lines(
    ctx: _Context,
    pipes: Iterable[PipeOut],
    waste_pct: float,
    hanger_spacing: float,
    warnings: _Warnings,
) -> tuple[list[TakeoffLine], list[TakeoffLine]]:
    groups: dict[tuple[str, Optional[float], Optional[str], bool], _PipeAcc] = {}
    existing_runs, existing_ft = 0, 0.0
    unknown_runs, unknown_ft = 0, 0.0
    unsized_runs, unsized_ft = 0, 0.0
    bad = 0
    resolved: dict[tuple[str, Optional[float], Optional[str]], tuple[Optional[str], float, Optional[float]]] = {}

    for pipe in pipes:
        sheet = ctx.sheets.get(pipe.sheet_id)
        if sheet is None:
            continue
        try:
            tally = ctx.tallies[pipe.sheet_id]
            tally.items += 1
            length = _clean_length(pipe.length_ft)
            if pipe.existing and not ctx.include_existing:
                if length:
                    existing_runs += 1
                    existing_ft += length
                continue
            if length is None:
                tally.unmeasured_pipes += 1
                continue
            if length <= 0:
                continue
            if length > _MAX_RUN_FT:  # corrupt geometry or scale: never let it overflow the totals
                bad += 1
                continue

            system = _system_code(pipe.system)
            size = _clean_size(pipe.size_in)
            mkey = (system, size, pipe.material)
            if mkey not in resolved:
                resolved[mkey] = _resolve_material(ctx.rules, system, size, pipe.material)
            material, stick, unit_cost = resolved[mkey]
            key = (system, size, material, bool(pipe.existing))
            acc = groups.get(key)
            if acc is None:
                acc = groups[key] = _PipeAcc(material=material, stick_length_ft=stick, unit_cost=unit_cost)
            acc.add(ctx.labels[pipe.sheet_id], length)
            if system == "UNKNOWN":
                unknown_runs += 1
                unknown_ft += length
            if size is None:
                unsized_runs += 1
                unsized_ft += length
        except Exception:  # defensive: one bad row must not sink the takeoff
            log.exception("takeoff: skipping pipe %s", getattr(pipe, "id", "?"))
            bad += 1

    if existing_runs:
        warnings.add(
            f"Existing (E) piping not included: {_plural(existing_runs, 'run')}, {existing_ft:,.1f} LF"
        )
    if unknown_runs:
        warnings.add(
            f"{_plural(unknown_runs, 'pipe run')} ({unknown_ft:,.1f} LF) not classified to a system — "
            "review before pricing"
        )
    if unsized_runs:
        verb = "has" if unsized_runs == 1 else "have"
        warnings.add(f"{_plural(unsized_runs, 'pipe run')} ({unsized_ft:,.1f} LF) {verb} no size")
    if bad:
        warnings.add(f"{_plural(bad, 'pipe run')} skipped: invalid data")

    pipe_lines: list[TakeoffLine] = []
    hanger_groups: dict[tuple[str, Optional[float], bool], _PipeAcc] = {}
    for (system, size, _material, existing), acc in groups.items():
        pipe_lines.append(_pipe_line(system, size, existing, acc, waste_pct))
        if hanger_spacing > 0:
            hanger = hanger_groups.setdefault(
                (system, size, existing), _PipeAcc(material=None, stick_length_ft=0.0, unit_cost=None)
            )
            for label, lf in acc.by_sheet.items():
                hanger.add(label, lf)

    hanger_lines: list[TakeoffLine] = []
    for (system, size, existing), acc in hanger_groups.items():
        count = _ceil(acc.length_ft / hanger_spacing)
        if count > 0:
            hanger_lines.append(_hanger_line(system, size, existing, count, acc.sheets, _apportion(count, acc.by_sheet)))
    return pipe_lines, hanger_lines


def _resolve_material(
    rules: Sequence[MaterialRule],
    system: str,
    size: Optional[float],
    override: Optional[str],
) -> tuple[Optional[str], float, Optional[float]]:
    """(material, stick length ft, unit $/ft or None) for one pipe."""
    rule = material_for(system, size, rules)
    stick = rule.stick_length_ft if rule and rule.stick_length_ft > 0 else DEFAULT_STICK_LENGTH_FT
    material = (override or "").strip() or None
    if material is None or (rule is not None and material.casefold() == rule.material.strip().casefold()):
        if rule is None:
            return material, stick, None
        return rule.material, stick, _price(rule.unit_cost_per_ft)
    # Estimator override: take stick length / price from the catalog entry of that material if any.
    named = find_rule_by_material(material, rules, system)
    if named is None:
        return material, stick, None
    named_stick = named.stick_length_ft if named.stick_length_ft > 0 else stick
    return material, named_stick, _price(named.unit_cost_per_ft)


def _price(value: float | None) -> Optional[float]:
    v = _clean_amount(value)
    return v if v > 0 else None


def _pipe_line(system: str, size: Optional[float], existing: bool, acc: _PipeAcc, waste_pct: float) -> TakeoffLine:
    lf = round(acc.length_ft, 2)
    lf_waste = round(acc.length_ft * (1.0 + waste_pct / 100.0), 2)
    sticks = _ceil(lf_waste / acc.stick_length_ft) if acc.stick_length_ft > 0 else None
    extended = round(lf_waste * acc.unit_cost, 2) if acc.unit_cost else None
    label = size_label(size)
    material_text = acc.material or "Pipe"
    head = f"{label} {material_text}" if label else f"{material_text} (unsized)"
    if existing:
        head = f"(E) {head}"
    return TakeoffLine(
        category="pipe",
        system=system,
        system_name=system_name(system),
        description=f"{head} — {system_name(system)}",
        size_in=size,
        size_label=label,
        material=acc.material,
        quantity=lf,
        unit="LF",
        waste_pct=waste_pct,
        quantity_with_waste=lf_waste,
        sticks=sticks,
        unit_cost=acc.unit_cost,
        extended_cost=extended,
        existing=existing,
        sheets=sorted_sheet_labels(acc.sheets),
        by_sheet=_by_sheet(acc.by_sheet, 2),
    )


def _hanger_line(
    system: str, size: Optional[float], existing: bool, count: int, sheets: set[str], by_sheet: dict[str, float]
) -> TakeoffLine:
    label = size_label(size)
    head = f"{label} {HANGER_DESCRIPTION}" if label else f"{HANGER_DESCRIPTION} (unsized pipe)"
    if existing:
        head = f"(E) {head}"
    return TakeoffLine(
        category="hanger",
        system=system,
        system_name=system_name(system),
        description=f"{head} — {system_name(system)}",
        item_type="hanger",
        size_in=size,
        size_label=label,
        quantity=float(count),
        unit="EA",
        quantity_with_waste=float(count),
        existing=existing,
        sheets=sorted_sheet_labels(sheets),
        by_sheet=_by_sheet(by_sheet, 0),
    )


# -------------------------------------------------------------------- fittings

def _fitting_lines(
    ctx: _Context,
    fittings: Iterable[FittingOut],
    settings: ProjectSettings,
    warnings: _Warnings,
) -> list[TakeoffLine]:
    groups: dict[tuple[str, str, Optional[float], Optional[float], bool], _CountAcc] = {}
    bad = 0
    existing_skipped = 0
    for fitting in fittings:
        if fitting.sheet_id not in ctx.sheets:
            continue
        try:
            ctx.tallies[fitting.sheet_id].items += 1
            if ctx.in_repeat_view(fitting.sheet_id, fitting.view_id, fitting.source):
                continue
            existing = bool(getattr(fitting, "existing", False))
            if existing and not ctx.include_existing:
                existing_skipped += 1
                continue
            type_code = (fitting.type or "").strip() or "other"
            key = (
                type_code, _system_code(fitting.system), _clean_size(fitting.size_in), _clean_size(fitting.size2_in),
                existing,
            )
            groups.setdefault(key, _CountAcc()).add(ctx.labels[fitting.sheet_id])
        except Exception:
            log.exception("takeoff: skipping fitting %s", getattr(fitting, "id", "?"))
            bad += 1
    if existing_skipped:
        warnings.add(f"Existing (E) fittings not included: {existing_skipped}")
    if bad:
        warnings.add(f"{_plural(bad, 'fitting')} skipped: invalid data")

    lines = []
    for (type_code, system, size, size2, existing), acc in groups.items():
        sizes = " x ".join(s for s in (_size_text(size), _size_text(size2)) if s)
        head = f"{sizes} {fitting_name(type_code)}" if sizes else fitting_name(type_code)
        if existing:
            head = f"(E) {head}"
        unit_cost = _price(settings.fitting_unit_cost.get(type_code))
        lines.append(
            TakeoffLine(
                category="fitting",
                system=system,
                system_name=system_name(system),
                description=f"{head} — {system_name(system)}",
                item_type=type_code,
                size_in=size,
                size_label=size_label(size),
                size2_label=size_label(size2),
                quantity=float(acc.count),
                unit="EA",
                quantity_with_waste=float(acc.count),
                unit_cost=unit_cost,
                extended_cost=round(acc.count * unit_cost, 2) if unit_cost else None,
                existing=existing,
                sheets=sorted_sheet_labels(acc.sheets),
                by_sheet=_by_sheet(acc.by_sheet, 0),
            )
        )
    return lines


# -------------------------------------------------------------------- fixtures

def _fixture_lines(
    ctx: _Context,
    fixtures: Iterable[FixtureOut],
    settings: ProjectSettings,
    warnings: _Warnings,
) -> list[TakeoffLine]:
    groups: dict[tuple[str, Optional[str]], _CountAcc] = {}
    bad = 0
    for fixture in fixtures:
        if fixture.sheet_id not in ctx.sheets:
            continue
        try:
            ctx.tallies[fixture.sheet_id].items += 1
            if ctx.in_repeat_view(fixture.sheet_id, fixture.view_id, fixture.source):
                continue
            type_code = (fixture.type or "").strip() or "other"
            tag = (fixture.tag or "").strip().upper() or None
            groups.setdefault((type_code, tag), _CountAcc()).add(ctx.labels[fixture.sheet_id])
        except Exception:
            log.exception("takeoff: skipping fixture %s", getattr(fixture, "id", "?"))
            bad += 1
    if bad:
        warnings.add(f"{_plural(bad, 'fixture')} skipped: invalid data")

    lines = []
    for (type_code, tag), acc in groups.items():
        name = fixture_name(type_code)
        unit_cost = _price(settings.fixture_unit_cost.get(type_code))
        lines.append(
            TakeoffLine(
                category="fixture",
                description=f"{name} ({tag})" if tag else name,
                item_type=type_code,
                tag=tag,
                quantity=float(acc.count),
                unit="EA",
                quantity_with_waste=float(acc.count),
                unit_cost=unit_cost,
                extended_cost=round(acc.count * unit_cost, 2) if unit_cost else None,
                sheets=sorted_sheet_labels(acc.sheets),
                by_sheet=_by_sheet(acc.by_sheet, 0),
            )
        )
    return lines


# --------------------------------------------------------------- sheet checks

def _sheet_warnings(ctx: _Context, sheets: Sequence[SheetOut], warnings: _Warnings) -> None:
    """Per-sheet warnings, in sheet order: untouched scans, missing scale, unmeasured pipe.

    Untouched scans are summarized in one message when there are more than
    :data:`_RASTER_LIST_MAX` of them (a fully scanned set must not drown the other notes).
    """
    scans = [
        ctx.labels[s.id] for s in sheets
        if s.id in ctx.sheets and s.is_raster and ctx.tallies.get(s.id, _SheetTally()).items == 0
        and s.sheet_type in _RASTER_TAKEOFF_SHEET_TYPES
    ]
    if len(scans) > _RASTER_LIST_MAX:
        shown = ", ".join(scans[:_RASTER_LIST_SHOWN]) + (
            f" and {len(scans) - _RASTER_LIST_SHOWN} more" if len(scans) > _RASTER_LIST_SHOWN else "")
        warnings.add(
            f"{len(scans)} scanned (raster) sheets have no takeoff items yet ({shown}) — calibrate them and use "
            "the manual takeoff tools"
        )
    for sheet in sheets:
        if sheet.id not in ctx.sheets:
            continue
        label = ctx.labels[sheet.id]
        tally = ctx.tallies.get(sheet.id, _SheetTally())
        if sheet.is_raster and tally.items == 0:
            # One actionable message for an untouched scan (calibration is part of manual takeoff).
            if sheet.sheet_type in _RASTER_TAKEOFF_SHEET_TYPES and len(scans) <= _RASTER_LIST_MAX:
                warnings.add(
                    f"{label}: scanned (raster) sheet with no takeoff items — calibrate it and use the manual "
                    "takeoff tools"
                )
            continue
        unmeasured = tally.unmeasured_pipes
        has_scale = _has_scale(sheet)
        if not has_scale and not _is_nts(sheet) and (unmeasured or sheet.sheet_type in _MEASURED_SHEET_TYPES):
            if unmeasured:
                warnings.add(
                    f"{label} has no scale — {_plural(unmeasured, 'pipe run')} not measured; "
                    "calibrate the sheet to include them"
                )
            else:
                warnings.add(f"{label} has no scale — calibrate it before measuring pipe")
        elif unmeasured:
            warnings.add(f"{label}: {_plural(unmeasured, 'pipe run')} in NTS/unscaled views not measured")
        if has_scale and sheet.scale.warning and sheet.scale.source != "calibrated":
            warnings.add(f"{label}: {sheet.scale.warning}")


# --------------------------------------------------------------- sort / summary

def _line_sort_key(line: TakeoffLine) -> tuple:
    """Category, then system (SYSTEMS order), then size; type order breaks ties."""
    category = CATEGORY_ORDER.get(line.category, len(CATEGORY_ORDER))
    description = natural_sort_key(line.description)
    if line.category == "fixture":
        return (category, _FIXTURE_RANK.get(line.item_type or "", len(_FIXTURE_RANK)), description)
    if line.system is None:
        system_rank: tuple[int, str] = (len(_SYSTEM_RANK) + 1, "")
    else:
        system_rank = (_SYSTEM_RANK.get(line.system, len(_SYSTEM_RANK)), line.system)
    size_rank = (0, line.size_in) if line.size_in is not None else (1, 0.0)
    if line.category == "fitting":
        type_rank = _FITTING_RANK.get(line.item_type or "", len(_FITTING_RANK))
        return (category, system_rank, size_rank, type_rank, natural_sort_key(line.size2_label or ""), line.existing,
                description)
    return (category, system_rank, size_rank, line.existing, description)


def _summary(lines: Sequence[TakeoffLine]) -> TakeoffSummary:
    pipe = [line for line in lines if line.category == "pipe"]
    by_system: dict[str, float] = defaultdict(float)
    for line in pipe:
        by_system[line.system or "UNKNOWN"] += line.quantity
    ordered = sorted(by_system, key=lambda c: (_SYSTEM_RANK.get(c, len(_SYSTEM_RANK)), c))
    priced = [line.extended_cost for line in lines if line.extended_cost is not None]
    counts = Counter()
    for line in lines:
        if line.category in ("fitting", "fixture"):
            counts[line.category] += int(round(line.quantity))
    return TakeoffSummary(
        total_pipe_ft=round(sum(line.quantity for line in pipe), 2),
        total_pipe_ft_with_waste=round(sum(line.quantity_with_waste for line in pipe), 2),
        fittings=counts["fitting"],
        fixtures=counts["fixture"],
        by_system_ft={code: round(by_system[code], 2) for code in ordered},
        total_cost=round(sum(priced), 2) if priced else None,
    )
