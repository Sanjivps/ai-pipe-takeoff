"""Reference-only drawing views (``ViewOut.reference``) and the takeoff rule for them.

A view is *reference-only* when its items are counted elsewhere:

* ``kind="enlarged"`` -- the area of a main plan inside an enlarged-plan callout
  ("SEE ENLARGED PLAN 1/P1.1", a boundary box tagged with ``1/P1.1`` bubbles). Its items
  are shown on the drawing but left out of the takeoff **while the enlarged plan's sheet**
  (``sheet``) **is included in the takeoff**; without that sheet they count normally, so
  nothing is lost when only the main plan is uploaded.
* ``kind="matchline"`` -- the strip of a plan beyond a matchline: the plan continues on
  another sheet, which draws (and counts) that strip again. Reference-only while the
  continuing sheet is in the takeoff: ``sheet`` when the matchline names it ("MATCHLINE -
  SEE P1.0B"), otherwise any other sheet of the same discipline designator ("P" of "P1.0A").
* ``kind="duplicate"`` -- a second plan of the same rooms on the same sheet (the
  "partial water" and "partial waste & vent" plans of one restroom). ``view`` is the view
  whose items count. ``items="fixtures"`` when the two plans show different piping
  systems (each plan's pipe counts, the fixtures repeat), ``"all"`` when they repeat
  everything.

Auto-detected items only: an item the estimator placed by hand always counts (same rule
as riser diagrams and details in :mod:`app.takeoff.compute`). Detection lives in
:mod:`app.pipeline.scale_views` (``View.reference`` dicts of the same shape).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Literal, Optional

from pydantic import BaseModel

__all__ = ["REPEAT_VIEW_KINDS", "ViewReference", "discipline_designator", "fixture_repeats", "normalize_sheet_number",
           "reference_view_ids", "uncounted_pipe_view_ids"]

#: Riser diagrams and details repeat the plans: their auto-detected items never count.
REPEAT_VIEW_KINDS = frozenset({"riser", "detail"})


class ViewReference(BaseModel):
    kind: Literal["enlarged", "duplicate", "matchline"] = "enlarged"
    sheet: Optional[str] = None  # enlarged plan's / continuing sheet's number ("P1.1"); enlarged, matchline
    view: Optional[int] = None  # the view whose items count (same sheet); kind="duplicate"
    items: Literal["all", "fixtures"] = "all"  # which items repeat
    #: items="fixtures": the fixture tags drawn on both plans (untagged symbol fixtures
    #: repeat too); a tag found only on this plan (cleanouts on the waste plan) counts here.
    #: None = every fixture repeats.
    tags: Optional[list[str]] = None
    note: str = ""  # plain-English explanation shown to the estimator


def normalize_sheet_number(number: Optional[str]) -> str:
    """'P-1.1', 'p1.1 ', 'P1.1' -> 'P1.1' (comparison key for sheet references)."""
    return re.sub(r"[\s\-_]+", "", (number or "").upper())


def discipline_designator(number: Optional[str]) -> str:
    """The letters a sheet number starts with ('P' of 'P1.0A', 'MP' of 'MP-1.0')."""
    m = re.match(r"[A-Z]+", normalize_sheet_number(number))
    return m.group(0) if m else ""


def _continued_in(own: str, numbers: set[str]) -> bool:
    """A matchline that names no sheet: is another sheet of the same discipline included?"""
    others = numbers - {own}
    d = discipline_designator(own)
    return any(discipline_designator(n) == d for n in others) if d else bool(others)


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def reference_view_ids(views: Iterable[Any], sheet_number: Optional[str], included_numbers: Iterable[str]
                       ) -> tuple[frozenset[int], dict[int, Optional[frozenset[str]]]]:
    """``(views whose auto items all repeat, {view: repeated fixture tags or None for all}
    for views whose auto fixtures repeat)`` for one included sheet. ``included_numbers``:
    the sheet numbers of every sheet in the takeoff.
    """
    numbers = {normalize_sheet_number(n) for n in included_numbers if n}
    own = normalize_sheet_number(sheet_number)
    all_ids: set[int] = set()
    fixture_ids: dict[int, Optional[frozenset[str]]] = {}
    for v in views or []:
        ref = _get(v, "reference")
        vid = _get(v, "id")
        if not ref or not isinstance(vid, int):
            continue
        kind, items = _get(ref, "kind"), _get(ref, "items") or "all"
        if kind == "enlarged" or (kind == "matchline" and _get(ref, "sheet")):
            target = normalize_sheet_number(_get(ref, "sheet"))
            if not target or target == own or target not in numbers:
                continue  # the enlarged / continuing plan is not in the takeoff: these items count here
        elif kind == "matchline":
            if not _continued_in(own, numbers):
                continue  # no sheet in the takeoff continues this plan
        elif kind != "duplicate":
            continue
        if items == "fixtures":
            tags = _get(ref, "tags")
            fixture_ids[vid] = None if tags is None else frozenset(str(t).upper() for t in tags)
        else:
            all_ids.add(vid)
    return frozenset(all_ids), fixture_ids


def uncounted_pipe_view_ids(views: Iterable[Any], sheet_number: Optional[str], included_numbers: Iterable[str]
                            ) -> frozenset[int]:
    """The views of one sheet whose *auto-detected* pipe the takeoff skips: reference-only
    views that repeat everything (:func:`reference_view_ids`) plus riser diagrams and details
    (:data:`REPEAT_VIEW_KINDS`). A duplicate view with ``items="fixtures"`` still counts its
    pipe. The one rule shared by the takeoff (:mod:`app.takeoff.compute`) and the sheet and
    project pipe footage (:mod:`app.services.stats`), so the numbers agree.
    """
    views = list(views or [])
    repeat = {vid for v in views if _get(v, "kind") in REPEAT_VIEW_KINDS and isinstance(vid := _get(v, "id"), int)}
    return frozenset(repeat) | reference_view_ids(views, sheet_number, included_numbers)[0]


def fixture_repeats(tags: Optional[frozenset[str]], tag: Optional[str]) -> bool:
    """Does a fixture with ``tag`` repeat in a fixtures-only reference view? A numbered
    tag repeats when its letters do ('HU-1' drawn as 'HU' over '1' in a hexagon)."""
    if tags is None or not tag:
        return True
    t = tag.upper()
    return t in tags or re.split(r"[-\s.]", t, maxsplit=1)[0] in tags
