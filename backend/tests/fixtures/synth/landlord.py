"""Sheet scope variants: a landlord coordination sheet (MEP1.0) that is not in the contract.

Tenant sets often include the landlord's shell sheet: the landlord's gas, condensate and
utility stubs drawn as NEW work, stamped FOR REFERENCE ONLY and noted "ALL M/E/P WORK SHOWN ON
THIS PLAN SHALL BE PROVIDED BY THE LANDLORD". An engine must leave such a sheet out of the
takeoff (by default, saying why) and keep every tenant sheet. See ``sheet_mep10`` for the
drawing and ``ScopeCues`` for the cues.

Committed variants (``VARIANTS``; their PDFs and truth are in tests/fixtures/generated):

=======================  ==================================================================
set_landlord             set_basic's 7 sheets + MEP1.0 (stamp and note) on ARCH D, vector.
                         Truth: MEP1.0's view is ``reference_only`` (nothing counted), the
                         tenant sheets are exactly set_basic's.
set_landlord_outlined    MEP1.0 + P1.0A printed half size on 11x17 with every glyph a filled
                         outline (read with OCR).
=======================  ==================================================================

Scope cases (``SCOPE_CASES``, rendered in memory by the tests; not committed). Each is drawn
as plain text and as outlines (``outlined=True``). ``extra.scope`` on each page states the
expected decision: ``reference`` (the sheet starts out of the takeoff) and, for the set-level
cases, ``guard`` (the trigger is the set's issue status, so every sheet stays in):

=======================  ==================================================================
stamp_only               MEP1.0 with the stamp and no scope note -> reference
stamp_horizontal         the stamp at 0 degrees -> reference
note_only                the scope note, no stamp -> reference
title_only               neither (title MEP LANDLORD COORDINATION) -> included
shell_title              title SHELL PLUMBING PLAN, no stamp or note -> included
all_reference            every sheet stamped FOR REFERENCE ONLY (no note) -> all included,
                         set guard
all_not_for_construction every sheet stamped NOT FOR CONSTRUCTION; MEP1.0 also has its stamp
                         and note -> MEP1.0 reference, the rest included, no guard
area_note                P1.0A carries "RESTROOM PIPING IS SHOWN FOR REFERENCE ONLY ON THIS
                         PLAN ..." (note size) -> included
=======================  ==================================================================
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from .build import ALL_SHEETS, SheetDef, Variant, _sheet_defs
from .sheet_mep10 import ScopeCues, area_note, stamp_sheet
from .sheet_mep10 import build as build_mep10
from .styles import RenderOptions

if TYPE_CHECKING:
    from .context import SheetContext

LANDLORD_TITLE = "MEP LANDLORD COORDINATION"
LANDLORD_SHEETS = ("G0.0", "MP1.0", "MEP1.0", "P1.0A", "P1.0B", "P1.1", "P2.0", "M1.0")


@dataclass(frozen=True)
class LandlordVariant(Variant):
    """A set with the landlord sheet MEP1.0; ``cues`` say how its scope is marked and
    ``reference`` whether it is expected to be read as not in the contract."""

    cues: ScopeCues = field(default_factory=ScopeCues)
    reference: bool = True
    guard: bool = False  # expected: the set-level guard keeps every stamped sheet

    def sheet_defs(self) -> dict[str, SheetDef]:
        defs = dict(_sheet_defs())
        title = self.cues.title_text
        discipline, sheet_type = ("mep", "other") if title == LANDLORD_TITLE else _classify(title)
        defs["MEP1.0"] = SheetDef("MEP1.0", title, discipline, sheet_type,
                                  partial(build_mep10, cues=self.cues, reference=self.reference))
        out: dict[str, SheetDef] = {}
        for number, sd in defs.items():
            builder = sd.builder
            if self.cues.stamp_all:
                builder = _with(builder, partial(stamp_sheet, text=self.cues.stamp_all))
            if self.cues.area_note and number == "P1.0A":
                builder = _with(builder, area_note)
            if self.guard or self.cues.stamp_all:
                builder = _with(builder, partial(_note_set_scope, guard=self.guard, stamp=self.cues.stamp_all))
            out[number] = replace(sd, builder=builder)
        return out

    def variant_info(self) -> dict[str, Any]:
        info = super().variant_info()
        info["scope_cues"] = {"stamp": self.cues.stamp, "stamp_angle": self.cues.stamp_angle, "note": self.cues.note,
                              "title": self.cues.title_text, "stamp_all": self.cues.stamp_all,
                              "area_note": self.cues.area_note}
        return info


def _classify(title: str) -> tuple[str, str]:
    from app.pipeline.sheet_meta import classify_title, discipline_from_title

    return discipline_from_title(title) or "mep", classify_title(title) or "other"


def _with(first: Callable[["SheetContext"], None], then: Callable[["SheetContext"], Any]) -> Callable[["SheetContext"], None]:
    def run(sc: "SheetContext") -> None:
        first(sc)
        then(sc)

    return run


def _note_set_scope(sc: "SheetContext", guard: bool, stamp: str | None) -> None:
    scope = sc.truth.extra.setdefault("scope", {"reference": False})
    scope["stamp_all"] = stamp
    scope["guard"] = guard
    if guard:
        scope["reference"] = False  # the guard keeps the sheet in (the stamp is the set's status)
        for v in sc.truth.views:
            v.reference_only = False


_OUTLINED = RenderOptions(scale=0.5, outlined=True)

LANDLORD_VARIANTS: dict[str, LandlordVariant] = {v.name: v for v in [
    LandlordVariant("set_landlord", "set_basic plus the landlord coordination sheet MEP1.0 (FOR REFERENCE ONLY "
                    "stamp, all M/E/P work by the landlord): MEP1.0 must stay out of the takeoff.", LANDLORD_SHEETS),
    LandlordVariant("set_landlord_outlined", "MEP1.0 and P1.0A printed half size on 11x17 with every glyph a filled "
                    "outline and no text layer (read with OCR).", ("MEP1.0", "P1.0A"), _OUTLINED,
                    sheet_size="ANSI_D"),
]}

_CASE_SHEETS = ("MEP1.0", "P1.0A", "M1.0")


def _case(name: str, description: str, cues: ScopeCues, *, reference: bool, guard: bool = False,
          sheets: tuple[str, ...] = _CASE_SHEETS) -> tuple[LandlordVariant, LandlordVariant]:
    plain = LandlordVariant(f"scope_{name}", description, sheets, cues=cues, reference=reference, guard=guard)
    outlined = replace(plain, name=f"scope_{name}_outlined", opts=_OUTLINED, sheet_size="ANSI_D")
    return plain, outlined


_CASES = [
    _case("stamp_only", "the stamp alone", ScopeCues(note=False), reference=True),
    _case("stamp_horizontal", "the stamp at 0 degrees, no note", ScopeCues(note=False, stamp_angle=0.0),
          reference=True),
    _case("note_only", "the scope note alone", ScopeCues(stamp=None), reference=True),
    _case("title_only", "only the landlord title", ScopeCues(stamp=None, note=False), reference=False),
    _case("shell_title", "SHELL PLUMBING PLAN title alone", ScopeCues(stamp=None, note=False,
                                                                       title=("SHELL PLUMBING PLAN",)),
          reference=False),
    _case("all_reference", "every sheet stamped FOR REFERENCE ONLY", ScopeCues(stamp=None, note=False,
                                                                                stamp_all="FOR REFERENCE ONLY"),
          reference=False, guard=True),
    _case("all_not_for_construction", "every sheet stamped NOT FOR CONSTRUCTION; MEP1.0 also stamped and noted",
          ScopeCues(stamp_all="NOT FOR CONSTRUCTION"), reference=True),
    _case("area_note", "a tenant plan noting one area shown for reference only",
          ScopeCues(stamp=None, note=False, area_note=True), reference=False, sheets=("P1.0A", "M1.0")),
]
#: name -> variant (plain and ``_outlined``), rendered in memory by the tests.
SCOPE_CASES: dict[str, LandlordVariant] = {v.name: v for pair in _CASES for v in pair}


def register(variants: dict[str, Variant]) -> None:
    """Add the committed landlord variants to the package's variant catalogue."""
    variants.update(LANDLORD_VARIANTS)


__all__ = ["LANDLORD_VARIANTS", "LandlordVariant", "SCOPE_CASES", "ScopeCues", "register"]
