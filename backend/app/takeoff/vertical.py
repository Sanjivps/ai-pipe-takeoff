"""Vertical riser pipe and couplings for the takeoff (pure; called by :mod:`app.takeoff.compute`).

Vertical pipe
-------------
Riser marks (fittings of type ``riser``, see :mod:`app.pipeline.risers`) on the included
sheets are grouped per riser and measured floor to floor from the level elevations:
the project settings (``ProjectSettings.levels``, which win) and the elevations printed on
any sheet of the project (``SheetOut.levels``), then ``typical_floor_height_ft``. Each
measured riser adds its vertical LF to a pipe line of its own (``item_type="riser"``,
grouped by system / size / material / existing, waste factor and sticks like plan pipe)
whose ``basis`` lists the risers, e.g. ``WS-1: Level 1 (0'-0") to Level 2 (14'-0"), 14 LF``.
Riser diagrams are not-to-scale reference views: their pipe is never measured, so the
vertical pipe is counted once. Untagged marks inside reference-only / riser views are
left out (a tag ties the same riser together across sheets, so tagged marks never double
count). Risers that cannot be measured are listed in the warnings.

The riser's material: a material named for it (riser note, or the riser diagram's label for
its tag, e.g. ``4"S CI``), matched to the project's material of that family; otherwise the
material of the above-grade plan pipe of the same system and size (risers are above grade);
otherwise the project material rules.

Couplings
---------
Per (material, system, size) of NEW work, from the plan pipe lines plus the vertical lines
and the counted fittings, with the first matching coupling rule (``ProjectSettings
.coupling_rules``, default :func:`app.schemas_risers.default_coupling_rules`):
``sticks = ceil(round(LF, 2) / stick)`` (no waste factor); couplings = sticks, plus one per
fitting end for rules with ``per_fitting_end`` (no-hub cast iron: elbow / reducer 2, tee /
wye 3, cross 4, each end at its own size). Lines are fittings with ``item_type="coupling"``
and the derivation in ``basis``, in words: ``3 for 25.00 LF of pipe at 1 per 10 LF, rounded up
+ 2 for fitting ends (No-hub cast iron rule)``. Materials no rule matches get no couplings (and
a warning).
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
from shapely import STRtree
from shapely import points as shapely_points
from shapely.geometry import LineString

from app.pipeline import risers as riser_rules
from app.takeoff import vertical_drops
from app.schemas import FittingOut, ItemRef, PipeOut, ProjectSettings, SheetOut, TakeoffLine
from app.schemas_views import reference_view_ids
from app.sheet_labels import sheet_label
from app.schemas_risers import (
    CouplingRule,
    LevelOut,
    RiserReport,
    RiserRunOut,
    default_coupling_rules,
)
from app.systems import RISER_TYPE, SYSTEMS, size_label

log = logging.getLogger(__name__)

__all__ = [
    "COUPLING",
    "coupling_lines",
    "coupling_rules",
    "fitting_ends",
    "riser_lines",
    "riser_report",
    "stick_count",
]

COUPLING = "coupling"
#: Fittings whose ends are joined with a coupling (no-hub bands): everything else (valves,
#: unions, caps, riser marks, couplings themselves) has no counted ends.
_ENDED = ("elbow_90", "elbow_45", "elbow_other", "reducer", "tee", "wye", "cross")
_JOIN_TOL_PT = 1.5
_NEAR_PIPE_PT = 12.0

Resolve = Callable[[str, Optional[float], Optional[str]], tuple[Optional[str], float, Optional[float]]]


def _system_name(code: Optional[str]) -> Optional[str]:
    s = SYSTEMS.get(code or "")
    return s.name if s else code


def _clean_size(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 3) if math.isfinite(f) and f > 0 else None


def _label(sheet: SheetOut) -> str:
    return sheet_label(sheet.sheet_number, sheet.page_index)


# ============================================================================ risers

@dataclass
class _Ctx:
    """What the riser step needs from the takeoff context (or the report endpoint)."""

    included: dict[str, SheetOut]
    labels: dict[str, str]
    in_repeat_view: Callable[[str, Optional[int], str], bool]


def _marks(ctx: _Ctx, fittings: Iterable[FittingOut]) -> list[riser_rules.RiserMark]:
    out = []
    for f in fittings:
        if (f.type or "") != RISER_TYPE or f.sheet_id not in ctx.included:
            continue
        info = f.riser
        if info is not None and info.kind == "drop":
            continue  # a piece of a single-storey riser diagram (app.takeoff.vertical_drops)
        if not f.tag and ctx.in_repeat_view(f.sheet_id, f.view_id, f.source):
            continue  # an untagged copy in a riser diagram / reference view (the plan's own mark counts)
        sheet = ctx.included[f.sheet_id]
        level = (info.level if info else None) or _level_of(sheet, f.view_id)
        out.append(riser_rules.RiserMark(
            id=f.id, sheet_id=f.sheet_id, sheet_label=ctx.labels.get(f.sheet_id) or _label(sheet), x=f.x, y=f.y,
            tag=f.tag, level=riser_rules.level_name(level) or (level.upper() if level else None),
            direction=info.direction if info else None, kind=info.kind if info else "turn",
            roof=bool(info.roof) if info else False, system=(f.system or "UNKNOWN").upper(),
            size_in=_clean_size(f.size_in), existing=bool(f.existing), material=info.material if info else None,
            page_size=(float(sheet.width), float(sheet.height)),
            bottom_level=info.bottom_level if info else None, top_level=info.top_level if info else None,
            length_ft=info.length_ft if info else None,
        ))
    return out


def _level_of(sheet: SheetOut, view_id: Optional[int]) -> Optional[str]:
    view = next((v for v in sheet.views if v.id == view_id), None)
    return riser_rules.level_in_title(view.title if view else None) or riser_rules.level_in_title(sheet.title)


def _levels(sheets: Sequence[SheetOut], settings: ProjectSettings) -> tuple[dict[str, riser_rules.Level], list[str]]:
    printed = [(_label(s), {"name": lv.name, "elevation_ft": lv.elevation_ft, "text": lv.text})
               for s in sheets for lv in (s.levels or [])]
    own = [{"name": lv.name, "elevation_ft": lv.elevation_ft} for lv in settings.levels]
    return riser_rules.resolve_levels(printed, own, settings.typical_floor_height_ft)


def _runs(ctx: _Ctx, sheets: Sequence[SheetOut], fittings: Iterable[FittingOut], settings: ProjectSettings
          ) -> tuple[list[riser_rules.RiserRun], dict[str, riser_rules.Level], list[str]]:
    marks = _marks(ctx, fittings)
    levels, warnings = _levels(sheets, settings)
    if not marks:
        return [], levels, []
    runs, more = riser_rules.riser_runs(marks, levels)
    used = {lv for r in runs for lv in (r.bottom_level, r.top_level) if lv}
    if any(levels[n].source == "settings" for n in used if n in levels):
        more.insert(0, "Vertical pipe uses floor elevations from the project settings. Check them against the "
                       "drawings.")
    elif any(r.basis.endswith("(elevations from the project settings)") for r in runs):
        more.insert(0, "Vertical pipe uses the typical floor-to-floor height from the project settings for levels "
                       "the drawings give no elevation for. Check it against the drawings.")
    return runs, levels, warnings + more


def _diagram_labels(sheets: Sequence[SheetOut]) -> dict[str, str]:
    out: dict[str, str] = {}
    for s in sheets:
        for tag, text in (getattr(s, "riser_labels", None) or {}).items():
            out.setdefault(riser_rules._norm_tag(tag) or tag, text)
    return out


def _in_diagrams(runs: Sequence[riser_rules.RiserRun], sheets: Sequence[SheetOut], fittings: Sequence[FittingOut],
                 settings: ProjectSettings, included: Any) -> list[riser_rules.RiserRun]:
    """Plan risers measured floor to floor that the single-storey riser diagrams already carry
    (one named level and the roof, or a typical floor height: the VTR stack or an UP drawn in the
    diagram). A length the estimator entered on the mark still counts."""
    if not vertical_drops.diagrams_carry_vertical(sheets, fittings, settings, included):
        return []
    return [r for r in runs if r.vertical_ft is not None and not r.basis.endswith("entered by the estimator")]


def _in_diagrams_warnings(runs: Sequence[riser_rules.RiserRun]) -> list[str]:
    return [f"{r.basis.split(':')[0]} is not counted floor to floor: on this single-storey job the riser diagrams "
            "give its vertical pipe. Enter a length on the riser mark to count it on its own." for r in runs]


def riser_report(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings,
                 include_existing: Optional[bool] = None) -> RiserReport:
    """Every riser of the included sheets, measured (``GET /projects/{pid}/risers``)."""
    included = {s.id: s for s in sheets if s.included}
    numbers = [s.sheet_number for s in included.values() if s.sheet_number]
    repeat = {sid: {v.id for v in s.views if v.kind in ("riser", "detail")}
              | set(reference_view_ids(s.views, s.sheet_number, numbers)[0]) for sid, s in included.items()}
    ctx = _Ctx(included, {sid: _label(s) for sid, s in included.items()},
               lambda sid, vid, src: src != "manual" and vid is not None and vid in repeat.get(sid, set()))
    runs, levels, warnings = _runs(ctx, sheets, fittings, settings)
    in_diagrams = _in_diagrams(runs, sheets, fittings, settings, included)
    warnings += _in_diagrams_warnings(in_diagrams)
    with_existing = settings.include_existing if include_existing is None else bool(include_existing)
    out_runs = []
    for r in runs:
        counted = r.vertical_ft is not None and (with_existing or not r.existing) and r not in in_diagrams
        out_runs.append(RiserRunOut(
            key=r.key, tag=r.tag, system=r.system, size_in=r.size_in, size_label=size_label(r.size_in),
            existing=r.existing, material=r.material, bottom_level=r.bottom_level, top_level=r.top_level,
            bottom_elevation_ft=r.bottom_elevation_ft, top_elevation_ft=r.top_elevation_ft,
            vertical_ft=r.vertical_ft, basis=r.basis, problem=r.problem, mark_ids=r.mark_ids, sheets=r.sheets,
            levels=r.levels, counted=counted,
        ))
    lv_out = [LevelOut(name=lv.name, elevation_ft=lv.elevation_ft, text=lv.text, source=lv.source,  # type: ignore[arg-type]
                       sheet=lv.sheet)
              for lv in sorted(levels.values(), key=lambda lv: lv.elevation_ft) if lv.name != "__typical__"]
    diagram_ft, diagram_pieces, assumed = vertical_drops.diagram_vertical(sheets, fittings, settings, included,
                                                                          with_existing)
    return RiserReport(levels=lv_out, runs=out_runs, warnings=warnings,
                       total_vertical_ft=round(sum(r.vertical_ft or 0.0 for r in out_runs if r.counted), 2),
                       diagram_vertical_ft=diagram_ft, diagram_pieces=diagram_pieces,
                       diagram_heights_assumed=assumed)


def _material_for_run(run: riser_rules.RiserRun, label: Optional[str], plan: Sequence[PipeOut],
                      rules: Sequence[Any], resolve: Resolve) -> tuple[Optional[str], float, Optional[float]]:
    """(material, stick, unit cost) of a riser; see the module docstring for the order."""
    system, size = run.system, run.size_in
    try:
        from app.pipeline import materials as mat  # drawing-derived material vocabulary
    except Exception:  # noqa: BLE001 - optional module
        mat = None  # type: ignore[assignment]
    code = None
    if mat is not None:
        for text in (run.material, label):
            if text:
                code = mat.parse_label_material(text) or mat.material_code(text)
                if code:
                    break
    above = [p for p in plan if (p.system or "").upper() == system and getattr(p, "location", None) == "above_grade"
             and p.material]
    if code and mat is not None:
        fam = mat.family_of(code)
        same = [p.material for p in above if mat.family_of(mat.material_code(p.material)) == fam]
        if same:
            return resolve(system, size, Counter(same).most_common(1)[0][0])
        for r in rules:
            if (r.system or "").upper() == system and mat.family_of(mat.material_code(r.material)) == fam \
                    and mat.material_code(r.material) != code:
                return resolve(system, size, r.material)
        return resolve(system, size, mat.material_name(code, system))
    for pool in ([p.material for p in above if _clean_size(p.size_in) == size], [p.material for p in above]):
        if pool:
            return resolve(system, size, Counter(pool).most_common(1)[0][0])
    return resolve(system, size, None)


def riser_lines(ctx: Any, sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], pipes: Sequence[PipeOut],
                settings: ProjectSettings, waste_pct: float, resolve: Resolve) -> tuple[list[TakeoffLine], list[str]]:
    """Vertical pipe lines for the takeoff (``ctx``: compute's context) and their warnings.

    Also the single-storey model (:mod:`app.takeoff.vertical_drops`): vertical pipe, riser-only
    fittings and VTRs read from isometric riser diagrams. Its riser-only fittings are added to
    ``ctx.counted_fittings`` so that their ends join the coupling count."""
    rctx = _Ctx(ctx.sheets, ctx.labels, lambda sid, vid, src: ctx.in_repeat_view(sid, vid, src))
    runs, _levels_map, warnings = _runs(rctx, sheets, fittings, settings)
    drops = vertical_drops.drop_lines(ctx, sheets, fittings, pipes, settings, waste_pct, resolve, _material_for_run)
    # a plan riser of a single-storey job (its VTR stack measured to the roof) is in the diagrams
    in_diagrams = _in_diagrams(runs, sheets, fittings, settings, ctx.sheets)
    runs = [r for r in runs if r not in in_diagrams]
    warnings = warnings + _in_diagrams_warnings(in_diagrams)
    if drops.lines:
        ctx.counted_fittings.extend(drops.fittings)
        # on a single-storey job the riser diagram carries the vertical pipe: a plan's riser note
        # (a VTR, an UP) needs no floor level, nor a level above it
        warnings = [w for w in warnings if "is on a plan whose floor level is not known" not in w
                    and "but no level above it has an elevation" not in w]
    warnings = warnings + drops.warnings
    if not runs:
        return drops.lines, warnings
    labels = _diagram_labels(sheets)
    plan = [p for p in pipes if p.sheet_id in ctx.sheets]
    groups: dict[tuple, dict[str, Any]] = {}
    for r in runs:
        if r.vertical_ft is None or r.vertical_ft <= 0:
            continue
        if r.existing and not ctx.include_existing:
            continue
        material, stick, unit_cost = _material_for_run(r, labels.get(r.key), plan, ctx.rules, resolve)
        key = (r.system, r.size_in, material, r.existing)
        g = groups.setdefault(key, {"lf": 0.0, "stick": stick, "cost": unit_cost, "basis": [], "sheets": set(),
                                    "by_sheet": defaultdict(float), "refs": []})
        g["lf"] += r.vertical_ft
        g["basis"].append(r.basis)
        g["sheets"].update(r.sheets)
        share = r.vertical_ft / max(1, len(r.sheets))
        for s in r.sheets:
            g["by_sheet"][s] += share
        g["refs"] += [ItemRef(sheet_id=f.sheet_id, sheet_label=ctx.labels[f.sheet_id], kind="fitting", id=f.id)
                      for f in fittings if f.id in set(r.mark_ids) and f.sheet_id in ctx.labels]
    lines = []
    for (system, size, material, existing), g in groups.items():
        lf = round(g["lf"], 2)
        lf_waste = round(g["lf"] * (1.0 + waste_pct / 100.0), 2)
        label = size_label(size)
        head = f"{label} {material or 'Pipe'}" if label else f"{material or 'Pipe'}, no size"
        if existing:
            head = f"(E) {head}"
        lines.append(TakeoffLine(
            category="pipe", system=system, system_name=_system_name(system),
            description=f"{head} — {_system_name(system)}, vertical", item_type="riser",
            size_in=size, size_label=label, material=material, quantity=lf, unit="LF", waste_pct=waste_pct,
            quantity_with_waste=lf_waste,
            sticks=math.ceil(lf_waste / g["stick"] - 1e-6) if g["stick"] else None,
            unit_cost=g["cost"], extended_cost=round(lf_waste * g["cost"], 2) if g["cost"] else None,
            existing=existing, sheets=sorted(g["sheets"]),
            by_sheet={k: round(v, 2) for k, v in sorted(g["by_sheet"].items())}, item_refs=g["refs"],
            basis="; ".join(g["basis"]),
        ))
    return lines + drops.lines, warnings


# ============================================================================ couplings

def coupling_rules(settings: ProjectSettings) -> list[CouplingRule]:
    return [r for r in (settings.coupling_rules or default_coupling_rules()) if r.enabled]


def _rule_for(material: Optional[str], rules: Sequence[CouplingRule]) -> Optional[CouplingRule]:
    m = (material or "").upper()
    if not m:
        return None
    for r in rules:
        if any(w.strip() and w.strip().upper() in m for w in r.match):
            return r
    return None


def stick_count(lf: float, stick_ft: float) -> int:
    """ceil(LF / stick) with LF rounded to 0.01 ft first (no waste factor)."""
    lf = round(lf, 2)
    return 0 if lf <= 0 or stick_ft <= 0 else int(math.ceil(lf / stick_ft - 1e-9))


def fitting_ends(ftype: str, size_in: Optional[float], size2_in: Optional[float]) -> list[Optional[float]]:
    """Nominal size of every pipe end a fitting joins."""
    s2 = size_in if size2_in is None else size2_in
    if ftype.startswith("elbow") or ftype == "reducer":
        return [size_in, s2]
    if ftype in ("tee", "wye"):
        return [size_in, size_in, s2]
    if ftype == "cross":
        return [size_in, size_in, s2, s2]
    return []


@dataclass
class _CouplingAcc:
    plan_lf: float = 0.0
    vertical_lf: float = 0.0
    stick: float = 0.0
    ends: int = 0
    sheets: set[str] = field(default_factory=set)
    weights: dict[str, float] = field(default_factory=lambda: defaultdict(float))  # sheet -> LF (+ 1 per end)


def _end_materials(fittings: Sequence[FittingOut], pipes: Sequence[PipeOut]) -> dict[str, list[PipeOut]]:
    """Pipes joining each fitting: on it, else near it (a riser-centre elbow sits inside the
    riser circle, near its pipe)."""
    out: dict[str, list[PipeOut]] = {}
    by_sheet: dict[str, list[PipeOut]] = defaultdict(list)
    for p in pipes:
        if len(p.points) >= 2 and all(math.isfinite(c) for pt in p.points for c in pt):
            by_sheet[p.sheet_id].append(p)
    fits: dict[str, list[FittingOut]] = defaultdict(list)
    for f in fittings:
        if math.isfinite(f.x) and math.isfinite(f.y):
            fits[f.sheet_id].append(f)
    for sid, fs in fits.items():
        sp = by_sheet.get(sid, [])
        if not sp:
            continue
        tree = STRtree([LineString(p.points) for p in sp])
        where = shapely_points(np.array([(f.x, f.y) for f in fs], dtype=float))
        for dist in (_JOIN_TOL_PT, _NEAR_PIPE_PT):
            found: dict[str, list[PipeOut]] = defaultdict(list)
            hits = tree.query(where, predicate="dwithin", distance=dist)
            for fi, pi in zip(hits[0].tolist(), hits[1].tolist()):
                found[fs[fi].id].append(sp[pi])
            for fid, ps in found.items():
                out.setdefault(fid, ps)
    return out


def _apportion(total: int, weights: dict[str, float]) -> dict[str, float]:
    """Split ``total`` across sheets by weight (largest remainder; adds up exactly)."""
    weights = {k: v for k, v in weights.items() if k and v > 0}
    wsum = sum(weights.values())
    if total <= 0 or wsum <= 0:
        return {}
    raw = {k: total * w / wsum for k, w in weights.items()}
    out = {k: math.floor(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), k))[: total - sum(out.values())]:
        out[k] += 1
    return {k: float(v) for k, v in sorted(out.items()) if v > 0}


def _lf_text(total: float, plan: float, vertical: float) -> str:
    """"25.00 LF of pipe", "14.00 LF of vertical pipe", "39.00 LF of pipe (25.00 plan + 14.00 vertical)"."""
    if not vertical:
        return f"{total:,.2f} LF of pipe"
    if round(plan, 2) <= 0:
        return f"{total:,.2f} LF of vertical pipe"
    return f"{total:,.2f} LF of pipe ({plan:,.2f} plan + {vertical:,.2f} vertical)"


def short_rule_name(name: str) -> str:
    """A coupling rule's name without its parenthetical, for descriptions and bases that put it
    in parentheses themselves: "Plastic (PVC / CPVC / ABS)" -> "Plastic" (no nested brackets in
    '2" Coupling (Plastic) — Sanitary / Waste'). The full name when nothing else is left."""
    short = re.sub(r"\s*\([^()]*\)", "", name or "").strip()
    return short or (name or "").strip()


def coupling_lines(ctx: Any, pipe_lines: Sequence[TakeoffLine], counted_fittings: Sequence[FittingOut],
                   pipes: Sequence[PipeOut], settings: ProjectSettings, resolve: Resolve
                   ) -> tuple[list[TakeoffLine], list[str]]:
    """Coupling lines (see the module docstring) and warnings."""
    if not settings.couplings:
        return [], []
    rules = coupling_rules(settings)
    if not rules:
        return [], []
    acc: dict[tuple[str, str, Optional[float]], _CouplingAcc] = {}
    unmatched: Counter = Counter()
    for line in pipe_lines:
        if line.category != "pipe" or line.existing or line.quantity <= 0:
            continue
        rule = _rule_for(line.material, rules)
        if rule is None:
            if line.material and line.material.strip().lower() != "unspecified":
                unmatched[line.material] += 1
            continue
        _m, stick, _c = resolve(line.system or "UNKNOWN", line.size_in, line.material)
        key = (line.material or "", line.system or "UNKNOWN", line.size_in)
        a = acc.setdefault(key, _CouplingAcc(stick=rule.stick_length_ft or stick))
        if line.item_type == RISER_TYPE:
            a.vertical_lf += line.quantity
        else:
            a.plan_lf += line.quantity
        a.sheets.update(line.sheets)
        for sheet, q in (line.by_sheet or {}).items():
            a.weights[sheet] += q

    # fitting ends (rules that count them), each end at its own size and the material of its pipe
    if any(r.per_fitting_end for r in rules):
        ended = [f for f in counted_fittings if (f.type or "") in _ENDED and not f.existing]
        joins = _end_materials(ended, pipes)
        material_cache: dict[tuple, Optional[str]] = {}

        def mat_of(system: str, size: Optional[float], p: Optional[PipeOut]) -> Optional[str]:
            k = (system, size, p.material if p is not None else None)
            if k not in material_cache:
                material_cache[k] = resolve(system, size, p.material if p is not None else None)[0]
            return material_cache[k]

        for f in ended:
            system = (f.system or "UNKNOWN").upper()
            near = joins.get(f.id, [])
            for size in fitting_ends(f.type, _clean_size(f.size_in), _clean_size(f.size2_in)):
                same = [p for p in near if (p.system or "").upper() == system and _clean_size(p.size_in) == size]
                pool = same or [p for p in near if (p.system or "").upper() == system]
                material = mat_of(system, size, pool[0] if pool else None)
                rule = _rule_for(material, rules)
                if rule is None or not rule.per_fitting_end:
                    continue
                key = (material or "", system, size)
                if key not in acc:
                    _m, stick, _c = resolve(system, size, material)
                    acc[key] = _CouplingAcc(stick=rule.stick_length_ft or stick)
                acc[key].ends += 1
                label = ctx.labels.get(f.sheet_id, "")
                acc[key].sheets.add(label)
                acc[key].weights[label] += 1.0

    lines = []
    for (material, system, size), a in acc.items():
        rule = _rule_for(material, rules)
        if rule is None:
            continue
        total = round(a.plan_lf + a.vertical_lf, 2)
        sticks = stick_count(total, a.stick) if rule.per_stick else 0
        ends = a.ends if rule.per_fitting_end else 0
        n = sticks + ends
        if n <= 0:
            continue
        parts = []
        if rule.per_stick:
            parts.append(f"{sticks} for {_lf_text(total, a.plan_lf, a.vertical_lf)} at 1 per {a.stick:g} LF, rounded up")
        if rule.per_fitting_end:
            parts.append(f"{ends} for {'a fitting end' if ends == 1 else 'fitting ends'}")
        label = size_label(size)
        head = f"{label} Coupling" if label else "Coupling"
        rule_name = short_rule_name(rule.name)
        lines.append(TakeoffLine(
            category="fitting", system=system, system_name=_system_name(system),
            description=f"{head} ({rule_name}) — {_system_name(system)}", item_type=COUPLING, size_in=size,
            size_label=label, material=material or None, quantity=float(n), unit="EA", quantity_with_waste=float(n),
            sheets=sorted(_apportion(n, a.weights)), by_sheet=_apportion(n, a.weights),
            basis=f"{' + '.join(parts)} ({rule_name} rule)",
        ))
    warnings = []
    if unmatched:
        names = ", ".join(sorted(unmatched))
        warnings.append(f"No coupling rule matches {names}: no couplings are counted for it. Add a rule in Settings "
                        "if it needs them.")
    return lines, warnings
