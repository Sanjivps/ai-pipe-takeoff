"""Cross-sheet label cases: a landlord sheet with NO scope cue, and a demolition plan.

Track A2 of docs/realset/PLAN.md: when the landlord's coordination sheet (``sheet_mep10``)
carries neither the FOR REFERENCE ONLY stamp nor the "all work by the landlord" note, the
evidence left is that the tenant's own plans of the same building draw its runs as existing
work with the same loads (M1.0 letters ``(E)1-1/4"G`` / ``(306.0 CFH)``, ``(E)1"G`` /
``(84.5 CFH)`` and ``(137.0 CFH)``). The engine compares the labels across the sheets of the
same area (shared grid bubbles: every sheet of building A has the column grid).

Cases (``CROSSCHECK_CASES``, rendered in memory by tests/test_reconcile.py; not committed;
each also as outlines read with OCR, ``_outlined``). ``extra.crosscheck`` on the cue-less
sheet states the expected decision:

=========================  ==================================================================
xcheck_nocue               MEP1.0 with no stamp, no note, title MEP LANDLORD COORDINATION
                           (title words alone never exclude), with P1.0A and M1.0: 4 of its
                           5 loaded labels repeat M1.0's existing ones -> the whole-sheet rule
                           holds, MEP1.0 starts out of the takeoff (truth: reference_only).
                           When a reading loses labels (OCR of the outlined twin misses the
                           leader label, leaving 4 loaded labels, below the 5 the rule
                           needs), the per-run rule must still send the gas to review.
xcheck_partial             The same sheet with three of the loads differing from M1.0 (2 of
                           5 repeat): the sheet stays in; the gas network (one connected run
                           carrying two repeated loads) goes to review, the condensate does
                           not. Nothing is excluded (truth: counted).
xcheck_demolition          A MECHANICAL DEMOLITION PLAN drawing the gas and condensate as
                           existing with the same sizes and loads, "TO BE REMOVED", beside a
                           new-work plan of the same runs (the MEP1.0 drawing titled
                           MECHANICAL NEW WORK PLAN): replacement in kind. The new plan stays
                           new, in the takeoff, with nothing sent to review.
xcheck_replacement         Replacement in kind said only in a general note: M1.0E, a plain
                           MECHANICAL ROOF PLAN (no DEMOLITION or EXISTING title, nothing
                           lettered beside the runs) drawing the same runs and loads as
                           existing, with "... SHALL BE REMOVED AND REPLACED IN KIND" in its
                           notes, beside the new-work plan (MEP1.0, no cue) and P1.0A. The
                           new-work plan stays in the takeoff (its gas goes to review).
xcheck_phased              MEP1.0 titled MECHANICAL PLAN - PHASE 1, no other cue, with P1.0A
                           and M1.0 drawing its runs as existing (phase 2): the landlord case
                           exactly, but both phases are in the estimate, so the sheet stays
                           in (its gas goes to review).
=========================  ==================================================================
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Optional

from . import building_a
from .build import SheetDef
from .frame import frame
from .landlord import LandlordVariant, _with
from .model import Label
from .sheet_mep10 import ORIGIN, PPF, RTUS, SCALE_TEXT, ScopeCues, _rtu
from .sheet_mep10 import build as build_mep10
from .styles import RenderOptions
from .symbols import notes_block, view_title

if TYPE_CHECKING:
    from .context import SheetContext

NO_CUE = ScopeCues(stamp=None, note=False)
#: xcheck_partial: loads that M1.0 does not letter (its RTU 1 and 3 branches, the 1-1/4" CD).
PARTIAL_LOADS = {"ll_gas_rtu1": "(160.0 CFH)", "ll_gas_rtu3": "(92.0 CFH)"}
DEMO_NUMBER = "M1.0D"
EXISTING_NUMBER = "M1.0E"
EXISTING_TITLE = ("MECHANICAL", "ROOF PLAN")
REPLACEMENT_NOTES = [
    "EXISTING ROOFTOP UNITS AND THEIR GAS AND CONDENSATE PIPING SHALL BE REMOVED AND REPLACED IN KIND.",
    "SEE MEP1.0 FOR THE NEW PIPING.",
]
DEMO_TITLE = ("MECHANICAL", "DEMOLITION PLAN")
NEW_WORK_TITLE = ("MECHANICAL", "NEW WORK PLAN")


@dataclass(frozen=True)
class CrossCheckVariant(LandlordVariant):
    """A landlord-style set whose MEP1.0 carries ``loads`` / ``view_title`` overrides; with
    ``demolition`` a demolition plan of the same runs is added as sheet M1.0D.

    ``expect``: the decision on MEP1.0 (``reference`` = starts out of the takeoff;
    ``review`` = the named runs are sent to review)."""

    loads: dict[str, str] = field(default_factory=dict)
    view_title: Optional[str] = None
    expect: dict[str, Any] = field(default_factory=dict)

    def sheet_defs(self) -> dict[str, SheetDef]:
        defs = dict(super().sheet_defs())
        mep = defs["MEP1.0"]
        builder = partial(build_mep10, cues=self.cues, reference=self.reference, loads=dict(self.loads),
                          title_override=self.view_title)
        defs["MEP1.0"] = replace(mep, builder=_with(builder, partial(_note_expectation, expect=self.expect)))
        defs[DEMO_NUMBER] = SheetDef(DEMO_NUMBER, " ".join(DEMO_TITLE), "mechanical", "plan", build_demolition)
        defs[EXISTING_NUMBER] = SheetDef(EXISTING_NUMBER, " ".join(EXISTING_TITLE), "mechanical", "plan",
                                         build_existing)
        return defs

    def variant_info(self) -> dict[str, Any]:
        info = super().variant_info()
        info["crosscheck"] = {"loads": dict(self.loads), "view_title": self.view_title, "expect": dict(self.expect)}
        return info


def _note_expectation(sc: "SheetContext", expect: dict[str, Any]) -> None:
    sc.truth.extra["crosscheck"] = dict(expect)


def build_demolition(sc: "SheetContext") -> None:
    """M1.0D: the landlord's gas and condensate runs drawn as existing, with their loads, to
    be removed (replacement in kind: the new-work plan draws the same runs as new)."""
    _existing_runs(sc, DEMO_NUMBER, DEMO_TITLE, "MECHANICAL DEMOLITION PLAN", "DEMOLITION NOTES:", [
        "EXISTING GAS PIPING AND CONDENSATE SHOWN TO BE REMOVED BACK TO THE METER AND CAPPED.",
        "EXISTING ROOFTOP UNITS TO BE REMOVED AND REPLACED IN KIND. SEE NEW WORK PLAN.",
    ])


def build_existing(sc: "SheetContext") -> None:
    """M1.0E: the same existing runs and loads on a plainly titled plan; the removal is said
    only in its general notes (replacement in kind as many sets draw it)."""
    _existing_runs(sc, EXISTING_NUMBER, EXISTING_TITLE, "MECHANICAL ROOF PLAN", "GENERAL NOTES:", REPLACEMENT_NOTES)


def _existing_runs(sc: "SheetContext", number: str, title: tuple[str, ...], view_name: str, notes_title: str,
                   notes: list[str]) -> None:
    area = frame(sc, number, list(title))
    vc = sc.view(view_name, "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    building_a.background(vc, dims=False)
    for num, b in RTUS.items():
        _rtu(vc, num, b)
    net = vc.net
    net.add("GAS", 1.25, [(93.0, 22.6), (40.0, 22.6)], existing=True, riser_start=True, name="demo_gas_main",
            labels=Label(pref=0.3, extra="(306.0 CFH)"))
    net.add("GAS", 1.0, [(40.0, 22.6), (20.0, 22.6), (20.0, 29.0)], existing=True, name="demo_gas_rtu2",
            labels=Label(pref=0.4, seg=0, extra="(84.5 CFH)"))
    net.add("GAS", 1.0, [(68.0, 22.6), (68.0, 25.5)], existing=True, name="demo_gas_rtu1",
            labels=Label(mode="leader", extra="(137.0 CFH)"))
    net.add("GAS", 1.0, [(84.0, 22.6), (84.0, 14.5)], existing=True, name="demo_gas_rtu3",
            labels=Label(pref=0.5, extra="(84.5 CFH)"))
    net.add("CD", 1.25, [(64.0, 28.0), (31.0, 28.0)], existing=True, riser_end=True, name="demo_cd_rtu1",
            labels=Label(pref=0.45, extra="(50 TON)"))
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 34.0, "1", view_name, SCALE_TEXT, north=True)
    notes_block(sc, ext[2] + 330.0, area[1] + 140.0, 430.0, notes_title, notes)


_OUTLINED = RenderOptions(scale=0.5, outlined=True)
_SHEETS = ("MEP1.0", "P1.0A", "M1.0")


def _pair(v: CrossCheckVariant) -> tuple[CrossCheckVariant, CrossCheckVariant]:
    return v, replace(v, name=f"{v.name}_outlined", opts=_OUTLINED, sheet_size="ANSI_D")


_CASES = [
    _pair(CrossCheckVariant(
        "xcheck_nocue", "landlord sheet with no stamp or note; its loads repeat M1.0's existing ones",
        _SHEETS, cues=NO_CUE, reference=True, expect={"reference": True, "fallback_review": ["GAS"]})),
    _pair(CrossCheckVariant(
        "xcheck_partial", "landlord sheet with no cue, two of five loads repeated: the gas network to review",
        _SHEETS, cues=NO_CUE, reference=False, loads=PARTIAL_LOADS,
        expect={"reference": False, "review": ["GAS"], "not_review": ["CD", "CW", "SAN"]})),
    _pair(CrossCheckVariant(
        "xcheck_demolition", "demolition plan of the same runs and loads beside the new-work plan: stays new",
        ("MEP1.0", DEMO_NUMBER), cues=replace(NO_CUE, title=NEW_WORK_TITLE), reference=False,
        view_title="MECHANICAL NEW WORK PLAN",
        expect={"reference": False, "review": [], "not_review": ["GAS", "CD", "CW", "SAN"]})),
    _pair(CrossCheckVariant(
        "xcheck_replacement", "existing plan of the same runs and loads, removal said only in a general note",
        ("MEP1.0", EXISTING_NUMBER, "P1.0A"), cues=replace(NO_CUE, title=("MECHANICAL", "PLAN")), reference=False,
        view_title="MECHANICAL PLAN", expect={"reference": False, "review": ["GAS"], "not_review": ["CW", "SAN"]})),
    _pair(CrossCheckVariant(
        "xcheck_phased", "phase 1 sheet whose runs the phase 2 plans draw as existing", _SHEETS,
        cues=replace(NO_CUE, title=("MECHANICAL PLAN", "PHASE 1")), reference=False,
        view_title="PHASE 1 MECHANICAL PLAN",
        expect={"reference": False, "review": ["GAS"], "not_review": ["CW", "SAN"]})),
]
#: name -> variant (plain and ``_outlined``), rendered in memory by the tests.
CROSSCHECK_CASES: dict[str, CrossCheckVariant] = {v.name: v for pair in _CASES for v in pair}

__all__ = ["CROSSCHECK_CASES", "CrossCheckVariant", "build_demolition", "build_existing"]
