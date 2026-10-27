"""Print-format and matchline variants (not committed: tests build them on the fly).

**Fitted prints.** A drawing laid out on a large sheet and printed "fit to page" on 11x17 is
reduced by the ratio of the paper sizes: 0.5 for a 22 x 34 (ANSI D) sheet, but 11/24 = 0.458
for 24 x 36 (ARCH D), 11/30 = 0.367 for 30 x 42 (ARCH E1, the client's set) and 11/36 = 0.306
for 36 x 48 (ARCH E). The printed scale notes still say 1/4" = 1'-0"; the sheet's own paper
outline is drawn, centred on the page. These variants drop the dimension strings (nothing to
measure the scale from, like the client's plumbing sheets) unless the name says ``_dims``.
Truth is in feet, so the takeoff is identical across them.

**Matchlines.** Building A split across two sheets at a matchline, each sheet showing a strip
of the other's area beyond the line (cropped like a CAD viewport). Truth counts every item once,
on the sheet whose side of the line it is on; the strip beyond the line is not counted (the
engine should make it a reference-only view). ``plan_matchline_overall`` is the negative case:
the whole plan on one sheet with the split marked, where nothing is reference.

    from tests.fixtures.synth.prints import PRINT_VARIANTS, build_print_variant
    build_print_variant("print_arch_e1", tmp_path)
"""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .build import ALL_SHEETS, SheetDef, Variant, render_variant
from .geom import polyline_length, r3
from .styles import BLACK, Pen, RenderOptions
from .truth import aggregate, dumps

#: Model x (ft) of the matchline across building A, and the strip shown beyond it (ft).
MATCH_X_FT = 45.0
OVERLAP_FT = 2.0
PHANTOM = (24.0, 4.0, 4.0, 4.0, 4.0, 4.0)


@dataclass(frozen=True)
class CustomVariant(Variant):
    """A variant with sheets of its own and a per-page truth step (see ``build.render_variant``)."""

    extra_sheets: dict[str, SheetDef] = field(default_factory=dict, hash=False, compare=False)
    post_truth: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = field(default=None, hash=False,
                                                                             compare=False)


def _fitted(name: str, sheet_size: str, description: str, **kw: Any) -> Variant:
    raster = kw.pop("raster_dpi", None)
    sheets = kw.pop("sheets", ALL_SHEETS)
    opts = RenderOptions(print_to=kw.pop("print_to", "11x17"), dimensions=kw.pop("dimensions", False), **kw)
    return Variant(name, description, sheets, opts, sheet_size=sheet_size, raster_dpi=raster)


# --------------------------------------------------------------------------- matchlines

def _match_x() -> float:
    from . import sheet_p10a

    return sheet_p10a.ORIGIN[0] + MATCH_X_FT * sheet_p10a.PPF


def _draw_matchline(sc: Any, label: str, pen: Pen) -> None:
    from . import sheet_p10a

    xs = _match_x()
    top = sheet_p10a.ORIGIN[1] - 6.0 * sheet_p10a.PPF
    bottom = sheet_p10a.ORIGIN[1] + 60.0 * sheet_p10a.PPF
    sc.cv.line((xs, top), (xs, bottom), pen)
    size = 9.0
    from .canvas import text_width

    # read bottom to top along the line, at its top end (like the client's sheets)
    sc.cv.text((xs - 3.0, top + text_width(label, size, True)), label, size, angle=90.0, role="anno", bold=True)


#: Runs crossing the matchline whose labels all fall on one side: the split sheets label
#: the other side's piece too (run name -> label position as a fraction of the run).
_SECOND_LABELS = {"gas_exist": 0.94, "cw_exist": 0.18}


def _label_both_sides(vc: Any) -> None:
    from .model import Label

    for run in vc.net.runs:
        pref = _SECOND_LABELS.get(run.name)
        if pref is not None:
            run.labels.append(Label(mode="above" if run.system == "CW" else "break", pref=pref))


def _split_builder(number: str, keep: str, label: str, pen: Pen) -> Callable[[Any], None]:
    from . import sheet_p10a

    def build(sc: Any) -> None:
        xs, ov = _match_x(), OVERLAP_FT * sheet_p10a.PPF
        clip = None
        if keep == "west":
            clip = (0.0, 0.0, xs + ov, sc.height)
        elif keep == "east":
            clip = (xs - ov, 0.0, sc.width, sc.height)
        sheet_p10a.build(sc, sheet_number=number, plan_clip=clip,
                         before_finish=_label_both_sides if clip is not None else None,
                         after_plan=functools.partial(_draw_matchline, label=label, pen=pen))
    return build


def _clip_polyline(pts: list[list[float]], xm: float, west: bool) -> list[list[list[float]]]:
    """The pieces of a polyline on one side of the vertical line x = ``xm``."""
    def inside(p: list[float]) -> bool:
        return p[0] <= xm if west else p[0] >= xm

    pieces: list[list[list[float]]] = []
    cur: list[list[float]] = []
    for a, b in zip(pts, pts[1:]):
        ia, ib = inside(a), inside(b)
        if ia and not cur:
            cur = [a]
        if ia != ib:
            t = (xm - a[0]) / (b[0] - a[0])
            q = [xm, a[1] + t * (b[1] - a[1])]
            if ia:
                cur.append(q)
                pieces.append(cur)
                cur = []
            else:
                cur = [q]
        if ib:
            cur.append(b)
    if cur:
        pieces.append(cur)
    return [p for p in pieces if len(p) >= 2 and polyline_length(p) > 1e-3]


def _keep_side(sides: dict[str, str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Truth step: on a split sheet, only what lies on the sheet's own side of the
    matchline counts (the strip beyond it is counted on the other sheet)."""
    def post(page: dict[str, Any]) -> dict[str, Any]:
        side = sides.get(page["sheet_number"])
        if side not in ("west", "east"):
            return page
        scale = page["page_width"] / _sheet_width()
        xm = _match_x() * scale
        west = side == "west"

        def on_side(x: float) -> bool:
            return x <= xm if west else x > xm

        views = page["views"]
        pipes = []
        for p in page["pipes"]:
            pieces = _clip_polyline(p["points"], xm, west)
            ppf = views[p["view_index"]]["pts_per_ft"]
            for k, piece in enumerate(pieces):
                pts = [[r3(x), r3(y)] for x, y in piece]
                pipes.append({**p, "id": p["id"] if len(pieces) == 1 else f"{p['id']}#{k + 1}", "points": pts,
                              "length_ft": None if ppf is None else r3(polyline_length(pts) / ppf)})
        fittings = [f for f in page["fittings"] if on_side(f["x"])]
        fixtures = [f for f in page["fixtures"] if on_side((f["bbox"][0] + f["bbox"][2]) / 2.0)]
        labels = [lb for lb in page["labels"] if on_side((lb["bbox"][0] + lb["bbox"][2]) / 2.0)]
        crossings = [c for c in page["crossings"] if on_side(c["x"])]
        return {**page, "pipes": pipes, "fittings": fittings, "fixtures": fixtures, "labels": labels,
                "crossings": crossings, "aggregates": aggregate(pipes, fittings, fixtures)}
    return post


def _sheet_width() -> float:
    from .frame import SHEET_SIZES

    return SHEET_SIZES["ARCH_D"][0]


def _matchline_variant(name: str, description: str, label_a: str, label_b: str, pen: Pen,
                       overall: bool = False) -> CustomVariant:
    from . import sheet_p10a

    if overall:
        defs = {"P1.00": SheetDef("P1.00", sheet_p10a.TITLE, "plumbing", "plan",
                                  _split_builder("P1.00", "both", label_a, pen))}
        return CustomVariant(name, description, ("P1.00",), RenderOptions(), extra_sheets=defs)
    defs = {
        "P1.01": SheetDef("P1.01", sheet_p10a.TITLE, "plumbing", "plan", _split_builder("P1.01", "west", label_a, pen)),
        "P1.02": SheetDef("P1.02", sheet_p10a.TITLE, "plumbing", "plan", _split_builder("P1.02", "east", label_b, pen)),
    }
    return CustomVariant(name, description, ("P1.01", "P1.02"), RenderOptions(), extra_sheets=defs,
                         post_truth=_keep_side({"P1.01": "west", "P1.02": "east"}))


PRINT_VARIANTS: dict[str, Variant] = {v.name: v for v in [
    _fitted("print_arch_e1", "ARCH_E1", "set_basic on 30x42 (ARCH E1) printed fit to 11x17 (0.367), no dimensions."),
    _fitted("print_arch_d", "ARCH_D", "set_basic on 24x36 (ARCH D) printed fit to 11x17 (0.458), no dimensions."),
    _fitted("print_arch_e", "ARCH_E", "set_basic on 36x48 (ARCH E) printed fit to 11x17 (0.306), no dimensions."),
    _fitted("print_ansi_d", "ANSI_D", "set_basic on 22x34 (ANSI D) printed fit to 11x17 (0.5, the half-size control), "
            "no dimensions."),
    _fitted("print_full_arch_d", "ARCH_D", "set_basic on 24x36 (ARCH D) at full size (control), no dimensions.",
            print_to=None),
    _fitted("print_arch_e1_dims", "ARCH_E1", "print_arch_e1 with the dimension strings (measured scale first).",
            dimensions=True),
    _fitted("print_arch_e1_margin", "ARCH_E1", "print_arch_e1 printed with a 0.12\" printer margin: the outline sits "
            "just inside the page edge, as a full-size sheet's border can; the lettering confirms the reduction.",
            print_margin_pt=8.64),
    _fitted("print_arch_e1_outlined", "ARCH_E1", "print_arch_e1 with every glyph a filled outline (read with OCR).",
            outlined=True, sheets=("MP1.0", "P1.0A", "P1.1")),
    _fitted("print_arch_e1_raster", "ARCH_E1", "print_arch_e1 flattened to 200 dpi grayscale scans.",
            raster_dpi=200, sheets=("MP1.0", "P1.0A", "P1.1")),
    _matchline_variant("plan_matchline", "Building A split across P1.01 / P1.02 at a phantom matchline, a 2 ft strip "
                       "beyond it drawn on both.", "MATCHLINE", "MATCHLINE", Pen(1.4, BLACK, PHANTOM)),
    _matchline_variant("plan_matchline_named", "plan_matchline with a solid matchline naming the other sheet.",
                       "MATCH LINE - SEE SHEET P1.02", "MATCH LINE - SEE SHEET P1.01", Pen(1.0, BLACK)),
    _matchline_variant("plan_matchline_overall", "Negative case: the whole of building A on one sheet with the "
                       "matchline marked; nothing is reference.", "MATCHLINE", "MATCHLINE", Pen(1.4, BLACK, PHANTOM),
                       overall=True),
]}


def build_print_variant(name: str, out_dir: str | Path) -> Path:
    """Write ``<name>.pdf`` and ``<name>.truth.json`` into ``out_dir``; returns the PDF path."""
    variant = PRINT_VARIANTS[name]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pdf, truth = render_variant(variant)
    path = out / f"{name}.pdf"
    path.write_bytes(pdf)
    (out / f"{name}.truth.json").write_text(dumps(truth), encoding="utf-8")
    return path


__all__ = ["MATCH_X_FT", "OVERLAP_FT", "PRINT_VARIANTS", "build_print_variant"]
