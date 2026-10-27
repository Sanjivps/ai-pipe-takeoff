"""Vertical pipe of a single-storey job, from its isometric riser diagrams (pure; called by
:func:`app.takeoff.vertical.riser_lines`). Track H of docs/realset/PLAN.md.

:mod:`app.pipeline.iso_risers` stores every vertical piece of an isometric riser diagram as a
riser mark of kind ``drop`` with what it runs between (``top`` / ``bottom`` anchors: the overhead
piping, the roof, the floor, below the slab, a fixture, an AFF note). Here each anchor becomes a
height and each piece a length. **Heights come from data, never from the drawn length**, in this
order:

1. the project settings (``ProjectSettings.vertical_heights``: piping elevation, roof deck, depth
   below the slab, rough-in and receptor rim heights per fixture type);
2. AFF notes on the drawing ('(4'-0" AFF)' next to the fixture's tag), already in the anchor;
3. the built-in rough-in table (:data:`ROUGH_IN`) and defaults (:data:`DEFAULTS`), each such
   piece flagged "height assumed" in its line's basis and a warning naming the assumptions.

On one vertical line of a diagram the heights must fall from top to bottom: a fixture's height is
kept between the structural heights above and below it (a water closet drawn joining a stack
above the floor-line ellipse joins it at the floor), so the stack is never longer than the
heights it runs between. An estimator's length (``RiserInfo.length_ft``) wins.

Only on a single-storey job: when the drawings or the settings name two or more floor levels the
vertical pipe comes from the plans' riser marks (:mod:`app.takeoff.vertical`) and these pieces
are left out, so nothing is counted twice.

The same diagrams give the **riser-only fittings** (stack-base bends, the tees and elbows at the
top and bottom of each drop, trap-arm tees, cleanout tees, a VTR increaser): the fittings the
pipe network found on a vertical line read here, away from its floor-line ellipses. Riser
diagrams repeat the plans, so the takeoff leaves their fittings out; these are the ones no plan
shows. They are listed as fitting lines of their own (basis "riser diagram") and join the
coupling count. A **vent through the roof** (a ``VTR`` note at a stack top) is a line of its own.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from app.pipeline.risers import format_elevation, level_name
from app.schemas import FittingOut, ItemRef, PipeOut, ProjectSettings, SheetOut, TakeoffLine
from app.schemas_risers import VerticalHeights
from app.systems import FIXTURE_TYPES, RISER_TYPE, SYSTEMS, size_label

__all__ = ["DEFAULTS", "FITTING_BASIS", "ROUGH_IN", "DropResult", "diagram_vertical", "diagrams_carry_vertical", "drop_lines",
           "is_drop_line", "review_items", "review_items_by_sheet", "single_storey"]

Resolve = Callable[[str, Optional[float], Optional[str]], tuple[Optional[str], float, Optional[float]]]

DROP = "drop"
VTR_TYPE = "vtr"
#: Defaults (feet above the finished floor) used until the estimator enters the job's heights.
DEFAULTS: dict[str, float] = {
    "piping_elevation_ft": 10.0,  # mains and vent header just above a 9'-0" ceiling
    "roof_deck_ft": 16.0,
    "below_slab_ft": 2.0,  # drainage at the stack bases
    "vtr_above_roof_ft": 1.0,
    "drop_end_ft": 2.0,  # a drop ending at nothing readable
}
#: Rough-in heights per fixture type, feet AFF: (water supply, drain / trap arm). A drain of
#: ``None`` on a fixture that has one means a floor outlet (it joins the drainage below the slab);
#: ``"overhead"`` means the item hangs on the overhead piping (an arrester, a humidifier).
ROUGH_IN: dict[str, tuple[Any, Any]] = {
    "water_closet": (1.0, None),
    "urinal": (3.75, 1.75),
    "lavatory": (1.75, 1.5),
    "sink": (1.75, 1.5),
    "mop_sink": (3.0, None),
    "floor_drain": (None, None),
    "floor_sink": (None, None),
    "drinking_fountain": (2.5, 1.5),
    "shower": (4.0, None),
    "bathtub": (2.5, None),
    "water_heater": (5.0, None),
    "expansion_tank": (5.0, None),
    "hose_bibb": (2.0, None),
    "trap_primer": (1.5, None),
    "backflow_preventer": (4.0, None),
    "mixing_valve": (1.75, None),
    "pump": (5.0, None),
    "humidifier": ("overhead", "overhead"),
    "arrester": ("overhead", None),
}
#: Indirect receptors: where an indirect / condensate drain ends above the rim (feet AFF).
RECEPTOR: dict[str, float] = {"mop_sink": 1.0, "floor_sink": 0.0, "floor_drain": 0.0, "sink": 2.75}
_FLOOR_OUTLET = frozenset({"water_closet", "mop_sink", "floor_drain", "floor_sink", "shower", "bathtub"})
#: Fittings the pipe network finds that are purchased pipe fittings.
_FITTINGS = ("elbow_90", "elbow_45", "elbow_other", "reducer", "tee", "wye", "cross")
_STRUCTURAL = ("overhead", "roof", "floor", "below_slab", "aff")
FITTING_BASIS = ("On the vertical pipe of the riser diagram (stack bases, the tops and bottoms of drops, trap arms, "
                 "cleanouts): shown on no plan")
_PIPE_BASIS_WORDS = (" riser diagram: ", " keyed note: ")


def is_drop_line(line: TakeoffLine) -> bool:
    """A line this module made (vertical pipe of a single-storey job, its riser-only fittings,
    a VTR)."""
    basis = f" {line.basis or ''}"
    if line.item_type == VTR_TYPE:
        return True
    if line.category == "fitting":
        return (line.basis or "") == FITTING_BASIS
    return line.item_type == RISER_TYPE and any(w in basis for w in _PIPE_BASIS_WORDS)


@dataclass
class _Z:
    z: float
    text: str  # "overhead piping 10'-0\" AFF"
    assumed: Optional[str] = None  # what was assumed ("piping elevation", "rough-in table") or None
    structural: bool = True


@dataclass
class DropResult:
    lines: list[TakeoffLine] = field(default_factory=list)
    fittings: list[FittingOut] = field(default_factory=list)  # riser-only fittings counted
    warnings: list[str] = field(default_factory=list)


def _riser(f: FittingOut) -> Any:
    return getattr(f, "riser", None)


def _is_drop(f: FittingOut) -> bool:
    r = _riser(f)
    return (f.type or "") == RISER_TYPE and r is not None and getattr(r, "kind", None) == DROP


def named_levels(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings) -> set[str]:
    """Floor levels the drawings and settings name (elevations, riser marks, the settings list)."""
    names: set[str] = set()
    for s in sheets:
        for lv in getattr(s, "levels", None) or []:
            if (n := level_name(lv.name) or lv.name):
                names.add(n)
    for lv in settings.levels or []:
        if (n := level_name(lv.name) or (lv.name or "").strip().upper()):
            names.add(n)
    for f in fittings:
        r = _riser(f)
        if (f.type or "") == RISER_TYPE and r is not None and getattr(r, "kind", None) != DROP and r.level:
            names.add(level_name(r.level) or r.level.upper())
    names.discard("ROOF")
    return names


def single_storey(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings) -> bool:
    return len(named_levels(sheets, fittings, settings)) < 2


def diagrams_carry_vertical(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings,
                            included: Any) -> bool:
    """A single-storey job whose isometric riser diagrams (or DOWN WALL notes) give pieces on the
    ``included`` sheets: they carry its vertical pipe, so a plan riser mark measured floor to
    floor (one named level and the roof, or a typical floor height) is the same pipe."""
    return any(_is_drop(f) and f.sheet_id in included for f in fittings) and single_storey(sheets, fittings, settings)


class _Heights:
    """Anchor -> height, with the precedence of the module docstring."""

    def __init__(self, vh: Optional[VerticalHeights]):
        self.vh = vh or VerticalHeights()
        self.rough = {r.fixture_type: r for r in self.vh.rough_in}
        self.assumed: dict[str, None] = {}

    def setting(self, name: str, what: str) -> tuple[float, Optional[str]]:
        v = getattr(self.vh, name, None)
        if v is not None:
            return float(v), None
        self.assumed.setdefault(what, None)
        return DEFAULTS[name], what

    def overhead(self) -> _Z:
        z, a = self.setting("piping_elevation_ft", "the overhead piping elevation")
        return _Z(z, f"overhead piping {format_elevation(z)}", a)

    def anchor(self, anchor: Optional[str]) -> Optional[_Z]:
        a = (anchor or "").strip()
        kind, _, rest = a.partition(":")
        if kind == "overhead":
            return self.overhead()
        if kind == "roof":
            z, assumed = self.setting("roof_deck_ft", "the roof deck height")
            ext, assumed2 = self.setting("vtr_above_roof_ft", "the vent extension above the roof")
            return _Z(z + ext, f"roof {format_elevation(z)} + {format_elevation(ext)}", assumed or assumed2)
        if kind == "floor":
            return _Z(0.0, "floor")
        if kind == "below_slab":
            z, assumed = self.setting("below_slab_ft", "the depth below the slab")
            return _Z(-z, f"{format_elevation(z)} below the slab", assumed)
        if kind == "aff":
            value, _, tag = rest.partition(":")
            try:
                z = float(value)
            except ValueError:
                return None
            return _Z(z, f"{tag or 'note'} {format_elevation(z)} AFF (on the drawing)")
        if kind == "fixture":
            ftype, _, more = rest.partition(":")
            role, _, tag = more.partition(":")
            return self.fixture(ftype, role, tag)
        if kind == "end":
            z, assumed = self.setting("drop_end_ft", "the height of drops to no fixture")
            return _Z(z, f"drop end {format_elevation(z)}", assumed, structural=False)
        return None

    def fixture(self, ftype: str, role: str, tag: str) -> _Z:
        name = tag or (FIXTURE_TYPES[ftype].name if ftype in FIXTURE_TYPES else ftype)
        if role == "receptor":
            own = self.rough.get(ftype)
            if own is not None and own.rim_ft is not None:
                return _Z(float(own.rim_ft), f"{name} rim {format_elevation(own.rim_ft)}", structural=False)
            v = RECEPTOR.get(ftype)
            if v is not None:
                self.assumed.setdefault("the rough-in table", None)
                return _Z(v, f"{name} rim {format_elevation(v)}", "the rough-in table", structural=False)
            role = "drain"
        own = self.rough.get(ftype)
        if own is not None:
            v = own.drain_ft if role == "drain" else own.supply_ft
            if v is not None:
                return _Z(float(v), f"{name} {role} {format_elevation(v)}", structural=False)
        table = ROUGH_IN.get(ftype)
        v = None if table is None else (table[1] if role == "drain" else table[0])
        if v == "overhead":
            z = self.overhead()
            return _Z(z.z, f"{name} at the overhead piping", z.assumed, structural=False)
        if v is None and role == "drain" and ftype in _FLOOR_OUTLET:
            z, assumed = self.setting("below_slab_ft", "the depth below the slab")
            return _Z(-z, f"{name} floor outlet", assumed, structural=False)
        if v is None:
            z, assumed = self.setting("drop_end_ft", "the height of drops to no fixture")
            return _Z(z, f"{name} {format_elevation(z)}", assumed, structural=False)
        self.assumed.setdefault("the rough-in table", None)
        return _Z(float(v), f"{name} {role} {format_elevation(v)}", "the rough-in table", structural=False)


@dataclass
class _Piece:
    mark: FittingOut
    length: float
    text: str
    assumed: bool
    #: What was assumed for this piece ("the overhead piping elevation", "the rough-in table").
    assumed_what: tuple[str, ...] = ()


def _clamp(zs: list[Optional[_Z]]) -> list[Optional[float]]:
    """Heights along a line, top first: a non-structural height (a fixture) stays between the
    structural heights above and below it."""
    out: list[Optional[float]] = [z.z if z else None for z in zs]
    for i, z in enumerate(zs):
        if z is None or z.structural:
            continue
        above = next((zs[j].z for j in range(i - 1, -1, -1) if zs[j] and zs[j].structural), None)  # type: ignore[union-attr]
        below = next((zs[j].z for j in range(i + 1, len(zs)) if zs[j] and zs[j].structural), None)  # type: ignore[union-attr]
        v = z.z
        if above is not None and below is not None and above >= below:
            v = min(max(v, below), above)
        elif above is not None:
            v = min(v, above)
        elif below is not None:
            v = max(v, below)
        out[i] = v
    return out


def _pieces(marks: Sequence[FittingOut], heights: _Heights) -> list[_Piece]:
    """Lengths of the pieces of one vertical line (sorted top first)."""
    marks = sorted(marks, key=lambda m: ((_riser(m).order if _riser(m).order is not None else 0),
                                         (_riser(m).span or [m.y])[0]))
    zs: list[Optional[_Z]] = []
    for m in marks:
        zs += [heights.anchor(_riser(m).top), heights.anchor(_riser(m).bottom)]
    clamped = _clamp(zs)
    out = []
    for i, m in enumerate(marks):
        r = _riser(m)
        top, bottom = zs[2 * i], zs[2 * i + 1]
        if r.length_ft is not None:
            out.append(_Piece(m, float(r.length_ft), f"{float(r.length_ft):g} LF entered by the estimator", False))
            continue
        ztop, zbottom = clamped[2 * i], clamped[2 * i + 1]
        if top is None or bottom is None or ztop is None or zbottom is None:
            continue
        length = round(abs(ztop - zbottom), 2)
        if length <= 0:
            continue
        what = tuple(dict.fromkeys(a for a in (top.assumed, bottom.assumed) if a))
        out.append(_Piece(m, length, f"{top.text} to {bottom.text}, {length:g} LF", bool(what), what))
    return out


@dataclass
class _Run:
    """What vertical._material_for_run reads of a riser."""

    system: str
    size_in: Optional[float]
    material: Optional[str] = None


def _near_floor(f: FittingOut, floors: Sequence[float], tol: float) -> bool:
    return any(abs(f.y - y) <= tol for y in floors)


def _draws_vertical_pipe(sheet: SheetOut, pipes: Sequence[PipeOut]) -> bool:
    """A riser view of the sheet has vertical pipe drawn in it (a stretch at least 0.5 % of the
    page diagonal long)."""
    views = {v.id for v in sheet.views if v.kind == "riser"}
    if not views:
        return False
    least = 0.005 * math.hypot(float(sheet.width or 0.0), float(sheet.height or 0.0))
    for p in pipes:
        if p.sheet_id != sheet.id or p.view_id not in views:
            continue
        for a, b in zip(p.points, p.points[1:]):
            dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
            if dy >= max(least, 1e-6) and dx <= 0.07 * dy:
                return True
    return False


def drop_lines(ctx: Any, sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], pipes: Sequence[PipeOut],
               settings: ProjectSettings, waste_pct: float, resolve: Resolve,
               material_for: Callable[..., tuple[Optional[str], float, Optional[float]]],
               labels: Optional[dict[str, str]] = None) -> DropResult:
    """Vertical pipe lines, riser-only fitting lines and the VTR line of a single-storey job."""
    res = DropResult()
    drops = [f for f in fittings if _is_drop(f) and f.sheet_id in ctx.sheets]
    riser_sheets = [s for s in sheets if s.id in ctx.sheets and _draws_vertical_pipe(s, pipes)]
    if not single_storey(sheets, fittings, settings):
        if drops:
            res.warnings.append(
                "The isometric riser diagrams' vertical pieces are not counted: the drawings name more than one "
                "floor level, so vertical pipe is measured floor to floor from the riser marks.")
        return res
    if not drops:
        counted = any((f.type or "") == RISER_TYPE and f.sheet_id in ctx.sheets for f in fittings)
        missing = [ctx.labels[s.id] for s in riser_sheets]
        if missing and not counted:
            res.warnings.append(
                f"{', '.join(missing)}: no vertical pipe could be read from the riser "
                f"{'diagram' if len(missing) == 1 else 'diagrams'}, so the takeoff has none. Add the drops and stacks "
                "by hand (a riser mark with its length).")
        return res
    heights = _Heights(settings.vertical_heights)
    plan = [p for p in pipes if p.sheet_id in ctx.sheets]
    groups: dict[tuple, dict[str, Any]] = {}
    lines_by_chain = _chains(drops)
    vtrs: dict[tuple, tuple[float, FittingOut]] = {}
    # Where a counted piece used an assumed height, and what was assumed (for the warning).
    assumed_where: dict[str, set[str]] = defaultdict(set)
    assumed_what: dict[str, None] = {}
    for key, marks in lines_by_chain.items():
        for piece in _pieces(marks, heights):
            m = piece.mark
            if m.existing and not ctx.include_existing:
                continue
            system = (m.system or "UNKNOWN").upper()
            size = m.size_in if m.size_in and m.size_in > 0 else None
            material, stick, unit_cost = material_for(_Run(system, size), None, plan, ctx.rules, resolve)
            g = groups.setdefault((system, size, material, bool(m.existing)), {
                "lf": 0.0, "stick": stick, "cost": unit_cost, "basis": [], "by_sheet": defaultdict(float),
                "refs": [], "assumed": False})
            label = ctx.labels[m.sheet_id]
            noun = "riser diagram" if _riser(m).span else "keyed note"
            g["lf"] += piece.length
            g["by_sheet"][label] += piece.length
            g["basis"].append((f"{label} {noun}", piece.text))
            g["assumed"] |= piece.assumed
            if piece.assumed:
                assumed_where[noun].add(label)
                assumed_what.update(dict.fromkeys(piece.assumed_what))
            g["refs"].append(ItemRef(sheet_id=m.sheet_id, sheet_label=label, kind="fitting", id=m.id))
        for m in marks:
            r = _riser(m)
            if r.vtr and not (m.existing and not ctx.include_existing):
                vtrs[key] = (float(r.vtr), m)
    for (system, size, material, existing), g in groups.items():
        lf = round(g["lf"], 2)
        if lf <= 0:
            continue
        lf_waste = round(g["lf"] * (1.0 + waste_pct / 100.0), 2)
        label = size_label(size)
        head = f"{label} {material or 'Pipe'}" if label else f"{material or 'Pipe'}, no size"
        if existing:
            head = f"(E) {head}"
        name = SYSTEMS[system].name if system in SYSTEMS else system
        by_label: dict[str, list[str]] = defaultdict(list)
        for sheet_label, text in g["basis"]:
            by_label[sheet_label].append(text)
        basis = "; ".join(f"{sl}: " + "; ".join(texts) for sl, texts in by_label.items())
        if g["assumed"]:
            basis += " (height assumed: enter the job's heights in Settings)"
        res.lines.append(TakeoffLine(
            category="pipe", system=system, system_name=name, description=f"{head} — {name}, vertical",
            item_type=RISER_TYPE, size_in=size, size_label=label, material=material, quantity=lf, unit="LF",
            waste_pct=waste_pct, quantity_with_waste=lf_waste,
            sticks=math.ceil(lf_waste / g["stick"] - 1e-6) if g["stick"] else None, unit_cost=g["cost"],
            extended_cost=round(lf_waste * g["cost"], 2) if g["cost"] else None, existing=existing,
            sheets=sorted(g["by_sheet"]), by_sheet={k: round(v, 2) for k, v in sorted(g["by_sheet"].items())},
            item_refs=g["refs"], basis=basis,
        ))
    res.lines += _vtr_lines(ctx, vtrs)
    def fitting_material(system: str, size: Optional[float]) -> Optional[str]:
        """The material of the vertical pipe the fitting sits on (as its pipe line resolves it)."""
        return material_for(_Run(system, size), None, plan, ctx.rules, resolve)[0]

    def fitting_cost(type_code: str) -> Optional[float]:
        """The project's unit cost of the fitting type, as a plan fitting line takes it."""
        from app.takeoff.compute import _price  # compute imports this module
        return _price(settings.fitting_unit_cost.get(type_code))

    fit_lines, counted = _riser_fittings(ctx, lines_by_chain, fittings, fitting_material, fitting_cost)
    res.lines += fit_lines
    res.fittings = counted
    if assumed_where:
        res.warnings.append(
            f"Vertical pipe from {_where_phrase(assumed_where)} uses assumed heights ({', '.join(assumed_what)}). "
            "Enter the job's heights in Settings (piping elevation, roof deck, depth below the slab, rough-in "
            "and receptor rim heights) to replace them.")
    return res


def _where_phrase(where: Mapping[str, set[str]]) -> str:
    """'the riser diagrams on P1.1, P1.2 and the keyed note on P1.0A' (only what is there)."""
    parts = []
    for noun in ("riser diagram", "keyed note"):
        labels = sorted(where.get(noun, ()))
        if labels:
            parts.append(f"the {noun}{'' if len(labels) == 1 else 's'} on {', '.join(labels)}")
    return " and ".join(parts)


def _chains(drops: Sequence[FittingOut]) -> dict[tuple, list[FittingOut]]:
    """The drop pieces by vertical line of a diagram (sheet, view, chain)."""
    out: dict[tuple, list[FittingOut]] = defaultdict(list)
    for m in drops:
        r = _riser(m)
        out[(m.sheet_id, m.view_id, r.chain if r.chain is not None else round(m.x, 1))].append(m)
    return out


def diagram_vertical(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings,
                     included: Any, include_existing: bool) -> tuple[float, int, bool]:
    """(LF, pieces, any height assumed) of the vertical pipe :func:`drop_lines` counts from the riser
    diagrams of the ``included`` sheets (0 on a multi-storey job): for the Settings summary."""
    drops = [f for f in fittings if _is_drop(f) and f.sheet_id in included]
    if not drops or not single_storey(sheets, fittings, settings):
        return 0.0, 0, False
    heights = _Heights(settings.vertical_heights)
    pieces = [pc for marks in _chains(drops).values() for pc in _pieces(marks, heights)
              if include_existing or not pc.mark.existing]
    return round(sum(pc.length for pc in pieces), 2), len(pieces), any(pc.assumed for pc in pieces)


def _vtr_lines(ctx: Any, vtrs: dict[tuple, tuple[float, FittingOut]]) -> list[TakeoffLine]:
    by_size: dict[float, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    refs: dict[float, list[ItemRef]] = defaultdict(list)
    for (sheet_id, _view, _chain), (size, mark) in vtrs.items():
        by_size[size][ctx.labels[sheet_id]] += 1.0
        refs[size].append(ItemRef(sheet_id=sheet_id, sheet_label=ctx.labels[sheet_id], kind="fitting", id=mark.id))
    out = []
    for size, by_sheet in sorted(by_size.items()):
        n = sum(by_sheet.values())
        label = size_label(size) if size else None
        out.append(TakeoffLine(
            category="fitting", system="VENT", system_name=SYSTEMS["VENT"].name if "VENT" in SYSTEMS else "Vent",
            description=f"{label + ' ' if label else ''}Vent through roof (VTR) — Vent", item_type=VTR_TYPE,
            size_in=size or None, size_label=label, quantity=n, unit="EA", quantity_with_waste=n,
            sheets=sorted(by_sheet), by_sheet=dict(sorted(by_sheet.items())), item_refs=refs[size],
            basis="A VTR note at the top of a stack on the riser diagram: roof penetration, flashing and the vent "
                  "termination",
        ))
    return out


def review_items(fittings: Sequence[FittingOut], include_existing: bool) -> frozenset[str]:
    """Ids of the riser-diagram items a single-storey takeoff counts (call it only on such a job,
    :func:`single_storey`): the drop marks behind its vertical pipe and the riser-only fittings
    (:func:`drop_lines`), existing ones only when existing work is included. ``fittings``: every
    fitting of the sheet (or sheets) the diagrams are on.

    Riser diagrams repeat the plans, so the review count leaves their items out; these are the
    exception, because their quantities are in the takeoff (``app.takeoff.compute.counts_for_review``).
    """
    drops = [f for f in fittings if _is_drop(f)]
    if not drops:
        return frozenset()
    marks = {f.id for f in drops if include_existing or not f.existing}
    return frozenset(marks | set(_pick_riser_fittings(_chains(drops), fittings, include_existing)))


def review_items_by_sheet(sheets: Sequence[SheetOut], fittings: Sequence[FittingOut], settings: ProjectSettings,
                          on_sheets: Any, include_existing: bool) -> dict[str, frozenset[str]]:
    """:func:`review_items` per sheet of ``on_sheets`` (ids), on a single-storey job only (``sheets``:
    every sheet of the project, for its floor levels; ``fittings``: the project's fittings)."""
    by_sheet: dict[str, list[FittingOut]] = defaultdict(list)
    for f in fittings:
        if f.sheet_id in on_sheets:
            by_sheet[f.sheet_id].append(f)
    with_drops = {sid for sid, fs in by_sheet.items() if any(_is_drop(f) for f in fs)}
    if not with_drops or not single_storey(sheets, fittings, settings):
        return {}
    out = {sid: review_items(by_sheet[sid], include_existing) for sid in with_drops}
    return {sid: ids for sid, ids in out.items() if ids}


def _pick_riser_fittings(chains: dict[tuple, list[FittingOut]], fittings: Sequence[FittingOut],
                         include_existing: bool) -> dict[str, FittingOut]:
    """The fittings the pipe network found on the vertical lines read from the riser diagrams
    that no plan shows (see the module docstring), by id."""
    by_view: dict[tuple, list[FittingOut]] = defaultdict(list)
    for f in fittings:
        if (f.type or "") in _FITTINGS and f.source != "manual" and f.view_id is not None:
            by_view[(f.sheet_id, f.view_id)].append(f)
    picked: dict[str, FittingOut] = {}
    for (sheet_id, view_id, _chain), marks in chains.items():
        marks = [m for m in marks if _riser(m).span]  # pieces read on a riser diagram
        if not marks:
            continue
        r0 = _riser(marks[0])
        em = float(r0.em or 3.0)
        tol = 0.6 * em
        spans = [(_riser(m).span or [m.y, m.y]) for m in marks]
        top, bottom = min(s[0] for s in spans), max(s[1] for s in spans)
        x = sum(m.x for m in marks) / len(marks)
        events: list[tuple[float, str]] = []  # anchored points on the line: (y, anchor)
        for m, sp in zip(marks, spans):
            events += [(sp[0], _riser(m).top or ""), (sp[1], _riser(m).bottom or "")]
        floors = [y for y, a in events if a == "floor"]
        # what a plan shows of a drop or stack: its top (the main's or header's elbow / tee down),
        # a header tee on the stack and the trap arms reaching it
        on_plan = [top] + [y for y, a in events if y > top + tol and y < bottom - tol
                           and (a == "overhead" or (a.startswith("fixture:") and ":drain" in a))]
        for f in by_view.get((sheet_id, view_id), []):
            if abs(f.x - x) > tol or not (top - tol <= f.y <= bottom + tol) or _near_floor(f, floors, 1.2 * em):
                continue
            if any(abs(f.y - y) <= tol for y in on_plan):
                continue
            if f.type == "cross" and not any(abs(f.y - y) <= tol for y, _a in events):
                continue  # a pipe crossing the drop, drawn through it
            if f.existing and not include_existing:
                continue
            if any(abs(f.x - o.x) <= tol and abs(f.y - o.y) <= tol for o in picked.values() if o.sheet_id == f.sheet_id):
                continue  # one fitting per spot
            picked[f.id] = f
    return picked


def _riser_fittings(ctx: Any, chains: dict[tuple, list[FittingOut]], fittings: Sequence[FittingOut],
                    material: Callable[[str, Optional[float]], Optional[str]] = lambda _s, _z: None,
                    unit_cost: Callable[[str], Optional[float]] = lambda _t: None,
                    ) -> tuple[list[TakeoffLine], list[FittingOut]]:
    """Fittings the pipe network found on the vertical lines read from the riser diagrams, named,
    given a material and priced like plan fittings (``app.takeoff.compute.flow_fitting_name``: on
    a stack a drainage tee is a sanitary tee, an elbow a bend; the material of the vertical pipe of
    their system and size; the project's unit cost of their type)."""
    from app.takeoff.compute import flow_fitting_name  # compute imports this module
    picked = _pick_riser_fittings(chains, fittings, ctx.include_existing)
    groups: dict[tuple, list[FittingOut]] = defaultdict(list)
    for f in picked.values():
        groups[(f.type, (f.system or "UNKNOWN").upper(), f.size_in or None, f.size2_in or None, bool(f.existing))].append(f)
    lines = []
    for (ftype, system, size, size2, existing), fs in sorted(groups.items(), key=lambda kv: str(kv[0])):
        sizes = (f"{size_label(size)} x {size_label(size2)}" if size and size2 and size2 != size
                 else (size_label(size) or ""))
        name = flow_fitting_name(ftype, system, at_stack=True)
        head = f"{sizes} {name}".strip()
        if existing:
            head = f"(E) {head}"
        name = SYSTEMS[system].name if system in SYSTEMS else system
        by_sheet: dict[str, float] = defaultdict(float)
        for f in fs:
            by_sheet[ctx.labels[f.sheet_id]] += 1.0
        cost = unit_cost(ftype)
        lines.append(TakeoffLine(
            category="fitting", system=system, system_name=name, description=f"{head} — {name}, vertical",
            item_type=ftype, size_in=size, size_label=size_label(size), size2_label=size_label(size2),
            material=material(system, size), quantity=float(len(fs)), unit="EA", quantity_with_waste=float(len(fs)),
            unit_cost=cost, extended_cost=round(len(fs) * cost, 2) if cost else None, existing=existing,
            sheets=sorted(by_sheet), by_sheet=dict(sorted(by_sheet.items())),
            item_refs=[ItemRef(sheet_id=f.sheet_id, sheet_label=ctx.labels[f.sheet_id], kind="fitting", id=f.id)
                       for f in fs],
            basis=FITTING_BASIS,
        ))
    return lines, list(picked.values())
