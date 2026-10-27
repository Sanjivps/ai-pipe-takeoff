"""Fixture and specialty drafting conventions seen on real sets (``docs/realset/PLAN.md`` Track F),
as a small synthetic set with exact truth.

Every convention is an option of :class:`ConventionOptions` (all off by default); the committed
variants (``VARIANTS``) never use this module, so they stay byte-identical. Build in memory with
:func:`render_conventions` and score with the e2e helpers like any variant. Sheets::

    P0.1  PLUMBING SYMBOLS LEGEND   line types (incl. TRAP PRIMER LINE (T)), symbol rows, abbreviations
    P2.0  PLUMBING FIXTURE SCHEDULE TAG / DESCRIPTION rows
    P1.0  PLUMBING PLAN             1/4" = 1'-0": the conventions below
    P1.1  PLUMBING PLAN - AREA B    (``wc_tag_two_sheets``) a second plumbing plan with one WC-1
    M1.0  MECHANICAL PLAN           (``equipment_hexagon`` / ``louver_tag``) HU-1 again, louver tag 'L'

Options (what each reproduces; truth says what counts):

* ``keynote_prefix`` ('P'): keyed notes keyed like a combined M/E/P set (``P1``, ``P2``) in
  circles with arrow leaders, and a "PLUMBING NOTES:" block whose items start with the key.
  ``keynote_missing``: one plan bubble's note is missing from the block (same series). Not fixtures.
* ``gray_lettering``: the screened background's lettering as filled gray glyph outlines, with a
  lone T and L, an O whose counter holds a stray tiny 'L' text fragment (what OCR makes of
  hatching), and a rotated word crossing a detail bubble. Not fixtures.
* ``legend_vocab``: abbreviation ``L = LOUVER`` (a louver tag 'L' on the M plan with
  ``louver_tag``), the line type ``TRAP PRIMER LINE (T)`` with a 'T' circle on the trap-primer
  tubing, and a schedule tagging lavatories ``LV``.
* ``reduced_pitch_legend``: legend rows at a reduced print's pitch (wall-hydrant row right
  above a vacuum-relief row whose stem runs into it). ``fire_group``: a fire-protection
  legend group (FDC, FIRE PUMP TEST HEADER, INSPECTOR'S TEST) and a fire pump test header on
  the plan. Neither is a plumbing fixture.
* ``gray_symbols``: screened copies of legend glyphs on the background (not fixtures).
* ``terminal_lookalike``: a hose-bibb look-alike at the end of a vent (not a fixture).
* ``multi_leader``: a WHA tag with a quoted size letter ``"A"`` and two arrow leaders to two
  1.3 pt arrester squares (2 items); ``short_leaders``: a second such tag whose leaders are
  shorter than 0.8 text heights (2 items).
* ``two_lav_tag``: one LV tag with arrow leaders to two lavatories (2 items).
* ``half_bubble``: the TP tag carries a detail half-bubble ('3' over 'P2.0') joined to it by
  a divider line, plus its own leader (1 item).
* ``crossed_tags``: a screened wall line and a pipe running through / along tags.
* ``equipment_hexagon``: a humidifier HU-1 in a hexagon on the plumbing plan, and the same mark
  on the mechanical plan (one unit).
* Controls: ``p_schedule`` (generic P-1 / P-2 tags that ARE fixtures: the schedule lists them),
  ``wc_tag_two_sheets`` (WC-1 on two plumbing sheets: 2), and always a full-size hose bibb at
  the end of a cold-water pipe found from the legend symbol (1).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

import pikepdf

from app import pdfdraw

from .build import _save, _seed, outline_text
from .canvas import Canvas, text_width
from .context import SheetContext, ViewContext
from .frame import SHEET_SIZES, frame
from .geom import BBox, Pt
from .layout import HARD
from .model import FixtureRec, Label
from .styles import BLACK, GRAY, Pen, RenderOptions
from .symbols import TAG_SIZE, draw_tag_shape, fixture, keyed_note, notes_block, tag_size, view_title
from .tables import table
from .truth import PageTruth, set_truth

PPF = 18.0  # 1/4" = 1'-0"
SCALE_TEXT = "1/4\" = 1'-0\""
ORIGIN = (200.0, 230.0)


@dataclass(frozen=True)
class ConventionOptions:
    keynote_prefix: str = ""
    keynote_missing: bool = False
    gray_lettering: bool = False
    legend_vocab: bool = False
    louver_tag: bool = False
    reduced_pitch_legend: bool = False
    fire_group: bool = False
    gray_symbols: bool = False
    terminal_lookalike: bool = False
    multi_leader: bool = False
    short_leaders: bool = False
    two_lav_tag: bool = False
    half_bubble: bool = False
    crossed_tags: bool = False
    equipment_hexagon: bool = False
    p_schedule: bool = False
    wc_tag_two_sheets: bool = False


@dataclass(frozen=True)
class ConventionVariant:
    name: str
    description: str
    conv: ConventionOptions
    opts: RenderOptions = field(default_factory=RenderOptions)
    sheet_size: str = "ARCH_D"

    def sheets(self) -> tuple[str, ...]:
        out = ["P0.1", "P2.0", "P1.0"]
        if self.conv.wc_tag_two_sheets:
            out.append("P1.1")
        if self.conv.equipment_hexagon or self.conv.louver_tag:
            out.append("M1.0")
        return tuple(out)

    def render(self) -> tuple[bytes, dict[str, Any]]:
        return render_conventions(self)


ALL_ON = ConventionOptions(keynote_prefix="P", keynote_missing=True, gray_lettering=True, legend_vocab=True,
                           louver_tag=True, reduced_pitch_legend=True, fire_group=True, gray_symbols=True,
                           terminal_lookalike=True, multi_leader=True, short_leaders=True, two_lav_tag=True,
                           half_bubble=True, crossed_tags=True, equipment_hexagon=True)

#: The tuning variant, and variants the rules were not tuned on (half-size print; outlined
#: text read back with OCR; the controls).
CONVENTION_VARIANTS: dict[str, ConventionVariant] = {v.name: v for v in [
    ConventionVariant("conv_all", "Every Track F convention, full size, vector.", ALL_ON),
    ConventionVariant("conv_all_half", "Every Track F convention printed half size on 11x17.", ALL_ON,
                      RenderOptions(scale=0.5), sheet_size="ANSI_D"),
    ConventionVariant("conv_all_outlined", "Every convention, half size, glyphs as outlines (OCR).", ALL_ON,
                      RenderOptions(scale=0.5, outlined=True), sheet_size="ANSI_D"),
    ConventionVariant("conv_controls", "Controls: P-n tags with a P-n schedule, WC-1 on two plumbing sheets.",
                      ConventionOptions(p_schedule=True, wc_tag_two_sheets=True)),
    ConventionVariant("conv_none", "The same drawing with every convention off.", ConventionOptions()),
]}

_SHEETS: dict[str, tuple[str, str, str, str]] = {
    "P0.1": ("PLUMBING SYMBOLS LEGEND", "plumbing", "legend", "legend"),
    "P2.0": ("PLUMBING FIXTURE SCHEDULE", "plumbing", "schedule", "schedule"),
    "P1.0": ("PLUMBING PLAN", "plumbing", "plan", "plan"),
    "P1.1": ("PLUMBING PLAN - AREA B", "plumbing", "plan", "plan_b"),
    "M1.0": ("MECHANICAL PLAN", "mechanical", "plan", "mech"),
}


def render_conventions(variant: ConventionVariant) -> tuple[bytes, dict[str, Any]]:
    w_sheet, h_sheet = SHEET_SIZES[variant.sheet_size]
    opts = variant.opts
    doc = pikepdf.new()
    ocgs: dict[str, tuple[str, Any]] = {}
    pages: list[dict[str, Any]] = []
    for idx, number in enumerate(variant.sheets()):
        title, discipline, sheet_type, kind = _SHEETS[number]
        wd, hd = w_sheet * opts.scale, h_sheet * opts.scale
        page = pdfdraw.new_page(doc, wd, hd, 0)
        cv = Canvas(doc, page, opts, ocgs, random.Random(_seed("canvas", str(opts.seed), number, "conv")))
        truth = PageTruth(index=idx, sheet_number=number, title=title, discipline=discipline, sheet_type=sheet_type,
                          width=wd, height=hd, rotation=0, scale=opts.scale)
        sc = SheetContext(cv, truth, w_sheet, h_sheet, seed=_seed("layout", "conv", number))
        _BUILDERS[kind](sc, number, title, variant.conv)
        cv.commit()
        pages.append(truth.to_dict())
    pdf = _save(doc, variant.name)
    if opts.outlined:
        pdf = outline_text(pdf, variant.name)
    info = {"pen_mode": opts.pen_mode, "display_scale": opts.scale, "sheet_size": variant.sheet_size,
            "conventions": {k: v for k, v in variant.conv.__dict__.items() if v}}
    return pdf, set_truth(variant.name, f"{variant.name}.pdf", variant.description, info, pages)


# ============================================================================ legend

def _hb_glyph(cv: Canvas, c: Pt, pen: Pen, unit: float = PPF) -> BBox:
    """Hose bibb (same geometry as ``symbols.fixture('HB')`` facing S, ``c`` = wall point)."""
    x, y = c
    cv.rect((x - 0.30 * unit, y, x + 0.30 * unit, y + 0.35 * unit), pen)
    cv.circle((x, y + 0.55 * unit), 0.18 * unit, pen)
    return (x - 0.30 * unit, y, x + 0.30 * unit, y + 0.73 * unit)


def _fire_header_glyph(cv: Canvas, c: Pt, pen: Pen) -> BBox:
    """Fire pump test header: a pipe ending in a filled block with two hose outlets."""
    x, y = c
    cv.line((x - 16.0, y), (x + 4.0, y), pen)
    cv.polyline([(x + 4.0, y - 5.0), (x + 9.0, y - 5.0), (x + 9.0, y + 5.0), (x + 4.0, y + 5.0)], pen, closed=True,
                fill=pen.color)
    cv.line((x + 9.0, y - 4.0), (x + 14.0, y - 8.0), pen)
    cv.line((x + 9.0, y + 4.0), (x + 14.0, y + 8.0), pen)
    return (x - 16.0, y - 8.0, x + 14.0, y + 8.0)


def _legend(sc: SheetContext, number: str, title: str, conv: ConventionOptions) -> None:
    area = frame(sc, number, [title])
    cv = sc.cv
    x, y = area[0] + 60.0, area[1] + 60.0
    cv.text((x, y), "PLUMBING PIPING LEGEND", 11.0, role="legend", bold=True)
    cv.line((x, y + 5.0), (x + 420.0, y + 5.0), sc.pen("legend"))
    y += 30.0
    line_types = [("CW", "DOMESTIC COLD WATER (CW)", None), ("HW", "DOMESTIC HOT WATER (HW)", None),
                  ("SAN", "SANITARY WASTE (W)", None), ("VENT", "VENT (V)", None)]
    if conv.legend_vocab:
        line_types.append(("CW", "TRAP PRIMER LINE (T)", "T"))
    out_lt = []
    for system, label, abbr in line_types:
        pen = sc.pen(f"pipe:{system}")
        if abbr:
            tw = text_width(abbr, 7.0) + 6.0
            cv.polyline([(x, y), (x + 48.0 - tw / 2, y)], pen)
            cv.polyline([(x + 48.0 + tw / 2, y), (x + 96.0, y)], pen)
            cv.text((x + 48.0, y), abbr, 7.0, anchor="c", valign="mid", role="label", real=True)
        else:
            cv.polyline([(x, y), (x + 96.0, y)], pen)
        cv.text((x + 112.0, y), label, 7.0, valign="mid", role="legend")
        out_lt.append({"system": system, "label": label, "abbreviation": abbr})
        y += 26.0

    # symbols
    x2, y2 = area[0] + 600.0, area[1] + 60.0
    cv.text((x2, y2), "PLUMBING SYMBOLS LEGEND", 11.0, role="legend", bold=True)
    cv.line((x2, y2 + 5.0), (x2 + 420.0, y2 + 5.0), sc.pen("legend"))
    y2 += 34.0
    pen = sc.pen("fixture")
    pipe = sc.pen("pipe:CW")
    out_sym: list[dict] = []

    def row(label: str, ftype: Optional[str], draw: Callable[[Pt], BBox], pitch: float = 34.0) -> None:
        nonlocal y2
        b = draw((x2 + 50.0, y2))
        cv.text((x2 + 100.0, y2), label, 7.0, valign="mid", role="legend")
        out_sym.append({"label": label, "fixture_type": ftype, "bbox": [round(v * sc.opts.scale, 3) for v in b]})
        y2 += pitch

    row("HOSE BIBB (HB)", "hose_bibb", lambda c: _hb_glyph(cv, (c[0], c[1] - 0.36 * PPF), pen))

    def fd(c: Pt) -> BBox:
        cv.circle(c, 7.6, pen)
        cv.rect((c[0] - 4.7, c[1] - 4.7, c[0] + 4.7, c[1] + 4.7), pen)
        return (c[0] - 7.6, c[1] - 7.6, c[0] + 7.6, c[1] + 7.6)

    row("FLOOR DRAIN (FD)", "floor_drain", fd)
    pitch = 10.5 if conv.reduced_pitch_legend else 34.0

    def wall_hydrant(c: Pt) -> BBox:
        cv.line((c[0] - 30.0, c[1]), (c[0] + 6.0, c[1]), pipe)
        cv.line((c[0] + 3.0, c[1] - 2.6), (c[0] + 3.0, c[1] + 2.6), pipe)
        cv.line((c[0] + 6.0, c[1] - 2.6), (c[0] + 6.0, c[1] + 2.6), pipe)
        return (c[0] - 30.0, c[1] - 2.6, c[0] + 6.0, c[1] + 2.6)

    def vacuum_relief(c: Pt) -> BBox:
        cv.line((c[0] - 30.0, c[1] + 3.0), (c[0] + 6.0, c[1] + 3.0), pipe)
        cv.polyline([(c[0] - 4.0, c[1] - 1.5), (c[0], c[1] - 5.0), (c[0] + 4.0, c[1] - 1.5)], pipe)
        cv.line((c[0], c[1] - 5.0), (c[0], c[1] + 3.0), pipe)
        return (c[0] - 30.0, c[1] - 5.0, c[0] + 6.0, c[1] + 3.0)

    row("NONFREEZE WALL HYDRANT (NW)", "hose_bibb", wall_hydrant, pitch)
    row("VACUUM RELIEF VALVE", "valve", vacuum_relief, 34.0)
    if conv.fire_group:
        cv.text((x2, y2), "FIRE PROTECTION", 8.0, role="legend", bold=True)
        y2 += 24.0

        def fdc(c: Pt) -> BBox:
            cv.line((c[0] - 16.0, c[1]), (c[0] + 4.0, c[1]), pen)
            cv.polyline([(c[0] + 4.0, c[1]), (c[0] + 10.0, c[1] - 6.0)], pen)
            cv.polyline([(c[0] + 4.0, c[1]), (c[0] + 10.0, c[1] + 6.0)], pen)
            return (c[0] - 16.0, c[1] - 6.0, c[0] + 10.0, c[1] + 6.0)

        row("FIRE DEPARTMENT CONNECTION (FDC)", None, fdc)
        row("FIRE PUMP TEST HEADER", None, lambda c: _fire_header_glyph(cv, c, pen))
        row("INSPECTOR'S TEST CONNECTION", None, fdc)

    # abbreviations
    x3, y3 = area[0] + 1150.0, area[1] + 60.0
    cv.text((x3, y3), "ABBREVIATIONS", 11.0, role="legend", bold=True)
    cv.line((x3, y3 + 5.0), (x3 + 300.0, y3 + 5.0), sc.pen("legend"))
    y3 += 30.0
    abbr = {"AFF": "ABOVE FINISHED FLOOR", "CW": "DOMESTIC COLD WATER", "HB": "HOSE BIBB", "HW": "DOMESTIC HOT WATER",
            "TYP": "TYPICAL", "V": "VENT", "W": "WASTE"}
    if conv.legend_vocab:
        abbr["L"] = "LOUVER"
    for k in sorted(abbr):
        cv.text((x3, y3), k, 7.0, role="legend", bold=True)
        cv.text((x3 + 60.0, y3), abbr[k], 7.0, role="legend")
        y3 += 13.0
    sc.truth.extra["legend"] = {"line_types": out_lt, "symbols": out_sym, "abbreviations": abbr}


# ============================================================================ schedule

def _schedule_rows(conv: ConventionOptions) -> list[tuple[str, str, str]]:
    wc, lv = ("P-1", "P-2") if conv.p_schedule else ("WC-1" if conv.wc_tag_two_sheets else "WC",
                                                      "LV" if conv.legend_vocab else "LAV")
    return [(wc, "water_closet", "WATER CLOSET - FLOOR MOUNTED, FLUSH VALVE"),
            (lv, "lavatory", "LAVATORY - WALL HUNG, VITREOUS CHINA"),
            ("TP", "trap_primer", "TRAP PRIMER VALVE - PRESSURE DROP ACTIVATED"),
            ("WHA", "arrester", "WATER HAMMER ARRESTER - PDI SIZE AS NOTED"),
            ("HU-1", "humidifier", "HUMIDIFIER - ELECTRIC STEAM, BY DIV 23")]


def _schedule(sc: SheetContext, number: str, title: str, conv: ConventionOptions) -> None:
    area = frame(sc, number, [title])
    rows = _schedule_rows(conv)
    table(sc, area[0] + 60.0, area[1] + 60.0, "PLUMBING FIXTURE SCHEDULE",
          [("TAG", 60.0, "c"), ("DESCRIPTION", 360.0, "l"), ("REMARKS", 120.0, "l")],
          [[tag, desc, "-"] for tag, _, desc in rows])
    sc.truth.extra["schedule"] = [{"tag": t, "fixture_type": ft, "description": d, "connections": {}}
                                  for t, ft, d in rows]


# ============================================================================ plans

def _arrow(vc: ViewContext, tail: Pt, tip: Pt, head: float = 5.0, half: float = 1.6) -> None:
    pen = vc.pen("leader")
    vc.cv.line(tail, tip, pen)
    L = math.hypot(tip[0] - tail[0], tip[1] - tail[1])
    ux, uy = (tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L
    base = (tip[0] - ux * head, tip[1] - uy * head)
    vc.cv.polyline([tip, (base[0] - uy * half, base[1] + ux * half), (base[0] + uy * half, base[1] - ux * half)],
                   pen, closed=True, fill=pen.color)
    vc.obs.add_polyline([tail, tip], HARD)


def _edge_toward(tb: BBox, target: Pt) -> Pt:
    """Point on the tag outline (a stadium: straight top and bottom, round ends) facing ``target``."""
    cx, cy = (tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2
    r = (tb[3] - tb[1]) / 2
    half = max((tb[2] - tb[0]) / 2 - r, 0.0)

    def inside(px: float, py: float) -> bool:
        qx = min(max(px, cx - half), cx + half)
        return math.hypot(px - qx, py - cy) <= r

    dx, dy = target[0] - cx, target[1] - cy
    L = math.hypot(dx, dy) or 1.0
    lo, hi = 0.0, L
    for _ in range(40):
        mid = (lo + hi) / 2
        if inside(cx + dx / L * mid, cy + dy / L * mid):
            lo = mid
        else:
            hi = mid
    return (cx + dx / L * lo, cy + dy / L * lo)


def _tag(vc: ViewContext, center: Pt, text: str, shape: str = "oval", second: Optional[str] = None) -> BBox:
    tb = draw_tag_shape(vc, center, text, shape, second)
    vc.track(tb)
    vc.obs.add_box((tb[0] - 2.0, tb[1] - 2.0, tb[2] + 2.0, tb[3] + 2.0), HARD)
    return tb


def _record(vc: ViewContext, ftype: str, tag: str, bbox: BBox, tag_bbox: Optional[BBox]) -> FixtureRec:
    rec = FixtureRec(type=ftype, tag=tag, bbox=bbox, view_index=vc.view.index, tag_bbox=tag_bbox)
    vc.fixtures.append(rec)
    vc.obs.add_box(bbox, HARD)
    return rec


def _gray_fill(vc: ViewContext, pts: list[Pt]) -> None:
    vc.cv.polyline(pts, Pen(0.0, GRAY), closed=True, fill=GRAY, stroke=False)


def _block_letter(vc: ViewContext, ch: str, x: float, y: float, s: float) -> None:
    """A block capital as filled outlines (one closed path per stroke), cap height ``s``."""
    w, t = 0.62 * s, 0.16 * s
    if ch == "T":
        rects = [(x, y, x + w, y + t), (x + w / 2 - t / 2, y, x + w / 2 + t / 2, y + s)]
    elif ch == "L":
        rects = [(x, y, x + t, y + s), (x, y + s - t, x + w, y + s)]
    elif ch == "O":
        rects = [(x, y, x + w, y + t), (x, y + s - t, x + w, y + s), (x, y, x + t, y + s), (x + w - t, y, x + w, y + s)]
    else:  # a plain bar for any other letter
        rects = [(x, y, x + t, y + s), (x, y, x + w, y + t)]
    for a in rects:
        _gray_fill(vc, [(a[0], a[1]), (a[2], a[1]), (a[2], a[3]), (a[0], a[3])])


def _background(vc: ViewContext, w: float, h: float) -> None:
    """Screened architectural background: double-line walls, partitions and door swings."""
    t = 0.4
    for a, b in (((0, 0), (w, 0)), ((w, 0), (w, h)), ((w, h), (0, h)), ((0, h), (0, 0))):
        vc.mline(a, b, "wall", obstacle=1.0)
    vc.mrect(-t, -t, w + t, h + t, "wall")
    for k in range(1, 6):  # columns along the outside wall
        x = w * k / 6
        vc.mrect(x - 0.5, h + t, x + 0.5, h + t + 1.0, "wall")
        vc.mrect(x - 0.5, -t - 1.0, x + 0.5, -t, "wall")
    for k in range(8):  # door leaves and swings in the outside wall
        x = 3.0 + k * (w - 6.0) / 7.5
        c = vc.P((x, h + t + 1.2))
        vc.arc(c, vc.L(2.6), 0.0, 90.0, "door")
        vc.mline((x, h + t + 1.2), (x, h + t + 3.8), "door")


def _tiles(vc: ViewContext, x0: float, y0: float, x1: float, y1: float) -> None:
    """A screened floor-tile pattern (the background's own linework)."""
    x = x0
    while x <= x1 + 1e-9:
        vc.mline((x, y0), (x, y1), "arch")
        x += 0.5
    y = y0
    while y <= y1 + 1e-9:
        vc.mline((x0, y), (x1, y), "arch")
        y += 0.5


def _plan(sc: SheetContext, number: str, title: str, conv: ConventionOptions) -> None:
    frame(sc, number, [title])
    vc = sc.view(title, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    net = vc.net
    P = vc.P
    # screened background: the room and a corridor wall
    _background(vc, 64.0, 32.0)
    vc.mline((0, 18), (24, 18), "wall", obstacle=1.0)
    wc_tag, lv_tag = _schedule_rows(conv)[0][0], _schedule_rows(conv)[1][0]

    # cold water main with branches
    net.add("CW", 1.5, [(4.0, 8.0), (60.0, 8.0)], name="cw_main", labels=Label(mode="above", pref=0.12))

    # lavatories (one tag with two leaders, or one tag each)
    lavs = [fixture(vc, "LV", (x, 0.0), "S", tag=False if conv.two_lav_tag else lv_tag) for x in (10.0, 14.0)]
    for i, lv in enumerate(lavs):
        net.add("CW", 0.5, [(lv["cw"][0], 8.0), lv["cw"]], name=f"cw_lv{i}", labels=False)
    if conv.two_lav_tag:
        tb = _tag(vc, P((12.0, 13.0)), lv_tag)
        for lv in lavs:
            b = lv.rec.bbox
            tip = ((b[0] + b[2]) / 2, b[3] - 2.0)
            _arrow(vc, _edge_toward(tb, tip), tip)
            lv.rec.tag_bbox = tb

    # water hammer arresters: '"A"' + WHA with two arrows to two 1.3 pt squares
    def arresters(x0: float, x1: float, y_end: float, tag_center: Pt, short: bool) -> None:
        squares = []
        for k, xa in enumerate((x0, x1)):
            net.add("CW", 0.5, [(xa, 8.0), (xa, y_end)], name=f"cw_wha_{x0:g}_{k}", labels=False)
            c = P((xa, y_end))
            c = (c[0], c[1] + (0.9 if y_end > 8.0 else -0.9))
            sq = (c[0] - 0.65, c[1] - 0.65, c[0] + 0.65, c[1] + 0.65)
            vc.cv.rect(sq, Pen(0.4, BLACK), fill=BLACK)
            squares.append(sq)
        tb = _tag(vc, tag_center, "WHA")
        vc.text((tb[0] - 2.5, (tb[1] + tb[3]) / 2), "\"A\"", TAG_SIZE, anchor="r", valign="mid", role="tag")
        for sq in squares:
            tip = ((sq[0] + sq[2]) / 2, sq[1] if sq[1] > tb[3] else sq[3])
            tail = _edge_toward(tb, tip)
            if short:
                _arrow(vc, tail, tip, head=2.2, half=1.0)
            else:
                _arrow(vc, tail, tip)
            _record(vc, "arrester", "WHA", sq, tb)

    if conv.multi_leader:
        arresters(24.0, 27.0, 5.0, P((25.5, 1.8)), short=False)
    if conv.short_leaders:
        y_sq = P((0.0, 10.5))[1] + 0.9
        tag_h = tag_size("WHA", "oval")[1]
        arresters(36.0, 37.6, 10.5, (P((36.8, 0.0))[0], y_sq + 0.65 + 3.4 + tag_h / 2), short=True)

    # water closet (tag crossed by a screened line and brushed by a pipe)
    wc = fixture(vc, "WC", (46.0, 0.0), "S", tag=wc_tag, prefer="SE")
    net.add("CW", 1.0, [(wc["cw"][0], 8.0), wc["cw"]], name="cw_wc", labels=False)

    # trap primer with its own leader; optional detail half-bubble on the tag
    tp = fixture(vc, "TP", (20.0, 12.0), "S", tag=False)
    net.add("CW", 0.5, [(tp["cw"][0], 8.0), tp["cw"]], name="cw_tp", labels=False)
    net.add("CW", 0.5, [tp["out"], (20.0, 16.0), (28.0, 16.0)], token="T" if conv.legend_vocab else None,
            name="tp_line", labels=False)
    tp_tb = _tag(vc, P((24.5, 13.2)), "TP")
    tp_target = ((tp.rec.bbox[0] + tp.rec.bbox[2]) / 2 + 2.0, (tp.rec.bbox[1] + tp.rec.bbox[3]) / 2)
    _arrow(vc, _edge_toward(tp_tb, tp_target), (tp.rec.bbox[2], tp_target[1]))
    tp.rec.tag_bbox = tp_tb
    if conv.half_bubble:
        r = 9.0
        right = (tp_tb[0] + 0.2, (tp_tb[1] + tp_tb[3]) / 2)
        c = (right[0] - r - 6.0, right[1])
        vc.cv.line((c[0] - r, c[1]), right, vc.pen("tag"))  # divider, joined to the tag
        vc.cv.arc(c, r, 0.0, 180.0, vc.pen("tag"))
        vc.text((c[0], c[1] - 4.0), "3", 6.0, anchor="c", valign="mid", role="tag")
        vc.text((c[0], c[1] + 4.5), "P2.0", 5.5, anchor="c", valign="mid", role="tag")
        vc.obs.add_box((c[0] - r, c[1] - r, c[0] + r, c[1] + 8.0), HARD)

    # full-size hose bibb at the end of a cold-water pipe (control, found from the legend)
    hb = fixture(vc, "HB", (58.0, 0.0), "S", tag=False)
    net.add("CW", 0.75, [(58.0, 8.0), hb["cw"]], name="cw_hb", labels=False)

    # waste / vent
    net.add("SAN", 3.0, [(4.0, 26.0), (60.0, 26.0)], token="W", name="san_main", labels=Label(pref=0.15))
    net.add("VENT", 2.0, [(40.0, 26.0), (40.0, 22.0), (52.0, 22.0)], name="vent", labels=Label(pref=0.6))
    if conv.terminal_lookalike:
        _hb_glyph(vc.cv, P((52.0, 22.0)), vc.pen("fixture"))
    if conv.gray_symbols:
        _hb_glyph(vc.cv, P((30.0, 28.5)), Pen(0.3, GRAY))
    if conv.fire_group:
        c = P((8.0, 22.0))
        _fire_header_glyph(vc.cv, c, vc.pen("fixture"))
        vc.obs.add_box((c[0] - 16, c[1] - 8, c[0] + 14, c[1] + 8), HARD)

    if conv.equipment_hexagon:
        _humidifier(vc, (32.0, 20.0))

    if conv.gray_lettering:
        x, y = P((4.0, 30.0))
        for k, ch in enumerate("STOR"):
            _block_letter(vc, ch, x + 9.0 * k, y - 8.0, 8.0)
        _block_letter(vc, "T", x + 60.0, y - 8.0, 8.0)
        _block_letter(vc, "L", x + 80.0, y - 8.0, 8.0)
        # a stray OCR fragment inside the O's counter
        ox = x + 9.0 * 2
        vc.cv.text((ox + 2.0, y - 3.0), "L", 0.4, role="room", real=True, color=GRAY)
        # a rotated word crossing a detail bubble
        bc = P((56.0, 29.0))
        vc.cv.circle(bc, 9.0, vc.pen("anno"))
        vc.cv.line((bc[0] - 9.0, bc[1]), (bc[0] + 9.0, bc[1]), vc.pen("anno"))
        vc.cv.text((bc[0], bc[1] - 4.0), "1", 6.0, anchor="c", valign="mid", role="anno")
        vc.cv.text((bc[0], bc[1] + 4.5), "P5.1", 5.0, anchor="c", valign="mid", role="anno")
        for k in range(5):
            a = math.radians(30.0)
            px, py = bc[0] - 16.0 + 7.0 * k * math.cos(a), bc[1] + 10.0 - 7.0 * k * math.sin(a)
            _gray_fill(vc, [(px, py), (px + 4.0, py - 2.3), (px + 5.2, py - 0.2), (px + 1.2, py + 2.1)])
        vc.obs.add_box((x, y - 10.0, x + 100.0, y + 2.0), HARD)

    if conv.legend_vocab:  # a 'T' circle on the trap-primer tubing: the line type, not a device
        tc = P((26.0, 16.0))
        vc.cv.circle((tc[0], tc[1] - 9.0), 5.0, vc.pen("tag"))
        vc.cv.text((tc[0], tc[1] - 9.0), "T", 5.5, anchor="c", valign="mid", role="tag")
        vc.obs.add_box((tc[0] - 6, tc[1] - 15, tc[0] + 6, tc[1] - 3), HARD)

    def annotate() -> None:
        if conv.crossed_tags and wc.rec.tag_bbox is not None:
            t = wc.rec.tag_bbox
            cy = (t[1] + t[3]) / 2
            vc.cv.line((t[0] - 30.0, cy), (t[0] + 0.1, cy), Pen(0.3, GRAY))
            vc.cv.line((t[2] - 0.1, cy), (t[2] + 30.0, cy), Pen(0.3, GRAY))
            vc.cv.line((t[0] + 6.0, t[3] + 0.2), (t[2] + 40.0, t[3] + 0.2), vc.pen("pipe:SAN"))
        if conv.keynote_prefix:
            shape = "circle"
            keyed_note(vc, "1", P((30.0, 8.0)), prefer=(20.0, 26.0), shape=shape, prefix=conv.keynote_prefix)
            keyed_note(vc, "2", P((46.0, 26.0)), prefer=(20.0, -26.0), shape=shape, prefix=conv.keynote_prefix)
            keyed_note(vc, "3", P((60.0, 26.0)), prefer=(-20.0, -26.0), shape=shape, prefix=conv.keynote_prefix)

    vc.after_layout(annotate)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 40.0, "1", title, SCALE_TEXT)
    if conv.keynote_prefix:
        items = ["CONNECT NEW 1 1/2\" CW TO EXISTING 1 1/2\" CW MAIN. FIELD VERIFY LOCATION.",
                 "CONNECT NEW 3\" WASTE TO EXISTING 4\" SANITARY MAIN.",
                 "PROVIDE CLEANOUT AT END OF RUN."]
        keys = ["1", "2", "3"]
        if conv.keynote_missing:
            items, keys = items[:2], keys[:2]
        notes_block(sc, ORIGIN[0] + 800.0, ext[3] + 40.0, 420.0, "PLUMBING NOTES:", items,
                    marker_prefix=conv.keynote_prefix, keys=keys)


def _humidifier(vc: ViewContext, at: Pt, counted: bool = True) -> None:
    c = vc.P(at)
    s = 0.6 * PPF
    pen = vc.pen("fixture")
    vc.cv.rect((c[0] - s, c[1] - s, c[0] + s, c[1] + s), pen)
    vc.cv.line((c[0] - s, c[1] - s), (c[0] + s, c[1] + s), pen)
    bbox = (c[0] - s, c[1] - s, c[0] + s, c[1] + s)
    tb = _tag(vc, (c[0] + s + 22.0, c[1] - s - 12.0), "HU", shape="hexagon", second="1")
    vc.cv.line((tb[0], (tb[1] + tb[3]) / 2), (c[0] + s, c[1] - s * 0.5), vc.pen("leader"))
    if counted:
        _record(vc, "humidifier", "HU-1", bbox, tb)
    else:
        vc.obs.add_box(bbox, HARD)


def _plan_b(sc: SheetContext, number: str, title: str, conv: ConventionOptions) -> None:
    frame(sc, number, [title])
    vc = sc.view(title, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    _background(vc, 30.0, 20.0)
    _tiles(vc, 16.0, 11.0, 29.0, 19.0)
    wc = fixture(vc, "WC", (12.0, 0.0), "S", tag=_schedule_rows(conv)[0][0], prefer="SE")
    vc.net.add("CW", 1.0, [(4.0, 8.0), (wc["cw"][0], 8.0), wc["cw"]], name="cw_wc_b", labels=Label(pref=0.3))
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 40.0, "1", title, SCALE_TEXT)


def _mech(sc: SheetContext, number: str, title: str, conv: ConventionOptions) -> None:
    frame(sc, number, [title])
    vc = sc.view(title, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    _background(vc, 64.0, 32.0)
    _tiles(vc, 2.0, 22.0, 40.0, 31.0)
    duct = vc.pen("duct")
    y0, y1 = vc.P((0, 12.0))[1], vc.P((0, 13.2))[1]
    vc.cv.line(vc.P((4.0, 12.0)), vc.P((60.0, 12.0)), duct)
    vc.cv.line(vc.P((4.0, 13.2)), vc.P((60.0, 13.2)), duct)
    vc.text(((vc.P((14.0, 0))[0]), (y0 + y1) / 2), "18x12", 6.0, anchor="c", valign="mid", role="anno")
    if conv.equipment_hexagon:
        _humidifier(vc, (32.0, 20.0), counted=False)  # the same unit as on the plumbing plan
    if conv.louver_tag:
        c = vc.P((63.0, 6.0))
        vc.cv.rect((c[0] - 3.0, c[1] - 14.0, c[0] + 3.0, c[1] + 14.0), vc.pen("equip"))
        lc = (c[0] - 22.0, c[1])
        vc.cv.circle(lc, 6.0, vc.pen("tag"))
        vc.cv.text(lc, "L", 6.5, anchor="c", valign="mid", role="tag")
        vc.cv.line((lc[0] + 6.0, lc[1]), (c[0] - 3.0, c[1]), vc.pen("leader"))
        vc.obs.add_box((lc[0] - 7, lc[1] - 7, c[0] + 4, c[1] + 15), HARD)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 40.0, "1", title, SCALE_TEXT)


_BUILDERS: dict[str, Callable[[SheetContext, str, str, ConventionOptions], None]] = {
    "legend": _legend, "schedule": _schedule, "plan": _plan, "plan_b": _plan_b, "mech": _mech,
}


def with_options(name: str, **changes: Any) -> ConventionVariant:
    """A catalogue variant with some conventions changed (tests build their own mixes)."""
    v = CONVENTION_VARIANTS[name]
    return replace(v, name=f"{name}_custom", conv=replace(v.conv, **changes))


__all__ = ["ALL_ON", "CONVENTION_VARIANTS", "ConventionOptions", "ConventionVariant", "render_conventions",
           "with_options"]
