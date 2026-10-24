"""MEP1.0 — MEP LANDLORD COORDINATION (building A, 1/8" = 1'-0").

The landlord's shell coordination sheet that tenant sets often carry: the services the
landlord brings to the space, drawn as NEW work with loads (not "(E)"): the gas main from the
meter to the rooftop units with its CFH loads, the condensate from the units, a 2" cold-water
stub with its water meter (WM) and a 4" sanitary stub with a floor cleanout (FCO), circled
keynotes and the general M/E/P coordination notes. Its scope cues (``ScopeCues``) say that
none of it is in the tenant contract:

* a large rotated FOR REFERENCE ONLY stamp (``stamp``, ``stamp_angle``, ``stamp_size``);
* general note 1, "ALL M/E/P WORK SHOWN ON THIS PLAN SHALL BE PROVIDED BY THE LANDLORD ..."
  (``note``), worded so it wraps over two lines;
* the sheet title (``title``): LANDLORD / COORDINATION words support the cues but never
  exclude the sheet on their own.

The other notes deliberately carry the phrases that must NOT exclude a sheet: a bare
"PROVIDED BY LANDLORD", "LANDLORD SHALL PROVIDE ...". Truth: when the sheet is reference-only
its view is ``reference_only`` (nothing counted); otherwise the piping counts like any plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from . import building_a
from .frame import frame
from .geom import BBox, Pt, dist, inflate
from .layout import HARD
from .model import Label
from .symbols import arrow_leader, fixture, notes_block, view_title

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

SHEET_NUMBER = "MEP1.0"
SCALE_TEXT = "1/8\" = 1'-0\""
PPF = 9.0  # 1/8" = 1'-0" -> 0.125 in * 72 pt
ORIGIN = (150.0, 190.0)
RTUS = {"1": (64.0, 25.5, 72.5, 31.0), "2": (14.0, 29.0, 22.5, 34.5), "3": (80.0, 9.0, 88.5, 14.5)}

#: General note 1: the whole-sheet scope sentence.
SCOPE_NOTE = ("ALL M/E/P WORK SHOWN ON THIS PLAN SHALL BE PROVIDED BY THE LANDLORD UNDER THE SHELL "
              "IMPROVEMENT PHASE OF THE LEASE AGREEMENT UNLESS NOTED OTHERWISE.")
OTHER_NOTES = [
    "LANDLORD SHALL PROVIDE MINIMUM 4\" SANITARY STUB TO LOCATION SHOWN WITH FLOOR CLEANOUT.",
    "LANDLORD SHALL PROVIDE MINIMUM 2\" CW TO LOCATION SHOWN WITH WATER METER (WM).",
    "GAS PIPING TO ROOFTOP UNITS PROVIDED BY LANDLORD.",
    "TENANT CONTRACTOR SHALL VERIFY ALL POINTS OF CONNECTION PRIOR TO STARTING WORK.",
]
KEYNOTES = [
    "2\" CW STUB WITH WATER METER BY LANDLORD.",
    "4\" SANITARY STUB WITH FLOOR CLEANOUT BY LANDLORD.",
    "GAS SERVICE AND METER BY LANDLORD.",
    "CONDENSATE FROM ROOFTOP UNITS TO JANITOR SINK.",
]


@dataclass(frozen=True)
class ScopeCues:
    """What the landlord sheet (and, for the set-level cases, every sheet) says about scope."""

    stamp: Optional[str] = "FOR REFERENCE ONLY"  # the landlord sheet's stamp; None = no stamp
    stamp_angle: float = 90.0
    stamp_size: float = 30.0
    note: bool = True  # general note 1 (SCOPE_NOTE)
    title: tuple[str, ...] = ("MEP LANDLORD", "COORDINATION")
    #: Stamp lettered on EVERY sheet of the set (an issue status such as NOT FOR CONSTRUCTION,
    #: or a whole set stamped FOR REFERENCE ONLY), None = none.
    stamp_all: Optional[str] = None
    #: A note-size sentence on the tenant plan P1.0A naming an area shown for reference only.
    area_note: bool = False

    @property
    def title_text(self) -> str:
        return " ".join(self.title)


#: The loads lettered with the landlord's gas and condensate runs (run name -> second line).
LOADS = {"ll_gas_main": "(306.0 CFH)", "ll_gas_rtu2": "(84.5 CFH)", "ll_gas_rtu1": "(137.0 CFH)",
         "ll_gas_rtu3": "(84.5 CFH)", "ll_cd_rtu1": "(50 TON)"}


def build(sc: "SheetContext", cues: ScopeCues = ScopeCues(), reference: bool = True,
          loads: Optional[dict[str, str]] = None, title_override: Optional[str] = None) -> None:
    """Draw the landlord sheet. ``reference``: the sheet is expected to be read as not in the
    contract (its view is then ``reference_only`` in the truth). ``loads`` replaces some of
    :data:`LOADS` (the cross-sheet label cases, ``synth/crosscheck``); ``title_override`` the
    view title."""
    load = {**LOADS, **(loads or {})}
    area = frame(sc, SHEET_NUMBER, list(cues.title))
    view_name = title_override or "MEP COORDINATION PLAN"
    vc = sc.view(view_name, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    vc.view.reference_only = reference
    building_a.background(vc, dims=True)
    for num, b in RTUS.items():
        _rtu(vc, num, b)
    net = vc.net

    # ---------------------------------------------------------------- landlord services (new work, with loads)
    net.add("GAS", 1.25, [(93.0, 22.6), (40.0, 22.6)], riser_start=True, name="ll_gas_main",
            labels=[Label(pref=0.3, extra=load["ll_gas_main"]), Label(pref=0.85)])
    net.add("GAS", 1.0, [(40.0, 22.6), (20.0, 22.6), (20.0, 29.0)], name="ll_gas_rtu2",
            labels=Label(pref=0.4, seg=0, extra=load["ll_gas_rtu2"]))
    net.add("GAS", 1.0, [(68.0, 22.6), (68.0, 25.5)], name="ll_gas_rtu1",
            labels=Label(mode="leader", extra=load["ll_gas_rtu1"]))
    net.add("GAS", 1.0, [(84.0, 22.6), (84.0, 14.5)], name="ll_gas_rtu3",
            labels=Label(pref=0.5, extra=load["ll_gas_rtu3"]))
    net.add("CD", 1.25, [(64.0, 28.0), (31.0, 28.0)], riser_end=True, name="ll_cd_rtu1",
            labels=Label(pref=0.45, extra=load["ll_cd_rtu1"]))
    net.add("CD", 0.75, [(16.0, 34.5), (16.0, 38.0), (4.0, 38.0)], riser_end=True, name="ll_cd_rtu2",
            labels=Label(pref=0.55, seg=1))
    net.add("CD", 0.75, [(86.0, 9.0), (86.0, 4.0), (70.0, 4.0)], riser_end=True, name="ll_cd_rtu3",
            labels=Label(pref=0.5, seg=1))
    net.add("CW", 2.0, [(93.0, 19.0), (49.0, 19.0)], riser_start=True, name="ll_cw_stub", labels=Label(pref=0.35))
    fco = fixture(vc, "CO", (46.0, 49.4), "N", tag="FCO", prefer="W")
    net.add("SAN", 4.0, [fco["waste"], (46.0, 57.0)], name="ll_san_stub", labels=Label(pref=0.6))
    wm = vc.P((88.0, 19.0))
    vc.tag("WM", (wm[0] - 2.0, wm[1] - 2.0, wm[0] + 2.0, wm[1] + 2.0), prefer="N")

    def annotate() -> None:
        _circled_note(vc, "1", vc.P((49.0, 19.0)), prefer=(-20.0, -26.0))
        _circled_note(vc, "2", vc.P((46.0, 55.0)), prefer=(28.0, 10.0))
        _circled_note(vc, "3", vc.P((93.0, 22.6)), prefer=(16.0, 26.0))
        _circled_note(vc, "4", vc.P((31.0, 28.0)), prefer=(-22.0, 22.0))

    vc.after_layout(annotate)
    vc.finish()

    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 34.0, "1", view_name, SCALE_TEXT, north=True)
    if cues.stamp:
        rotated = abs(cues.stamp_angle) % 180.0 > 45.0
        # rotated: in the strip right of the plan; level: centred under the view title
        at = (ext[2] + 150.0, (ext[1] + ext[3]) / 2.0) if rotated else ((ext[0] + ext[2]) / 2.0, ext[3] + 110.0)
        _stamp(sc, cues, at)
    x_notes = ext[2] + 330.0
    width = 430.0
    notes = ([SCOPE_NOTE] if cues.note else []) + OTHER_NOTES
    y = notes_block(sc, x_notes, area[1] + 140.0, width, "GENERAL M/E/P COORDINATION NOTES:", notes)
    notes_block(sc, x_notes, y + 18.0, width, "KEYNOTES:", KEYNOTES)
    sc.truth.extra["scope"] = {
        "reference": reference,
        "stamp": cues.stamp,
        "note": SCOPE_NOTE if cues.note else None,
        "title": cues.title_text,
    }


def _stamp(sc: "SheetContext", cues: ScopeCues, center: Pt) -> None:
    assert cues.stamp is not None
    sc.cv.text(center, cues.stamp, cues.stamp_size, angle=cues.stamp_angle, anchor="c", valign="mid",
               role="anno", bold=True)


def stamp_sheet(sc: "SheetContext", text: str, size: float = 24.0) -> BBox:
    """A stamp across the top of the drawing area (``ScopeCues.stamp_all``): above every
    sheet's views and notes, left of the title block."""
    from .frame import drawing_area

    area = drawing_area(sc)
    return sc.cv.text((area[0] + 40.0, area[1] + 52.0), text, size, role="anno", bold=True)


def area_note(sc: "SheetContext") -> BBox:
    """A tenant plan's note naming one AREA shown for reference only (must not exclude the
    sheet): note-size, at the foot of the notes column."""
    from .frame import drawing_area

    area = drawing_area(sc)
    x = area[2] - 420.0
    y = area[3] - 150.0
    sc.cv.text((x, y), "NOTE:", 7.5, role="note", bold=True)
    sc.cv.text((x, y + 12.0), "RESTROOM PIPING IS SHOWN FOR REFERENCE ONLY ON THIS PLAN. SEE ENLARGED", 6.0,
               role="note")
    return sc.cv.text((x, y + 20.1), "PLANS ON SHEET P1.1 FOR ALL WORK IN THE RESTROOMS.", 6.0, role="note")


def _rtu(vc: "ViewContext", num: str, b: tuple[float, float, float, float]) -> None:
    x0, y0, x1, y1 = b
    vc.mrect(x0, y0, x1, y1, "equip", obstacle=HARD)
    vc.mrect(x0 + 0.6, y0 + 0.6, x0 + 3.6, y1 - 0.6, "equip")
    p0, p1 = vc.P((x0, y0)), vc.P((x1, y1))
    vc.tag("RTU", (p0[0], p0[1], p1[0], p1[1]), shape="hexagon", second=num, prefer="NE")


def _circled_note(vc: "ViewContext", number: str, target: Pt, *, prefer: Pt) -> BBox:
    """Keynote number in a circle with an arrow leader to ``target`` (sheet), at the clearest
    spot around the target (run after labels are placed)."""
    from shapely.geometry import LineString, box

    r = 6.5
    pa = math.atan2(prefer[1], prefer[0])
    best = None
    for k in range(16):
        ang = pa + math.radians(22.5 * ((k + 1) // 2) * (1 if k % 2 else -1))
        for d in (26.0, 36.0, 48.0):
            c = (target[0] + math.cos(ang) * d, target[1] + math.sin(ang) * d)
            b = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
            score = vc.obs.score(box(*inflate(b, 1.0))) - d * 0.03 - k * 0.15
            hard, soft = vc.obs.hits(LineString([c, target]).buffer(0.2))
            score -= 1.2 * max(0, hard - 1) + 0.3 * soft
            if best is None or score > best[0]:
                best = (score, c)
    assert best is not None
    c = best[1]
    vc.cv.circle(c, r, vc.pen("note"))
    vc.cv.text(c, number, 6.5, anchor="c", valign="mid", role="note")
    L = dist(c, target)
    tail = (c[0] + (target[0] - c[0]) / L * r, c[1] + (target[1] - c[1]) / L * r)
    arrow_leader(vc, tail, target)
    b = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
    vc.track(b)
    vc.obs.add_box(b, HARD)
    vc.obs.add_polyline([tail, target], HARD)
    return b
