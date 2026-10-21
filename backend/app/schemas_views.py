"""Reference-only drawing views (``ViewOut.reference``) and the takeoff rule for them.

A view is *reference-only* when its items are counted elsewhere:

* ``kind="enlarged"`` -- the area of a main plan inside an enlarged-plan callout
  ("SEE ENLARGED PLAN 1/P1.1", a boundary box tagged with ``1/P1.1`` bubbles). Its items
  are shown on the drawing but left out of the takeoff **while the enlarged plan's sheet**
  (``sheet``) **is included in the takeoff**; without that sheet they count normally, so
  nothing is lost when only the main plan is uploaded.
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

__all__ = ["ViewReference", "fixture_repeats", "normalize_sheet_number", "reference_view_ids"]


class ViewReference(BaseModel):
    kind: Literal["enlarged", "duplicate"] = "enlarged"
    sheet: Optional[str] = None  # enlarged plan's sheet number ("P1.1"); kind="enlarged"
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
        if kind == "enlarged":
            target = normalize_sheet_number(_get(ref, "sheet"))
            if not target or target == own or target not in numbers:
                continue  # the enlarged plan is not in the takeoff: these items count here
        elif kind != "duplicate":
            continue
        if items == "fixtures":
            tags = _get(ref, "tags")
            fixture_ids[vid] = None if tags is None else frozenset(str(t).upper() for t in tags)
        else:
            all_ids.add(vid)
    return frozenset(all_ids), fixture_ids


def fixture_repeats(tags: Optional[frozenset[str]], tag: Optional[str]) -> bool:
    """Does a fixture with ``tag`` repeat in a fixtures-only reference view? A numbered
    tag repeats when its letters do ('HU-1' drawn as 'HU' over '1' in a hexagon)."""
    if tags is None or not tag:
        return True
    t = tag.upper()
    return t in tags or re.split(r"[-\s.]", t, maxsplit=1)[0] in tags
