"""New vs existing from the line weight, and leader conventions seen on real sets
(``docs/realset/PLAN.md`` Track E), as a one-sheet synthetic plan with exact truth.

Every convention is an option of :class:`ExistingOptions` (all off by default); the committed
variants (``VARIANTS``) never use this module, so they stay byte-identical. The existing-work pen
itself is ``RenderOptions.existing_pen`` ('same' by default; 'thin': existing pipe in one 0.25 pt
black pen that keeps its system's dash pattern). Build in memory with :func:`render_existing`.

The plan (1/4" = 1'-0"): existing 2" CW, 1" gas and 4" sanitary mains labelled (E), each with an
unlabelled existing branch; a new 1 1/2" CW main tying into the existing CW main, new 3/4" and
1/2" CW branches, an unlabelled new 1/2" CW tie-in between the new and the existing main, a new
3" waste tying into the existing sanitary main with three 2" vents and a 2" waste arm off it. Options:

* ``all_existing``: no new work at all, two rooftop-unit outlines drawn in the existing pen and
  unlabelled existing condensate and gas at the units, tied to no labelled main (the client's
  overall plan P1.0A: expect 0 new LF).
* ``leader_to_junction``: the 2" vent is labelled by a multileader whose arrow lands on the tee
  where it leaves the 3" waste (the waste is labelled along itself).
* ``trap_at_arm_end``: the 2" waste arm ends at a trap circle beyond the pipe's end; its label's
  arrow lands on the circle.
* ``straight_landing_leader``: the 1/2" CW branch is labelled by a leader drawn straight out of
  the text's middle line (no bend) to an arrowhead on the pipe.
* ``gray_arch_near_labels``: a screened gray architectural stroke (with a small gray tick at its
  far end) starts right at the 3/4" CW label and runs to the existing CW main.
* ``tag_leader_near_landing``: a keyed-note circle whose slanted leader passes right beside the
  far end of the vent label's text.
* ``enlarged_plan``: a second plan view (an enlarged plan) drafted entirely in the thin pen for
  new work: its three labelled pipes and an unlabelled branch are new (per-view pen status).
* Control ``gas_control``: two more existing gas lines labelled (E) and an unconnected,
  unlabelled new gas line, all in the gas pen: one pen per system is not a status pen.
* ``new_by_leaders`` (a plan of its own): existing CW, gas and condensate mains labelled (E)
  along the pipe, new CW and vents in the same pen labelled by leaders, new soil labelled along
  the pipe, an unlabelled new CW branch and an unlabelled new gas line. With one pen for water,
  gas and vents (``pen_mode='mono'``) the (E) labels along that pen must not make it the
  existing-work pen: the leaders' new labels say new work is drawn in it too.

``RenderOptions.existing_pen`` 'heavy', 'screened' and 'colour' draw existing work heavier than
new work, in a halftone gray, or in one coloured pen (conventions of other offices; not tuned on).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

import pikepdf

from app import pdfdraw

from .build import _save, _seed, outline_text
from .canvas import Canvas, text_width
from .conventions import _background, _tiles
from .context import SheetContext, ViewContext
from .frame import SHEET_SIZES, frame
from .geom import Pt
from .layout import HARD
from .model import Label
from .network import LABEL_SIZE
from .styles import BLACK, GRAY, Pen, RenderOptions
from .symbols import view_title
from .truth import PageTruth, set_truth

PPF = 18.0  # 1/4" = 1'-0"
SCALE_TEXT = "1/4\" = 1'-0\""
ORIGIN = (200.0, 230.0)
ENLARGED_ORIGIN = (1700.0, 1150.0)


@dataclass(frozen=True)
class ExistingOptions:
    all_existing: bool = False
    leader_to_junction: bool = False
    trap_at_arm_end: bool = False
    straight_landing_leader: bool = False
    gray_arch_near_labels: bool = False
    tag_leader_near_landing: bool = False
    enlarged_plan: bool = False
    gas_control: bool = False
    new_by_leaders: bool = False


@dataclass(frozen=True)
class ExistingVariant:
    name: str
    description: str
    conv: ExistingOptions
    opts: RenderOptions = field(default_factory=RenderOptions)
    sheet_size: str = "ARCH_D"

    def render(self) -> tuple[bytes, dict[str, Any]]:
        return render_existing(self)


LEADERS = dict(leader_to_junction=True, trap_at_arm_end=True, straight_landing_leader=True,
               gray_arch_near_labels=True, tag_leader_near_landing=True)
ALL_ON = ExistingOptions(enlarged_plan=True, **LEADERS)

#: The tuning variant, and variants the rules were not tuned on (monochrome pens, a half-size
#: print, outlined text read back with OCR), plus the controls.
EXISTING_VARIANTS: dict[str, ExistingVariant] = {v.name: v for v in [
    ExistingVariant("ex_thin", "Existing work in the thin pen, every leader convention, enlarged plan.", ALL_ON,
                    RenderOptions(existing_pen="thin")),
    ExistingVariant("ex_thin_mono", "As ex_thin with monochrome system pens.", ALL_ON,
                    RenderOptions(existing_pen="thin", pen_mode="mono")),
    ExistingVariant("ex_thin_half", "As ex_thin printed half size on 11x17.", ALL_ON,
                    RenderOptions(existing_pen="thin", scale=0.5), sheet_size="ANSI_D"),
    ExistingVariant("ex_thin_outlined", "As ex_thin, half size, text as glyph outlines (OCR).", ALL_ON,
                    RenderOptions(existing_pen="thin", scale=0.5, outlined=True), sheet_size="ANSI_D"),
    ExistingVariant("ex_heavy", "As ex_thin with existing work drawn heavier than new work.", ALL_ON,
                    RenderOptions(existing_pen="heavy")),
    ExistingVariant("ex_screened", "As ex_thin with existing work in a halftone gray.", ALL_ON,
                    RenderOptions(existing_pen="screened")),
    ExistingVariant("ex_colour_mono", "As ex_thin, monochrome system pens, existing work in one coloured pen.",
                    ALL_ON, RenderOptions(existing_pen="colour", pen_mode="mono")),
    ExistingVariant("ex_mono_leaders", "Control: one pen for water, gas and vents; (E) mains labelled along the "
                    "pipe, new work in that pen labelled by leaders.", ExistingOptions(new_by_leaders=True),
                    RenderOptions(pen_mode="mono")),
    ExistingVariant("ex_all_existing", "An overall plan of existing work only, RTU outlines in the thin pen.",
                    ExistingOptions(all_existing=True), RenderOptions(existing_pen="thin")),
    ExistingVariant("ex_same", "Control: existing work in its system's pen (labels decide), every leader "
                    "convention, three (E) gas lines and unlabelled new gas.",
                    ExistingOptions(gas_control=True, **LEADERS)),
    ExistingVariant("ex_none", "The same plan with every option off.", ExistingOptions()),
]}


def render_existing(variant: ExistingVariant) -> tuple[bytes, dict[str, Any]]:
    w_sheet, h_sheet = SHEET_SIZES[variant.sheet_size]
    opts = variant.opts
    doc = pikepdf.new()
    ocgs: dict[str, tuple[str, Any]] = {}
    number, title = "P1.0", "PLUMBING PLAN"
    wd, hd = w_sheet * opts.scale, h_sheet * opts.scale
    page = pdfdraw.new_page(doc, wd, hd, 0)
    cv = Canvas(doc, page, opts, ocgs, random.Random(_seed("canvas", str(opts.seed), number, "existing")))
    truth = PageTruth(index=0, sheet_number=number, title=title, discipline="plumbing", sheet_type="plan",
                      width=wd, height=hd, rotation=0, scale=opts.scale)
    sc = SheetContext(cv, truth, w_sheet, h_sheet, seed=_seed("layout", "existing", number))
    frame(sc, number, [title])
    _plan(sc, title, variant.conv)
    if variant.conv.enlarged_plan:
        _enlarged(sc)
    cv.commit()
    pdf = _save(doc, variant.name)
    if opts.outlined:
        pdf = outline_text(pdf, variant.name)
    info = {"pen_mode": opts.pen_mode, "existing_pen": opts.existing_pen, "display_scale": opts.scale,
            "sheet_size": variant.sheet_size, "conventions": {k: v for k, v in variant.conv.__dict__.items() if v}}
    return pdf, set_truth(variant.name, f"{variant.name}.pdf", variant.description, info, [truth.to_dict()])


# ============================================================================ drawing helpers

def _arrowhead(vc: ViewContext, tail: Pt, tip: Pt, pen: Pen, size: float = 4.0, half: float = 1.4) -> None:
    L = math.dist(tail, tip)
    ux, uy = (tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L
    base = (tip[0] - ux * size, tip[1] - uy * size)
    vc.cv.polyline([tip, (base[0] - uy * half, base[1] + ux * half), (base[0] + uy * half, base[1] - ux * half)],
                   pen, closed=True, fill=pen.color)


def _landing_label(vc: ViewContext, text: str, tip: Pt, elbow: Pt) -> None:
    """Multileader: arrow at ``tip``, leg to ``elbow``, a short landing, then the text."""
    side = 1.0 if elbow[0] >= tip[0] else -1.0
    end = (elbow[0] + side * 9.0, elbow[1])
    pen = vc.pen("leader")
    vc.cv.polyline([tip, elbow, end], pen)
    _arrowhead(vc, elbow, tip, pen)
    w = text_width(text, LABEL_SIZE)
    vc.text((end[0] + side * (3.0 + w / 2), elbow[1]), text, LABEL_SIZE, anchor="c", valign="mid", role="label",
            real=True)


def _straight_label(vc: ViewContext, text: str, center: Pt, tip: Pt) -> None:
    """Text, then a leader straight out of its middle line to an arrowhead at ``tip``."""
    w = text_width(text, LABEL_SIZE)
    vc.text(center, text, LABEL_SIZE, anchor="c", valign="mid", role="label", real=True)
    side = 1.0 if tip[0] >= center[0] else -1.0
    start = (center[0] + side * (w / 2 + 3.0), center[1])
    pen = vc.pen("leader")
    vc.cv.polyline([start, (start[0] + side * 9.0, start[1]), tip], pen)
    _arrowhead(vc, start, tip, pen)


# ============================================================================ the plan

def _plan(sc: SheetContext, title: str, conv: ExistingOptions) -> None:
    vc = sc.view(title, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    net = vc.net
    P = vc.P
    _background(vc, 64.0, 36.0)  # screened room linework (a real sheet has plenty)
    _tiles(vc, 2.0, 26.0, 14.0, 32.0)  # ceiling tiles clear of the piping
    _tiles(vc, 46.0, 20.0, 62.0, 32.0)
    vc.mline((0, 18), (16, 18), "wall", obstacle=1.0)
    vc.mline((48, 18), (66, 18), "wall", obstacle=1.0)
    if conv.new_by_leaders:
        _new_by_leaders(vc)
        _finish(sc, vc, title)
        return

    # existing mains, each labelled (E), with an unlabelled existing branch
    net.add("CW", 2.0, [(4.0, 4.0), (64.0, 4.0)], existing=True, name="e_cw", labels=Label(pref=0.1))
    net.add("CW", 2.0, [(14.0, 4.0), (14.0, 1.0)], existing=True, name="e_cw_br", labels=False)
    net.add("GAS", 1.0, [(4.0, 12.0), (36.0, 12.0)], existing=True, name="e_gas", labels=Label(pref=0.25))
    net.add("GAS", 1.0, [(30.0, 12.0), (30.0, 15.0)], existing=True, name="e_gas_br", labels=False)
    net.add("SAN", 4.0, [(4.0, 34.0), (64.0, 34.0)], existing=True, name="e_san", labels=Label(pref=0.12))
    net.add("SAN", 4.0, [(58.0, 34.0), (58.0, 38.0)], existing=True, name="e_san_br", labels=False)
    if conv.gas_control:
        for k, y in enumerate((40.0, 44.0)):
            net.add("GAS", 1.0, [(4.0, y), (30.0, y)], existing=True, name=f"e_gas_ctl{k}", labels=Label(pref=0.5))
        net.add("GAS", 1.0, [(38.0, 42.0), (60.0, 42.0)], name="n_gas_ctl", labels=False)
    if conv.all_existing:
        pen = Pen(0.25, BLACK) if sc.opts.existing_pen == "thin" else vc.pen("equip")
        for x0, y0 in ((37.0, 9.0), (46.0, 9.0)):  # rooftop units drawn in the existing pen
            vc.cv.polyline([P((x0, y0)), P((x0 + 6.0, y0)), P((x0 + 6.0, y0 + 6.0)), P((x0, y0 + 6.0))], pen,
                           closed=True)
            vc.cv.polyline([P((x0, y0)), P((x0 + 6.0, y0 + 6.0))], pen)
            vc.obs.add_box((*P((x0, y0)), *P((x0 + 6.0, y0 + 6.0))), HARD)
        # unlabelled existing condensate and gas at the units, tied to no labelled main
        net.add("CD", 0.75, [(40.0, 15.0), (40.0, 22.0), (28.0, 22.0)], existing=True, name="e_cd", labels=False)
        net.add("GAS", 1.0, [(49.0, 9.0), (49.0, 6.0), (56.0, 6.0)], existing=True, name="e_gas2", labels=False)
        _finish(sc, vc, title)
        return

    # new work
    net.add("CW", 1.5, [(24.0, 4.0), (24.0, 8.0), (60.0, 8.0)], name="n_cw", labels=Label(pref=0.55))
    cw2 = net.add("CW", 0.75, [(44.0, 8.0), (44.0, 15.0)], name="n_cw2", labels=Label(mode="above", pref=0.6))
    net.add("CW", 0.5, [(52.0, 8.0), (52.0, 15.0)], name="n_cw3",
            labels=False if conv.straight_landing_leader else Label(pref=0.6))
    net.add("CW", 0.5, [(36.0, 8.0), (36.0, 4.0)], name="n_tie", labels=False)  # unlabelled new tie-in
    net.add("SAN", 3.0, [(44.0, 34.0), (44.0, 24.0), (16.0, 24.0)], name="n_san", labels=Label(pref=0.75))
    net.add("VENT", 2.0, [(30.0, 24.0), (30.0, 16.0)], name="n_vent",
            labels=False if conv.leader_to_junction else Label(pref=0.5))
    for k, x in enumerate((36.0, 40.0)):  # more vents in the vent pen
        net.add("VENT", 2.0, [(x, 24.0), (x, 16.0)], name=f"n_vent{k + 2}", labels=Label(pref=0.5))
    net.add("SAN", 2.0, [(22.0, 24.0), (22.0, 29.0)], name="n_arm",
            labels=False if conv.trap_at_arm_end else Label(pref=0.5))

    def annotate() -> None:
        h = LABEL_SIZE
        if conv.leader_to_junction:
            tip = P((30.0, 24.0))
            tip = (tip[0] - 0.6, tip[1] - 0.6)
            _landing_label(vc, '2"V', tip, (tip[0] - 30.0, tip[1] - 26.0))
            if conv.tag_leader_near_landing:  # a keyed note's leader passing the text's far end
                text_left = tip[0] - 30.0 - 9.0 - 3.0 - text_width('2"V', h)
                c = (text_left - 18.0, tip[1] - 26.0 - 22.0)
                vc.cv.circle(c, 7.0, vc.pen("tag"))
                vc.text(c, "1", 6.0, anchor="c", valign="mid", role="tag")
                a = (c[0] + 5.0, c[1] + 5.0)
                b = (text_left - 1.5, tip[1] - 26.0 + 2.0)
                b2 = (b[0] + (b[0] - a[0]) * 0.9, b[1] + (b[1] - a[1]) * 0.9)
                vc.cv.polyline([a, b2], vc.pen("leader"))
                _arrowhead(vc, a, b2, vc.pen("leader"))
        if conv.trap_at_arm_end:
            end = P((22.0, 29.0))
            c = (end[0], end[1] + 2.4)
            vc.cv.circle(c, 1.6, vc.pen("pipe:SAN"))  # the trap, beyond the arm's end
            tip = (c[0] + 1.3, c[1] + 1.3)
            _landing_label(vc, '2"W', tip, (tip[0] + 22.0, tip[1] + 22.0))
        if conv.straight_landing_leader:
            x = P((52.0, 12.0))
            _straight_label(vc, '1/2"CW', (x[0] + 70.0, x[1]), (x[0] + 0.4, x[1]))
        if conv.gray_arch_near_labels and cw2.labels and cw2.labels[0].bbox is not None:
            b = cw2.labels[0].bbox
            start = (b[2] + 0.8, (b[1] + b[3]) / 2)
            main_y = P((0.0, 4.0))[1]
            far = (start[0] + 10.0, main_y + 0.5)
            gray = Pen(0.30, GRAY)
            vc.cv.polyline([start, far], gray)
            vc.cv.polyline([far, (far[0] - 1.2, far[1] - 2.8), (far[0] + 1.2, far[1] - 2.8)], gray, closed=True,
                           fill=GRAY)

    vc.after_layout(annotate)
    _finish(sc, vc, title)


def _new_by_leaders(vc: ViewContext) -> None:
    net = vc.net
    net.add("CW", 2.0, [(4.0, 4.0), (64.0, 4.0)], existing=True, name="e_cw", labels=Label(pref=0.1))
    net.add("GAS", 1.0, [(4.0, 12.0), (36.0, 12.0)], existing=True, name="e_gas", labels=Label(pref=0.25))
    net.add("CD", 0.75, [(40.0, 12.0), (62.0, 12.0)], existing=True, name="e_cd", labels=Label(pref=0.5))
    net.add("CW", 1.5, [(24.0, 4.0), (24.0, 8.0), (60.0, 8.0)], name="n_cw", labels=Label(mode="leader", pref=0.6))
    net.add("CW", 0.75, [(44.0, 8.0), (44.0, 11.0)], name="n_cw2", labels=Label(mode="leader", pref=0.5))
    net.add("CW", 0.75, [(56.0, 8.0), (56.0, 10.5)], name="n_cw3", labels=False)  # unlabelled new branch
    net.add("SAN", 3.0, [(44.0, 34.0), (44.0, 24.0), (16.0, 24.0)], name="n_san", labels=Label(pref=0.75))
    net.add("SAN", 4.0, [(4.0, 34.0), (44.0, 34.0)], name="n_san4", labels=Label(pref=0.3))
    net.add("SAN", 2.0, [(22.0, 24.0), (22.0, 29.0)], name="n_arm", labels=Label(pref=0.5))
    for k, x in enumerate((30.0, 36.0, 40.0)):
        net.add("VENT", 2.0, [(x, 24.0), (x, 16.0)], name=f"n_vent{k}", labels=Label(mode="leader", pref=0.5))
    net.add("GAS", 1.0, [(8.0, 40.0), (30.0, 40.0)], name="n_gas", labels=False)  # unlabelled new gas


def _finish(sc: SheetContext, vc: ViewContext, title: str) -> None:
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 40.0, "1", title, SCALE_TEXT)


def _enlarged(sc: SheetContext) -> None:
    """A second plan view drafted in the thin pen for new work (per-view pen status)."""
    title = "ENLARGED PLUMBING PLAN"
    vc = sc.view(title, "plan", ENLARGED_ORIGIN, number="2", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    _background(vc, 26.0, 15.0)
    net = vc.net
    net.new_pen = Pen(0.25, BLACK)
    net.add("CW", 1.0, [(1.0, 3.0), (25.0, 3.0)], name="x_cw", labels=Label(pref=0.3))
    net.add("HW", 1.0, [(1.0, 7.0), (25.0, 7.0)], name="x_hw", labels=Label(pref=0.3))
    net.add("SAN", 3.0, [(1.0, 12.0), (25.0, 12.0)], name="x_san", labels=Label(pref=0.3))
    net.add("CW", 1.0, [(16.0, 3.0), (16.0, 1.0)], name="x_cw_br", labels=False)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ENLARGED_ORIGIN[0], ext[3] + 40.0, "2", title, SCALE_TEXT)
