"""Takeoff engine: turns reviewed drawing items into a priced bill of materials.

:func:`build_takeoff` is a pure function over the API schema objects (no database,
no I/O), so the service layer, exports and tests all share exactly one
implementation of the counting rules.

Counting rules
--------------
* Only sheets with ``included=True`` contribute. Items on other sheets (or on
  sheets not passed in at all) are ignored silently.
* **Pipe** is grouped by ``(system, size, material, existing)``. ``quantity`` is
  the measured length in LF; ``quantity_with_waste`` adds the project waste
  factor; ``sticks`` is ``ceil(LF with waste / stick length)``.

  - Existing ``(E)`` pipe is left out unless ``include_existing`` (default:
    ``settings.include_existing``). When included it is reported on separate
    lines flagged ``existing`` so it never blends into new-work quantities.
  - Pipe without a measured length (NTS riser/detail views, uncalibrated
    sheets) cannot be quantified; it is excluded with one warning per sheet.
  - Riser diagrams and details repeat the plans: *auto-detected* pipe inside
    ``riser``/``detail`` views is not counted even when the view has a scale
    (same rule as fittings and fixtures below); hand-drawn pipe there counts.
    Reference-only views (``ViewOut.reference``, see :mod:`app.schemas_views`)
    follow the same rule: a main-plan area shown enlarged on a sheet that is in
    the takeoff, and the second plan of the same rooms (fixtures only when the
    two plans show different systems).
  - The material comes from the pipe's own ``material`` override when set,
    otherwise from the first matching project material rule (see
    :mod:`app.takeoff.catalog`).

* **Hangers** (when ``hanger_spacing_ft > 0``): ``ceil(LF / spacing)`` per
  ``(system, size, existing, spacing rule)``, on LF *without* waste. The spacing is the first
  hanger rule's for the pipe's material and size (``ProjectSettings.hanger_rules``, defaults
  in :func:`app.takeoff.catalog.default_hanger_rules`), else ``hanger_spacing_ft``; pipe below
  the slab is not hung unless ``hangers_below_slab``. The line's ``basis`` says how.
* **Fittings** are counted per ``(type, system, size, size2, existing, material, name)``: they
  carry the material of the pipe they join, and drainage fittings are named by flow (1/4 bend,
  combination wye & 1/8 bend, sanitary tee; see :func:`_fitting_facts`). Existing fittings
  follow the same ``include_existing`` rule as pipe (separate ``(E)`` lines when included).
  **Fixtures** are counted per ``(type, tag)``. Riser diagrams and details repeat what the plans already
  show, so *auto-detected* fittings and fixtures inside ``riser``/``detail``
  views are not counted. Items an estimator placed by hand (``source="manual"``)
  always count — that is how vertical fittings seen only on a riser get in.
* **Valves and in-line components** (fittings of ``app.systems.COMPONENT_TYPES``) are
  fitting lines of their own type, system and size. **Riser marks** (type ``riser``) are
  not fittings: their **vertical pipe** is measured floor to floor and added as pipe lines
  with ``item_type="riser"``, and **couplings** are computed per material rule
  (``item_type="coupling"``); both carry their derivation in ``basis``. Couplings are not
  counted in ``summary.fittings`` but in ``summary.couplings``, so the fitting lines add up
  to ``fittings + couplings`` (see :mod:`app.takeoff.vertical`).
* **Costs** are applied only where a price exists (> 0): pipe per LF *with*
  waste, fittings/fixtures per each. ``summary.total_cost`` is ``None`` when
  nothing is priced, so "not priced" is never confused with "$0".

Every line carries ``by_sheet`` (sheet label -> quantity before waste; hangers are
apportioned to sheets by pipe length so they add up exactly) and ``item_refs`` (the
drawing items counted in it, for "show on drawing"; hanger lines list the pipes they
were counted from), and fixture lines carry their plan ``tag``. Sheet labels are unique per takeoff: when two included
sheets share a number (the same set uploaded twice, a revision next to the
original) each gets its file name (see :func:`sheet_labels`) and a warning says
the sheet is counted more than once.

Warnings also list what still needs the estimator before export: items still
flagged for review (same rule as the viewer's review queue), sheets with takeoff
items not marked reviewed, and detected fittings that no longer match the pipe
they sit on.

Lines are sorted by category (pipe, fitting, fixture, hanger), then by system in
:data:`app.systems.SYSTEMS` order, then by size.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Mapping, Optional

import numpy as np
from shapely import STRtree
from shapely import points as shapely_points
from shapely.geometry import LineString

from app.schemas import (
    FittingOut,
    HangerRule,
    ItemRef,
    FixtureOut,
    MaterialRule,
    PipeOut,
    ProjectSettings,
    SheetOut,
    Takeoff,
    TakeoffLine,
    TakeoffSummary,
)
from app.sheet_labels import unnumbered_sheet_label
from app.schemas_views import fixture_repeats, reference_view_ids, uncounted_pipe_view_ids
from app.systems import COMPONENT_TYPES, FITTING_TYPES, FIXTURE_TYPES, RISER_TYPE, SYSTEMS, size_label
from app.takeoff import vertical, vertical_drops
from app.takeoff.catalog import (
    DEFAULT_STICK_LENGTH_FT,
    default_hanger_rules,
    default_materials,
    find_rule_by_material,
    hanger_rule_for,
    material_for,
)

__all__ = [
    "CATEGORY_ORDER",
    "HANGER_DESCRIPTION",
    "REVIEW_REASONS",
    "ReviewScope",
    "build_takeoff",
    "compute_takeoff",
    "counts_for_review",
    "flagged_in_takeoff",
    "fitting_name",
    "fixture_name",
    "natural_sort_key",
    "report_note",
    "review_reasons",
    "review_scope",
    "sheet_label",
    "sheet_labels",
    "sorted_sheet_labels",
    "system_name",
]

log = logging.getLogger(__name__)

CATEGORY_ORDER: dict[str, int] = {"pipe": 0, "fitting": 1, "fixture": 2, "hanger": 3}
HANGER_DESCRIPTION = "Pipe hanger / support"

#: Sheet types on which a missing scale is worth a warning even with no pipe on it.
_MEASURED_SHEET_TYPES = frozenset({"plan", "enlarged_plan"})
#: Scanned sheets of these types are expected to carry takeoff items (not covers, specs, schedules...).
_RASTER_TAKEOFF_SHEET_TYPES = frozenset({"plan", "enlarged_plan", "riser", "other"})
#: More untouched scans than this are reported as one summary warning.
_RASTER_LIST_MAX = 3
_RASTER_LIST_SHOWN = 6

_SYSTEM_RANK: dict[str, int] = {code: i for i, code in enumerate(SYSTEMS)}
_FITTING_RANK: dict[str, int] = {code: i for i, code in enumerate(FITTING_TYPES)}
_FIXTURE_RANK: dict[str, int] = {code: i for i, code in enumerate(FIXTURE_TYPES)}
_EPS = 1e-6
#: A single run longer than this (ft) is corrupt data, not a pipe.
_MAX_RUN_FT = 100_000.0


# ----------------------------------------------------------------- small helpers

def natural_sort_key(text: str) -> tuple[tuple[int, int, str], ...]:
    """Sort key that orders embedded numbers numerically: P1.2 < P1.10, P-9 < P-101."""
    parts = re.split(r"(\d+)", text.strip().upper())
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p)


def sorted_sheet_labels(labels: Iterable[str]) -> list[str]:
    """Unique sheet labels in natural order."""
    return sorted(set(labels), key=natural_sort_key)


def sheet_label(sheet: SheetOut) -> str:
    """Human label of a sheet: its sheet number, else "Sheet 3 (unnumbered)" (app.sheet_labels)."""
    number = (sheet.sheet_number or "").strip()
    return number if number else unnumbered_sheet_label(sheet.page_index)


def sheet_labels(sheets: Sequence[SheetOut], filenames: Mapping[str, str] | None = None) -> dict[str, str]:
    """Unique label per sheet id: its :func:`sheet_label`, plus the file name (or a copy
    number) when several of ``sheets`` share that label."""
    base = {s.id: sheet_label(s) for s in sheets}
    groups: dict[str, list[SheetOut]] = defaultdict(list)
    for s in sheets:
        groups[base[s.id]].append(s)
    out = dict(base)
    for label, group in groups.items():
        if len(group) < 2:
            continue
        names = [(filenames or {}).get(s.document_id) for s in group]
        if all(names) and len(set(names)) == len(group):
            suffixes = [f" ({n})" for n in names]
        elif len({s.document_id for s in group}) == len(group):
            suffixes = [f" (file {k})" for k in range(1, len(group) + 1)]  # sheets come in document order
        else:
            suffixes = [f" #{k}" for k in range(1, len(group) + 1)]
        for s, suffix in zip(group, suffixes):
            out[s.id] = label + suffix
    return out


def system_name(code: str | None) -> str | None:
    """Display name of a system code; unknown codes are shown as-is."""
    if code is None:
        return None
    system = SYSTEMS.get(code)
    return system.name if system else code


def fitting_name(type_code: str) -> str:
    return FITTING_TYPES.get(type_code) or _humanize(type_code) or "Fitting"


def fixture_name(type_code: str) -> str:
    fixture = FIXTURE_TYPES.get(type_code)
    return fixture.name if fixture else (_humanize(type_code) or "Fixture")


def _humanize(code: str) -> str:
    return code.replace("_", " ").strip().title()


def _system_code(raw: str | None) -> str:
    code = (raw or "").strip().upper()
    return code or "UNKNOWN"


def _clean_size(size_in: float | None) -> float | None:
    """Positive finite nominal size rounded to kill float noise, else ``None``."""
    if size_in is None:
        return None
    try:
        value = float(size_in)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return round(value, 3)


def _clean_length(length_ft: float | None) -> float | None:
    """Measured length in feet, or ``None`` when it is missing or invalid."""
    if length_ft is None:
        return None
    try:
        value = float(length_ft)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _clean_amount(value: float | None, *, upper: float = math.inf) -> float:
    """Non-negative finite number (prices, percentages, spacings); 0 otherwise."""
    try:
        v = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v) or v <= 0:
        return 0.0
    return min(v, upper)


def _ceil(value: float) -> int:
    """Ceiling that ignores float noise (40.0000000001 sticks is 40, not 41)."""
    return max(0, math.ceil(value - _EPS))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _verb(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _listed(labels: Sequence[str], shown: int = _RASTER_LIST_SHOWN, more: str = "more") -> str:
    """'A, B, C' or 'A, B, ... and 3 more'."""
    head = ", ".join(labels[:shown])
    return head + (f" and {len(labels) - shown} {more}" if len(labels) > shown else "")


def _sheet_list(labels: dict[str, None]) -> str:
    """The sheets a warning is about, in order: 'P1.1' or 'P1.0, P1.1 and 2 more sheets'."""
    return _listed(list(labels), more="more sheets" if len(labels) > _RASTER_LIST_SHOWN + 1 else "more sheet")


# ------------------------------------------------------------ review rule

#: Keep in sync with frontend/src/features/viewer/lib/review.ts (the viewer's review queue).
_LOW_CONFIDENCE = 0.6
#: A pipe size the pipe network inferred instead of reading it from a label
#: (``app.pipeline.pipe_network``): from an identical labelled branch or the fixture schedule
#: ("size from ..."), from the matching hot / cold connection ("size of the matching ..."), the
#: fixture's typical connection ("typical WC connection size (not labeled)") or the main it
#: branches from ("size assumed (not labeled) ...").
_INFERRED_SIZE = re.compile(r"\bsize (?:from|of the matching|assumed)\b|\bconnection size \(not labeled\)", re.I)
# The fixture-schedule check's note on a pipe (``schedule_check.py``), as the viewer reads it
# (``frontend/src/features/viewer/lib/review.ts`` SCHEDULE_NOTE): group 1 is the drawn size.
_SCHEDULE_NOTE = re.compile(
    r"(?:Fixture schedule(?: \([^)]*\))?|Schedule [^:;]+): \S+ .+? \S+; drawn (.+?)\. Check the branch size")


def is_suggestion(item: object) -> bool:
    """A symbol-detector suggestion the estimator has not accepted yet (source ``"detector"``,
    status ``"auto"``): flagged for review and left out of the takeoff. Accepting it (verify
    or edit) counts it; dismissing it deletes it."""
    return getattr(item, "source", "auto") == "detector" and getattr(item, "status", "auto") == "auto"


def _suggestion_warning(n: int, kind: str) -> str:
    return (f"{_plural(n, f'{kind} suggestion')} from the symbol detector {_verb(n, 'is', 'are')} not counted "
            f"until accepted. Review {_verb(n, 'it on its sheet', 'them on their sheets')}: accept (mark verified) or "
            f"delete {_verb(n, 'it', 'each one')}.")


# A takeoff note says what to do in the app ("Set the size before you export."); an exported
# file (the workbook's Review notes, the PDF, the comparison report) states the fact only, since
# it may go to a GC. The second and later sentences that start with one of these verbs are the
# app's instructions.
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_INSTRUCTION = re.compile(
    r"^(?:Set|Open|Check|Turn off|Review|Delete|Calibrate|Draw|Redraw|Take|Re-analyze|Pick|Mark|List|Exclude|"
    r"Accept|Upload|Choose)\b")
_STILL_TO_REVIEW = re.compile(r"^([\d,]+) items? still needs? review \((.+)\)\.$")
_SHEETS_NOT_REVIEWED = re.compile(r"^([\d,]+) sheets? in the takeoff (?:is|are) not marked reviewed yet \((.+)\)\.$")


def report_note(note: str, *, review_at: Optional[str] = "at export") -> str:
    """A takeoff note as an exported file states it: the fact, without the app's next step.

    '38 items still need review (P1.0A: 23, P1.1: 15). Open the sheet and check them before you
    export.' -> '38 items were not reviewed at export (P1.0A: 23, P1.1: 15).';
    '1 pipe (7.5 LF) on P1.1 has no size. Set the size before you export.' -> '1 pipe (7.5 LF)
    on P1.1 has no size.'. ``review_at=None`` keeps "still need review" (a report of the takeoff
    as it is now, not as exported)."""
    sentences = _SENTENCE.split(" ".join(str(note).split()))
    kept = sentences[:1] + [x for x in sentences[1:] if not _INSTRUCTION.match(x)]
    text = " ".join(kept)
    if not review_at:
        return text
    review = _STILL_TO_REVIEW.match(text)
    if review:
        n = int(review.group(1).replace(",", ""))
        return f"{_plural(n, 'item')} {_verb(n, 'was', 'were')} not reviewed {review_at} ({review.group(2)})."
    sheets = _SHEETS_NOT_REVIEWED.match(text)
    if sheets:
        n = int(sheets.group(1).replace(",", ""))
        return (f"{_plural(n, 'sheet')} in the takeoff {_verb(n, 'was', 'were')} not marked reviewed {review_at} "
                f"({sheets.group(2)}).")
    return text


def blocking_review(kind: str, item: object) -> bool:
    """The item is incomplete whatever its status: a pipe with no size, a pipe or fitting with
    no system. "Verified" never covers these (the export still flags them), so they stay up
    for review. Keep in sync with ``blockingReasons`` in the viewer's ``review.ts``."""
    if kind in ("pipe", "fitting"):
        system = getattr(item, "system", None)
        if not system or str(system).upper() == "UNKNOWN":
            return True
    return kind == "pipe" and getattr(item, "size_in", None) is None


#: Why an item is up for review, as the viewer names the reasons (``ReviewReason`` in
#: ``frontend/src/features/viewer/lib/review.ts``).
REVIEW_REASONS = ("suggestion", "unknown-system", "no-size", "inferred-size", "schedule-mismatch", "unknown-type",
                  "low-confidence")


def review_reasons(kind: str, item: object) -> list[str]:
    """Why the viewer flags ``item`` (a pipe, fitting or fixture) for review, as
    :data:`REVIEW_REASONS` codes; empty when it is not flagged. A verified item keeps only the
    reasons that make it incomplete (:func:`blocking_review`). Same rule as ``reviewReasons``
    in the viewer's ``review.ts``:

    - a pipe or fitting with no system, a pipe with no size (blocking);
    - a fitting with no size: its takeoff line cannot be bought, and a riser mark with no size
      gives vertical pipe with no size (not blocking: verifying accepts it as drawn);
    - a detected pipe whose size the pipe network inferred (:data:`_INFERRED_SIZE`), while unedited;
    - a pipe the fixture-schedule check disputed, while unedited or still at the drawn size;
    - a fixture of type "other";
    - a symbol-detector suggestion not accepted yet;
    - a detected item below :data:`_LOW_CONFIDENCE` (scanned sheets, runs the cross-sheet check
      found drawn as existing elsewhere, doubtful symbols), except a pipe the schedule check
      flagged (that reason says why).
    """
    status = getattr(item, "status", "auto") or "auto"
    source = getattr(item, "source", "auto") or "auto"
    reasons: list[str] = []
    if kind in ("pipe", "fitting"):
        system = getattr(item, "system", None)
        if not system or str(system).upper() == "UNKNOWN":
            reasons.append("unknown-system")
    if kind == "pipe" and getattr(item, "size_in", None) is None:
        reasons.append("no-size")
    if status == "verified":
        return reasons
    if is_suggestion(item):
        reasons.insert(0, "suggestion")
    if kind == "fitting" and getattr(item, "size_in", None) is None and getattr(item, "size2_in", None) is None:
        reasons.append("no-size")
    schedule = None
    if kind == "pipe":
        notes = getattr(item, "notes", None) or ""
        if (getattr(item, "size_in", None) is not None and status == "auto" and source == "auto"
                and _INFERRED_SIZE.search(notes)):
            reasons.append("inferred-size")
        if source != "manual":
            schedule = _SCHEDULE_NOTE.search(notes)
        # The schedule check lowered the confidence to flag this pipe: it stays flagged while
        # unedited or still at the drawn size; changing the size resolves it (as in the viewer).
        if schedule is not None and (status == "auto"
                                     or size_label(getattr(item, "size_in", None)) == schedule.group(1).strip()):
            reasons.append("schedule-mismatch")
    if kind == "fixture" and (getattr(item, "type", None) or "other") == "other":
        reasons.append("unknown-type")
    if schedule is None and source != "manual" and (getattr(item, "confidence", 1.0) or 0.0) < _LOW_CONFIDENCE:
        reasons.append("low-confidence")
    return reasons


def needs_review(kind: str, item: object) -> bool:
    """True when the viewer still flags ``item`` (a pipe, fitting or fixture) for review
    (:func:`review_reasons`). A verified item is flagged only while incomplete
    (:func:`blocking_review`)."""
    return bool(review_reasons(kind, item))


@dataclass(frozen=True)
class ReviewScope:
    """One sheet's counting rule, as far as the review tally needs it: the views whose
    auto-detected items repeat what is counted elsewhere, and whether existing work counts."""

    repeat_views: frozenset[int] = frozenset()  # riser / detail and reference-only views
    fixture_repeat_views: Mapping[int, Optional[frozenset[str]]] = field(default_factory=dict)
    include_existing: bool = False
    #: Items of the sheet's riser diagrams the takeoff counts although those views repeat the
    #: plans: on a single-storey job the drop marks (their vertical pipe) and the riser-only
    #: fittings (:func:`app.takeoff.vertical_drops.review_items`).
    diagram_items: frozenset[str] = frozenset()

    def in_repeat_view(self, view_id: Optional[int], source: str, fixture: bool = False,
                       tag: Optional[str] = None) -> bool:
        if source == "manual" or view_id is None:
            return False
        if view_id in self.repeat_views:
            return True
        return fixture and view_id in self.fixture_repeat_views and fixture_repeats(
            self.fixture_repeat_views[view_id], tag)


def review_scope(views: Iterable[object], sheet_number: Optional[str], included_numbers: Iterable[str],
                 include_existing: bool, diagram_items: Iterable[str] = ()) -> ReviewScope:
    """The :class:`ReviewScope` of one sheet (``included_numbers``: the sheet numbers in the
    takeoff; ``diagram_items``: :func:`app.takeoff.vertical_drops.review_items` of the sheet on a
    single-storey job), by the rule :func:`build_takeoff` uses."""
    views = list(views or [])
    numbers = list(included_numbers)
    return ReviewScope(
        repeat_views=uncounted_pipe_view_ids(views, sheet_number, numbers),
        fixture_repeat_views=reference_view_ids(views, sheet_number, numbers)[1],
        include_existing=bool(include_existing),
        diagram_items=frozenset(diagram_items),
    )


def counts_for_review(kind: str, item: object, scope: ReviewScope) -> bool:
    """Does the takeoff count ``item`` (on an included sheet), or would it once accepted (a
    symbol-detector suggestion waits for that decision)? Only then is its review flag one of
    the items to review: the one rule behind the takeoff and approval count, the Excel
    review notes, the sheet cards and the viewer's review queue. Left out: auto items in
    riser, detail and reference-only views, existing work while it is excluded, riser marks
    (their vertical pipe is derived) and pipe with no valid measured length. Kept: the riser
    diagram items a single-storey takeoff counts (``scope.diagram_items``: the drop marks behind
    its vertical pipe and the riser-only fittings)."""
    source = getattr(item, "source", "auto")
    view_id = getattr(item, "view_id", None)
    if kind == "fitting" and scope.diagram_items and getattr(item, "id", None) in scope.diagram_items:
        return True
    if kind == "fixture":
        return not scope.in_repeat_view(view_id, source, fixture=True, tag=getattr(item, "tag", None))
    if scope.in_repeat_view(view_id, source):
        return False
    if getattr(item, "existing", False) and not scope.include_existing:
        return False
    if kind == "fitting":
        return (getattr(item, "type", None) or "") != RISER_TYPE
    length = _clean_length(getattr(item, "length_ft", None))
    return length is not None and 0 < length <= _MAX_RUN_FT


def flagged_in_takeoff(kind: str, item: object, scope: ReviewScope) -> bool:
    """A counted item the viewer still flags: one of the items to review."""
    return counts_for_review(kind, item, scope) and needs_review(kind, item)


def _names_tag(name: str, tag: str) -> bool:
    """Does the fixture name already say its tag ('Sink' / SINK, 'Drinking fountain / EWC' /
    EWC)? Then the description does not repeat it in brackets."""
    return re.search(rf"(?<![A-Z0-9]){re.escape(tag.upper())}(?![A-Z0-9])", name.upper()) is not None


def _size_text(size: float | None) -> str:
    return size_label(size) or ""


def _has_scale(sheet: SheetOut) -> bool:
    def ok(ppf: float | None) -> bool:
        return ppf is not None and math.isfinite(ppf) and ppf > 0

    return ok(sheet.scale.pts_per_ft) or any(ok(v.scale.pts_per_ft) for v in sheet.views)


def _is_nts(sheet: SheetOut) -> bool:
    return sheet.scale.nts or (bool(sheet.views) and all(v.scale.nts for v in sheet.views))


def _reference_where(sheet: SheetOut, view_ids: Iterable[int]) -> dict[int, str]:
    """Where the items of each reference-only view are counted, in words."""
    out: dict[int, str] = {}
    by_id = {v.id: v for v in sheet.views}
    for vid in view_ids:
        ref = getattr(by_id.get(vid), "reference", None)
        if ref is not None and ref.kind == "enlarged" and ref.sheet:
            out[vid] = f"drawn enlarged on {ref.sheet.strip()}"
        elif ref is not None and ref.kind == "matchline":
            out[vid] = (f"beyond the matchline, drawn again on {ref.sheet.strip()}" if ref.sheet
                        else "beyond the matchline, drawn again on the sheet that continues the plan")
        elif ref is not None and ref.kind == "duplicate":
            title = next(((v.title or "").strip() for v in sheet.views if v.id == ref.view), "")
            out[vid] = f"the same rooms as {title}" if title else "a second plan of the same rooms"
        else:
            out[vid] = "shown on another plan"
    return out


# -------------------------------------------------------------- accumulators

@dataclass
class _PipeAcc:
    material: Optional[str]
    stick_length_ft: float
    unit_cost: Optional[float]
    length_ft: float = 0.0
    sheets: set[str] = field(default_factory=set)
    by_sheet: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    refs: list[ItemRef] = field(default_factory=list)
    #: The part below the slab (``PipeOut.location == "below_grade"``), per sheet: not hung.
    below_by_sheet: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, label: str, length: float, ref: Optional[ItemRef] = None, below: bool = False) -> None:
        self.length_ft += length
        self.sheets.add(label)
        self.by_sheet[label] += length
        if below:
            self.below_by_sheet[label] += length
        if ref is not None:
            self.refs.append(ref)


@dataclass
class _CountAcc:
    count: int = 0
    sheets: set[str] = field(default_factory=set)
    by_sheet: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    refs: list[ItemRef] = field(default_factory=list)

    def add(self, label: str, ref: Optional[ItemRef] = None) -> None:
        self.count += 1
        self.sheets.add(label)
        self.by_sheet[label] += 1
        if ref is not None:
            self.refs.append(ref)


def _by_sheet(values: dict[str, float], digits: int) -> dict[str, float]:
    """Per-sheet quantities in natural sheet order, rounded."""
    return {k: round(values[k], digits) for k in sorted_sheet_labels(values)}


def _apportion(total: int, weights: dict[str, float]) -> dict[str, float]:
    """Split an integer ``total`` across sheets by weight (largest remainder; sums exactly)."""
    wsum = sum(weights.values())
    if total <= 0 or wsum <= 0:
        return {}
    raw = {k: total * w / wsum for k, w in weights.items()}
    out = {k: math.floor(v) for k, v in raw.items()}
    rest = total - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), natural_sort_key(k)))[:rest]:
        out[k] += 1
    return {k: float(v) for k, v in out.items() if v > 0}


@dataclass
class _SheetTally:
    items: int = 0  # every item on the sheet, counted or not
    unmeasured_pipes: int = 0
    unmeasured_riser_pipes: int = 0  # of which in riser views (single-storey: their vertical pipe is counted)
    repeat_pipes: int = 0  # measured auto pipe in riser/detail views (not counted)
    repeat_ft: float = 0.0
    ref_pipes: int = 0  # measured auto pipe in reference-only views (counted on another sheet / plan)
    ref_ft: float = 0.0
    ref_where: dict[str, None] = field(default_factory=dict)  # "drawn enlarged on P1.1", ...
    flagged: int = 0  # counted items the viewer still flags for review
    off_pipe_fittings: int = 0  # counted auto fittings that no longer match a pipe
    orphan_fittings: int = 0  # counted auto fittings with no pipe left under them


class _Warnings:
    """Ordered, de-duplicated warning list."""

    def __init__(self) -> None:
        self._items: dict[str, None] = {}

    def add(self, message: str) -> None:
        self._items.setdefault(message, None)

    def as_list(self) -> list[str]:
        return list(self._items)


@dataclass
class _Context:
    sheets: dict[str, SheetOut]  # included sheets by id
    labels: dict[str, str]  # sheet id -> label (unique among included sheets)
    filenames: Mapping[str, str]  # document id -> file name
    repeat_views: dict[str, frozenset[int]]  # sheet id -> riser/detail (+ reference-only) view ids
    rules: Sequence[MaterialRule]
    include_existing: bool
    tallies: dict[str, _SheetTally]
    fixture_repeat_views: dict[str, dict[int, Optional[frozenset[str]]]] = field(default_factory=dict)
    counted_fittings: list[FittingOut] = field(default_factory=list)  # set by _fitting_lines (couplings)
    #: sheet id -> {reference-only view id (all items repeat): where its items are counted}
    reference_views: dict[str, dict[int, str]] = field(default_factory=dict)
    review_scopes: dict[str, ReviewScope] = field(default_factory=dict)  # sheet id -> scope (cache)
    #: sheet id -> riser-diagram items the takeoff counts (``ReviewScope.diagram_items``)
    diagram_items: dict[str, frozenset[str]] = field(default_factory=dict)

    def in_repeat_view(self, sheet_id: str, view_id: Optional[int], source: str, fixture: bool = False,
                       tag: Optional[str] = None) -> bool:
        if source == "manual" or view_id is None:
            return False
        if view_id in self.repeat_views.get(sheet_id, ()):
            return True
        dup = self.fixture_repeat_views.get(sheet_id, {})
        return fixture and view_id in dup and fixture_repeats(dup[view_id], tag)

    def review_flagged(self, kind: str, item: PipeOut | FittingOut | FixtureOut) -> bool:
        """:func:`flagged_in_takeoff` with this takeoff's scope for the item's sheet."""
        scope = self.review_scopes.get(item.sheet_id)
        if scope is None:
            scope = self.review_scopes[item.sheet_id] = ReviewScope(
                repeat_views=self.repeat_views.get(item.sheet_id, frozenset()),
                fixture_repeat_views=self.fixture_repeat_views.get(item.sheet_id, {}),
                include_existing=self.include_existing,
                diagram_items=self.diagram_items.get(item.sheet_id, frozenset()),
            )
        return flagged_in_takeoff(kind, item, scope)

    def ref(self, kind: str, item: PipeOut | FittingOut | FixtureOut) -> ItemRef:
        """Traceability: the drawing item behind a quantity (``TakeoffLine.item_refs``)."""
        return ItemRef(sheet_id=item.sheet_id, sheet_label=self.labels[item.sheet_id], kind=kind, id=item.id)


# ------------------------------------------------------------------ main entry

def build_takeoff(
    project_id: str,
    sheets: list[SheetOut],
    pipes: list[PipeOut],
    fittings: list[FittingOut],
    fixtures: list[FixtureOut],
    settings: ProjectSettings,
    include_existing: bool | None = None,
    *,
    filenames: Mapping[str, str] | None = None,
    context_sheets: Sequence[SheetOut] | None = None,
    fixture_descriptions: Mapping[str, str] | None = None,
) -> Takeoff:
    """Compute the project takeoff (see module docstring for the rules).

    ``filenames`` (document id -> file name) tells apart sheets that share a number.
    ``context_sheets``: every sheet of the project when ``sheets`` is a selection (a
    sheet-filtered takeoff): the floor elevations and riser-diagram labels of the vertical
    pipe come from the whole set, the riser marks from the selected sheets only.
    ``fixture_descriptions``: fixture tag -> its schedule description ('WATER HAMMER
    ARRESTER'), which names the fixture lines (:func:`_present_fixture_lines`).
    Never raises on bad item data: an item that cannot be interpreted is skipped
    and reported in ``Takeoff.warnings``.
    """
    included = {s.id: s for s in sheets if s.included}
    numbers = [s.sheet_number for s in included.values() if s.sheet_number]
    ref = {sid: reference_view_ids(s.views, s.sheet_number, numbers) for sid, s in included.items()}
    ctx = _Context(
        sheets=included,
        labels=sheet_labels(list(included.values()), filenames),
        filenames=dict(filenames or {}),
        repeat_views={
            # one rule with the sheet / project pipe footage (app.services.stats)
            sid: uncounted_pipe_view_ids(s.views, s.sheet_number, numbers) for sid, s in included.items()
        },
        fixture_repeat_views={sid: ref[sid][1] for sid in included},
        reference_views={sid: _reference_where(included[sid], ref[sid][0]) for sid in included},
        rules=list(settings.materials) or default_materials(),
        include_existing=settings.include_existing if include_existing is None else bool(include_existing),
        tallies=defaultdict(_SheetTally),
    )
    try:
        ctx.diagram_items = vertical_drops.review_items_by_sheet(context_sheets or sheets, fittings, settings,
                                                                 included, ctx.include_existing)
    except Exception:  # the review tally must never sink the takeoff
        log.exception("takeoff: riser-diagram review items failed")
    waste_pct = _clean_amount(settings.waste_factor_pct, upper=1000.0)
    hangers = _HangerPolicy.of(settings)
    warnings = _Warnings()

    pipe_lines, hanger_lines = _pipe_lines(ctx, pipes, waste_pct, hangers, warnings)
    pipes = list(pipes)
    fitting_lines = _fitting_lines(ctx, fittings, pipes, settings, warnings)
    fixture_lines = _fixture_lines(ctx, fixtures, settings, warnings)
    try:
        fixture_lines = _present_fixture_lines(fixture_lines, fixtures, fixture_descriptions or {})
    except Exception:  # names and sub-categories are presentation: never sink the takeoff
        log.exception("takeoff: fixture names failed")
    # vertical riser pipe and couplings (app.takeoff.vertical): derived lines with their basis
    derived: list[TakeoffLine] = []
    try:
        resolve = lambda system, size, material: _resolve_material(ctx.rules, system, size, material)  # noqa: E731
        derived, notes = vertical.riser_lines(ctx, context_sheets or sheets, fittings, pipes, settings, waste_pct,
                                              resolve)
        couplings, more = vertical.coupling_lines(ctx, pipe_lines + derived, ctx.counted_fittings, pipes, settings,
                                                  resolve)
        derived += couplings
        for note in notes + more:
            warnings.add(note)
    except Exception:  # a derived quantity must never sink the takeoff
        log.exception("takeoff: vertical pipe / couplings failed")
        warnings.add("Vertical riser pipe and couplings could not be worked out. Check the riser marks and the "
                     "floor elevations.")
    lines = _unique_descriptions(sorted(pipe_lines + fitting_lines + fixture_lines + hanger_lines + derived,
                                        key=_line_sort_key))
    lines = [_with_group_and_data(line) for line in lines]

    sheet_warnings = _Warnings()
    # sheets whose riser diagrams give the vertical pipe of a single-storey job (app.takeoff.vertical_drops)
    diagram_sheets = {label for line in derived if line.category == "pipe" and vertical_drops.is_drop_line(line)
                      for label in line.by_sheet}
    _sheet_warnings(ctx, sheets, sheet_warnings, diagram_sheets)
    all_warnings = sheet_warnings.as_list() + warnings.as_list()

    sheets_included = [ctx.labels[s.id] for s in sheets if s.id in included]
    summary = _summary(lines)
    summary.items_to_review = items_to_review(ctx)
    return Takeoff(
        project_id=project_id,
        generated_at=datetime.now(timezone.utc),
        lines=lines,
        summary=summary,
        warnings=all_warnings,
        sheets_included=sheets_included,
    )


#: Name used in the architecture data-flow diagram; same function.
compute_takeoff = build_takeoff


# ----------------------------------------------------------------------- pipe

@dataclass(frozen=True)
class _HangerPolicy:
    """How many hangers a pipe line gets: the spacing of the first hanger rule for its material
    and size (``app.takeoff.catalog.hanger_rule_for``), else the project's single spacing; pipe
    below the slab is not hung unless the project says so. ``spacing <= 0``: no hangers."""

    spacing: float
    rules: tuple[HangerRule, ...] = ()
    below_slab: bool = False

    @classmethod
    def of(cls, settings: ProjectSettings) -> "_HangerPolicy":
        rules = default_hanger_rules() if settings.hanger_rules is None else list(settings.hanger_rules)
        return cls(_clean_amount(settings.hanger_spacing_ft), tuple(r for r in rules if r.enabled),
                   bool(settings.hangers_below_slab))

    def rule(self, material: Optional[str], size: Optional[float]) -> tuple[float, str]:
        """(spacing ft, the rule's name for the basis)."""
        rule = hanger_rule_for(material, size, self.rules)
        if rule is not None and _clean_amount(rule.spacing_ft) > 0:
            return float(rule.spacing_ft), rule.name
        return self.spacing, "project spacing"


def _pipe_lines(
    ctx: _Context,
    pipes: Iterable[PipeOut],
    waste_pct: float,
    hangers: _HangerPolicy,
    warnings: _Warnings,
) -> tuple[list[TakeoffLine], list[TakeoffLine]]:
    groups: dict[tuple[str, Optional[float], Optional[str], bool], _PipeAcc] = {}
    existing_runs, existing_ft = 0, 0.0
    unknown_runs, unknown_ft = 0, 0.0
    unsized_runs, unsized_ft = 0, 0.0
    unknown_sheets: dict[str, None] = {}  # sheet labels, in order, so the warning can link them
    unsized_sheets: dict[str, None] = {}
    bad = 0
    resolved: dict[tuple[str, Optional[float], Optional[str]], tuple[Optional[str], float, Optional[float]]] = {}

    for pipe in pipes:
        sheet = ctx.sheets.get(pipe.sheet_id)
        if sheet is None:
            continue
        try:
            tally = ctx.tallies[pipe.sheet_id]
            tally.items += 1
            length = _clean_length(pipe.length_ft)
            if length is not None and length > 0 and ctx.in_repeat_view(pipe.sheet_id, pipe.view_id, pipe.source):
                # Same rule as fittings and fixtures: risers, details and reference-only views
                # repeat what is counted elsewhere.
                where = ctx.reference_views.get(pipe.sheet_id, {}).get(pipe.view_id)  # type: ignore[arg-type]
                if where is not None:
                    tally.ref_pipes += 1
                    tally.ref_ft += length
                    tally.ref_where.setdefault(where, None)
                else:
                    tally.repeat_pipes += 1
                    tally.repeat_ft += length
                continue
            if pipe.existing and not ctx.include_existing:
                if length:
                    existing_runs += 1
                    existing_ft += length
                continue
            if length is None:
                tally.unmeasured_pipes += 1
                if _in_riser_view(sheet, pipe.view_id):
                    tally.unmeasured_riser_pipes += 1
                continue
            if length <= 0:
                continue
            if length > _MAX_RUN_FT:  # corrupt geometry or scale: never let it overflow the totals
                bad += 1
                continue
            if ctx.review_flagged("pipe", pipe):
                tally.flagged += 1

            system = _system_code(pipe.system)
            size = _clean_size(pipe.size_in)
            mkey = (system, size, pipe.material)
            if mkey not in resolved:
                resolved[mkey] = _resolve_material(ctx.rules, system, size, pipe.material)
            material, stick, unit_cost = resolved[mkey]
            key = (system, size, material, bool(pipe.existing))
            acc = groups.get(key)
            if acc is None:
                acc = groups[key] = _PipeAcc(material=material, stick_length_ft=stick, unit_cost=unit_cost)
            acc.add(ctx.labels[pipe.sheet_id], length, ctx.ref("pipe", pipe),
                    below=getattr(pipe, "location", None) == "below_grade")
            if system == "UNKNOWN":
                unknown_runs += 1
                unknown_ft += length
                unknown_sheets.setdefault(ctx.labels[pipe.sheet_id], None)
            if size is None:
                unsized_runs += 1
                unsized_ft += length
                unsized_sheets.setdefault(ctx.labels[pipe.sheet_id], None)
        except Exception:  # defensive: one bad row must not sink the takeoff
            log.exception("takeoff: skipping pipe %s", getattr(pipe, "id", "?"))
            bad += 1

    if existing_runs:
        warnings.add(
            f"{_plural(existing_runs, 'existing pipe')} ({existing_ft:,.1f} LF) "
            f"{_verb(existing_runs, 'is', 'are')} not included."
        )
    if unknown_runs:
        warnings.add(
            f"{_plural(unknown_runs, 'pipe')} ({unknown_ft:,.1f} LF) on {_sheet_list(unknown_sheets)} "
            f"{_verb(unknown_runs, 'has', 'have')} no system. Set the system before you export."
        )
    if unsized_runs:
        warnings.add(
            f"{_plural(unsized_runs, 'pipe')} ({unsized_ft:,.1f} LF) on {_sheet_list(unsized_sheets)} "
            f"{_verb(unsized_runs, 'has', 'have')} no size. Set the size before you export."
        )
    if bad:
        warnings.add(
            f"{_plural(bad, 'pipe')} {_verb(bad, 'was', 'were')} left out because the drawn line or the "
            "scale is not valid. Check the sheet scale and redraw the pipe."
        )

    pipe_lines = [_pipe_line(system, size, existing, acc, waste_pct)
                  for (system, size, _material, existing), acc in groups.items()]
    return pipe_lines, _hanger_lines(groups, hangers)


@dataclass
class _HangerAcc:
    spacing: float
    rule: str
    material: Optional[str]
    hung: _PipeAcc = field(default_factory=lambda: _PipeAcc(material=None, stick_length_ft=0.0, unit_cost=None))
    below_ft: float = 0.0


def _hanger_lines(groups: Mapping[tuple[str, Optional[float], Optional[str], bool], _PipeAcc],
                  hangers: _HangerPolicy) -> list[TakeoffLine]:
    """Hanger lines per system, size, existing and spacing rule: ``ceil(hung LF / spacing)``
    on the LF without waste, apportioned to the sheets by hung LF. Pipe of two materials with
    the same spacing shares a line (one hanger size and spacing)."""
    if hangers.spacing <= 0:
        return []
    out: dict[tuple[str, Optional[float], bool, float, str], _HangerAcc] = {}
    for (system, size, material, existing), acc in groups.items():
        spacing, rule = hangers.rule(material, size)
        if spacing <= 0:
            continue
        h = out.setdefault((system, size, existing, spacing, rule), _HangerAcc(spacing, rule, material))
        if h.material != material:
            h.material = None  # mixed materials on one line: the rule says what was used
        for label, lf in acc.by_sheet.items():
            hung = lf if hangers.below_slab else max(0.0, lf - acc.below_by_sheet.get(label, 0.0))
            if hung > _EPS:
                h.hung.add(label, hung)
        if not hangers.below_slab:
            h.below_ft += sum(acc.below_by_sheet.values())
        h.hung.refs.extend(acc.refs)  # hangers are counted from these pipes
    lines: list[TakeoffLine] = []
    for (system, size, existing, spacing, rule), h in out.items():
        count = _ceil(h.hung.length_ft / spacing)
        if count <= 0:
            continue
        basis = f"{h.hung.length_ft:,.2f} LF at 1 per {spacing:g} ft ({rule}), rounded up"
        if h.below_ft > _EPS:
            basis += f"; {h.below_ft:,.2f} LF below the slab not hung"
        line = _hanger_line(system, size, existing, count, h.hung.sheets, _apportion(count, h.hung.by_sheet),
                            h.hung.refs)
        lines.append(line.model_copy(update={"material": h.material, "basis": basis}))
    return lines


def _resolve_material(
    rules: Sequence[MaterialRule],
    system: str,
    size: Optional[float],
    override: Optional[str],
) -> tuple[Optional[str], float, Optional[float]]:
    """(material, stick length ft, unit $/ft or None) for one pipe."""
    rule = material_for(system, size, rules)
    stick = rule.stick_length_ft if rule and rule.stick_length_ft > 0 else DEFAULT_STICK_LENGTH_FT
    material = (override or "").strip() or None
    if material is None or (rule is not None and material.casefold() == rule.material.strip().casefold()):
        if rule is None:
            return material, stick, None
        return rule.material, stick, _price(rule.unit_cost_per_ft)
    # Estimator override: take stick length / price from the catalog entry of that material if any.
    named = find_rule_by_material(material, rules, system)
    if named is None:
        return material, stick, None
    named_stick = named.stick_length_ft if named.stick_length_ft > 0 else stick
    return material, named_stick, _price(named.unit_cost_per_ft)


def _price(value: float | None) -> Optional[float]:
    v = _clean_amount(value)
    return v if v > 0 else None


def _pipe_line(system: str, size: Optional[float], existing: bool, acc: _PipeAcc, waste_pct: float) -> TakeoffLine:
    lf = round(acc.length_ft, 2)
    lf_waste = round(acc.length_ft * (1.0 + waste_pct / 100.0), 2)
    sticks = _ceil(lf_waste / acc.stick_length_ft) if acc.stick_length_ft > 0 else None
    extended = round(lf_waste * acc.unit_cost, 2) if acc.unit_cost else None
    label = size_label(size)
    material_text = acc.material or "Pipe"
    head = f"{label} {material_text}" if label else f"{material_text}, no size"
    if existing:
        head = f"(E) {head}"
    return TakeoffLine(
        category="pipe",
        system=system,
        system_name=system_name(system),
        description=f"{head} — {system_name(system)}",
        size_in=size,
        size_label=label,
        material=acc.material,
        quantity=lf,
        unit="LF",
        waste_pct=waste_pct,
        quantity_with_waste=lf_waste,
        sticks=sticks,
        unit_cost=acc.unit_cost,
        extended_cost=extended,
        existing=existing,
        sheets=sorted_sheet_labels(acc.sheets),
        by_sheet=_by_sheet(acc.by_sheet, 2),
        item_refs=list(acc.refs),
    )


def _hanger_line(
    system: str,
    size: Optional[float],
    existing: bool,
    count: int,
    sheets: set[str],
    by_sheet: dict[str, float],
    refs: Sequence[ItemRef] = (),
) -> TakeoffLine:
    label = size_label(size)
    head = f"{label} {HANGER_DESCRIPTION}" if label else f"{HANGER_DESCRIPTION}, no size"
    if existing:
        head = f"(E) {head}"
    return TakeoffLine(
        category="hanger",
        system=system,
        system_name=system_name(system),
        description=f"{head} — {system_name(system)}",
        item_type="hanger",
        size_in=size,
        size_label=label,
        quantity=float(count),
        unit="EA",
        quantity_with_waste=float(count),
        existing=existing,
        sheets=sorted_sheet_labels(sheets),
        by_sheet=_by_sheet(by_sheet, 0),
        item_refs=list(refs),
    )


# -------------------------------------------------------------------- fittings

def _fitting_lines(
    ctx: _Context,
    fittings: Iterable[FittingOut],
    pipes: Sequence[PipeOut],
    settings: ProjectSettings,
    warnings: _Warnings,
) -> list[TakeoffLine]:
    """One line per fitting type, system, size(s), material, name and existing flag (see
    :func:`_fitting_facts` for the material and the name)."""
    fittings = list(fittings)
    bad = 0
    existing_skipped = 0
    counted: list[FittingOut] = []
    suggestions = 0
    for fitting in fittings:
        if fitting.sheet_id not in ctx.sheets:
            continue
        if is_suggestion(fitting):
            suggestions += 1  # not counted until accepted, but waiting for that review
            if ctx.review_flagged("fitting", fitting):
                ctx.tallies[fitting.sheet_id].flagged += 1
            continue
        try:
            ctx.tallies[fitting.sheet_id].items += 1
            if (ctx.in_repeat_view(fitting.sheet_id, fitting.view_id, fitting.source)
                    or (fitting.type or "") == RISER_TYPE):
                # a riser or detail repeat, or a riser mark: its vertical pipe is counted by
                # app.takeoff.vertical. A riser-diagram item the vertical pipe of a single-storey
                # job counts (a drop mark, a riser-only fitting) is still one of the items to review.
                if fitting.id in ctx.diagram_items.get(fitting.sheet_id, ()) and ctx.review_flagged("fitting", fitting):
                    ctx.tallies[fitting.sheet_id].flagged += 1
                continue
            existing = bool(getattr(fitting, "existing", False))
            if existing and not ctx.include_existing:
                existing_skipped += 1
                continue
            _clean_size(fitting.size_in), _clean_size(fitting.size2_in)  # noqa: B018 - fail early on bad data
            counted.append(fitting)
            ctx.counted_fittings.append(fitting)
            if ctx.review_flagged("fitting", fitting):
                ctx.tallies[fitting.sheet_id].flagged += 1
        except Exception:
            log.exception("takeoff: skipping fitting %s", getattr(fitting, "id", "?"))
            bad += 1
    if existing_skipped:
        warnings.add(
            f"{_plural(existing_skipped, 'existing fitting')} {_verb(existing_skipped, 'is', 'are')} not included."
        )
    if suggestions:
        warnings.add(_suggestion_warning(suggestions, "fitting"))
    if bad:
        warnings.add(
            f"{_plural(bad, 'fitting')} {_verb(bad, 'was', 'were')} left out because {_verb(bad, 'its', 'their')} "
            "data is not valid."
        )
    try:
        _check_fittings_on_pipes(ctx, counted, pipes)
    except Exception:  # a sanity check must never sink the takeoff
        log.exception("takeoff: fitting/pipe check failed")
    try:
        facts = _fitting_facts(ctx, counted, pipes, fittings)
    except Exception:  # materials and names are presentation: never sink the takeoff
        log.exception("takeoff: fitting materials / names failed")
        facts = {}

    groups: dict[tuple[str, str, Optional[float], Optional[float], bool, Optional[str], str], _CountAcc] = {}
    odd_elbows: dict[str, None] = {}
    odd_groups: set[tuple] = set()
    for fitting in counted:
        type_code = (fitting.type or "").strip() or "other"
        fact = facts.get(fitting.id) or _FittingFact(None, fitting_name(type_code))
        if fact.odd_angle:
            odd_elbows.setdefault(ctx.labels[fitting.sheet_id], None)
        key = (type_code, _system_code(fitting.system), _clean_size(fitting.size_in), _clean_size(fitting.size2_in),
               bool(getattr(fitting, "existing", False)), fact.material, fact.name)
        groups.setdefault(key, _CountAcc()).add(ctx.labels[fitting.sheet_id], ctx.ref("fitting", fitting))
        if fact.odd_angle:
            odd_groups.add(key)
    if odd_elbows:
        n = sum(1 for f in facts.values() if f.odd_angle)
        warnings.add(f"{_plural(n, 'elbow')} on {_sheet_list(odd_elbows)} {_verb(n, 'turns', 'turn')} at an angle "
                     "no standard fitting makes (11-1/4, 22-1/2, 45, 60 or 90°). Check the pipe on the drawing.")

    lines = []
    for key, acc in groups.items():
        type_code, system, size, size2, existing, material, name = key
        # The run size leads; a branch size alone (run size unknown) stays out of the name, so the
        # description never claims a run size it does not know ('Tee', Size '— x 2"').
        sizes = (f"{_size_text(size)} x {_size_text(size2)}" if size is not None and size2 is not None
                 else _size_text(size))
        head = f"{sizes} {name}" if sizes else name
        if existing:
            head = f"(E) {head}"
        unit_cost = _price(settings.fitting_unit_cost.get(type_code))
        lines.append(
            TakeoffLine(
                category="fitting",
                system=system,
                system_name=system_name(system),
                description=f"{head} — {system_name(system)}",
                item_type=type_code,
                size_in=size,
                size_label=size_label(size),
                size2_label=size_label(size2),
                material=material,
                quantity=float(acc.count),
                unit="EA",
                quantity_with_waste=float(acc.count),
                unit_cost=unit_cost,
                extended_cost=round(acc.count * unit_cost, 2) if unit_cost else None,
                existing=existing,
                sheets=sorted_sheet_labels(acc.sheets),
                by_sheet=_by_sheet(acc.by_sheet, 0),
                item_refs=list(acc.refs),
                # an elbow whose pipes turn at no standard angle, or whose angle cannot be measured
                # (not exactly two pipe arms at it)
                needs_data=("angle not standard" if key in odd_groups
                            else "angle not known" if name == fitting_name("elbow_other") else None),
            )
        )
    return lines


# ------------------------------------------------------- fitting materials and names

#: Gravity drainage and vent systems: their fittings are named by flow (bends, sanitary tees,
#: combination wyes), as cast iron / PVC DWV fittings are bought.
_DWV_SYSTEMS = frozenset({"SAN", "VENT", "STORM"})
#: Standard bends (deflection in degrees) and their DWV names; elbows within
#: :data:`_ANGLE_SNAP_DEG` of one are that bend.
_BENDS: tuple[tuple[float, str, str], ...] = (
    (90.0, "1/4 bend", "90° elbow"), (60.0, "1/6 bend", "60° elbow"), (45.0, "1/8 bend", "45° elbow"),
    (22.5, "1/16 bend", "22-1/2° elbow"), (11.25, "1/32 bend", "11-1/4° elbow"),
)
_ANGLE_SNAP_DEG = 5.0
#: A riser mark this close to a drainage tee: the tee joins a stack (a sanitary tee).
_AT_STACK_PT = 12.0


@dataclass(frozen=True)
class _FittingFact:
    material: Optional[str]
    name: str
    odd_angle: bool = False


def _fitting_facts(ctx: _Context, counted: Sequence[FittingOut], pipes: Sequence[PipeOut],
                   all_fittings: Sequence[FittingOut]) -> dict[str, _FittingFact]:
    """Per counted fitting: the material of the pipe it joins and the name it is bought by.

    * **Material**: the run pipe through it (its system and run size, else its system), as the
      takeoff resolves that pipe's material; no pipe there: the project rule for its system and
      size. Valves and other in-line components keep no material (they are bought by type).
    * **Name**: on sanitary, vent and storm pipe a 90° elbow is a 1/4 bend, a 45° a 1/8 bend; a
      tee is a sanitary tee where it joins a stack (a riser mark at it) or on vent pipe, else a
      combination wye & 1/8 bend (a horizontal branch on a horizontal drain); a cross likewise
      doubled. An elbow of another angle is named by the standard bend its two pipes make, or
      flagged when they make none.
    """
    joins = _pipes_at(counted, pipes)
    risers: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for f in all_fittings:
        if (f.type or "") == RISER_TYPE and math.isfinite(f.x) and math.isfinite(f.y):
            risers[f.sheet_id].append((f.x, f.y))
    cache: dict[tuple[str, Optional[float], Optional[str]], Optional[str]] = {}

    def material(system: str, size: Optional[float], p: Optional[PipeOut]) -> Optional[str]:
        k = (system, size, p.material if p is not None else None)
        if k not in cache:
            cache[k] = _resolve_material(ctx.rules, system, size, k[2])[0]
        return cache[k]

    out: dict[str, _FittingFact] = {}
    seen: dict[tuple, _FittingFact] = {}
    for f in counted:
        type_code = (f.type or "").strip() or "other"
        system = _system_code(f.system)
        size = _clean_size(f.size_in)
        name = fitting_name(type_code)
        odd = False
        if type_code in COMPONENT_TYPES or type_code == vertical.COUPLING:
            out[f.id] = _FittingFact(None, name)
            continue
        where = _point_key(f)
        same_key = (where, type_code, system, size)
        if same_key in seen:  # the same fitting drawn twice at one spot: same answer
            out[f.id] = seen[same_key]
            continue
        near = joins.get(where, [])
        same = [p for p in near if _system_code(p.system) == system]
        run = [p for p in same if _clean_size(p.size_in) == size] or same
        mat = material(system, size, run[0] if run else None)
        dwv = system in _DWV_SYSTEMS
        if type_code.startswith("elbow"):
            angle = 90.0 if type_code == "elbow_90" else 45.0 if type_code == "elbow_45" else _deflection(f, near)
            bend = next((b for b in _BENDS if angle is not None and abs(angle - b[0]) <= _ANGLE_SNAP_DEG), None)
            if bend is not None:
                name = bend[1] if dwv else bend[2]
            else:
                odd = angle is not None  # measured, and no standard bend: flagged (unmeasured: angle not known)
        elif dwv and type_code in ("tee", "cross"):
            at_stack = any(math.hypot(f.x - x, f.y - y) <= _AT_STACK_PT for x, y in risers.get(f.sheet_id, ()))
            name = flow_fitting_name(type_code, system, at_stack=at_stack)
        out[f.id] = seen[same_key] = _FittingFact(mat, name, odd)
    return out


def flow_fitting_name(type_code: str, system: str, *, at_stack: bool) -> str:
    """The name a fitting of a standard angle is bought by (:func:`_fitting_facts`): on sanitary,
    vent and storm pipe a 90° elbow is a 1/4 bend, a 45° a 1/8 bend, a tee a sanitary tee where it
    joins a stack (``at_stack``) or on vent pipe, else a combination wye & 1/8 bend, a cross
    likewise doubled; on other systems the plain name ("90° elbow", "Tee")."""
    if system not in _DWV_SYSTEMS:
        return fitting_name(type_code)
    if type_code in ("elbow_90", "elbow_45"):
        angle = 90.0 if type_code == "elbow_90" else 45.0
        return next(b[1] for b in _BENDS if b[0] == angle)
    stack = at_stack or system == "VENT"
    if type_code == "tee":
        return "Sanitary tee" if stack else "Combination wye & 1/8 bend"
    if type_code == "cross":
        return "Double sanitary tee" if stack else "Double combination wye & 1/8 bend"
    return fitting_name(type_code)


def _point_key(f: FittingOut) -> tuple[str, float, float]:
    return (f.sheet_id, round(float(f.x), 2), round(float(f.y), 2))


def _pipes_at(fittings: Sequence[FittingOut], pipes: Sequence[PipeOut]
              ) -> dict[tuple[str, float, float], list[PipeOut]]:
    """Pipes through or ending at each fitting position (within :data:`_JOIN_TOL_PT`, else
    :data:`_NEAR_PIPE_PT`: a riser-centre elbow sits inside the riser circle), by
    :func:`_point_key`."""
    by_sheet: dict[str, list[PipeOut]] = defaultdict(list)
    for p in pipes:
        if len(p.points) >= 2 and all(math.isfinite(c) for pt in p.points for c in pt):
            by_sheet[p.sheet_id].append(p)
    spots: dict[str, dict[tuple[str, float, float], None]] = defaultdict(dict)
    for f in fittings:
        if math.isfinite(f.x) and math.isfinite(f.y):
            spots[f.sheet_id].setdefault(_point_key(f), None)
    out: dict[tuple[str, float, float], list[PipeOut]] = {}
    for sid, keys in spots.items():
        sp = by_sheet.get(sid, [])
        if not sp:
            continue
        ks = list(keys)
        tree = STRtree([LineString(p.points) for p in sp])
        where = shapely_points(np.array([(k[1], k[2]) for k in ks], dtype=float))
        for dist in (_JOIN_TOL_PT, _NEAR_PIPE_PT):
            found: dict[tuple[str, float, float], list[PipeOut]] = defaultdict(list)
            hits = tree.query(where, predicate="dwithin", distance=dist)
            for fi, pi in zip(hits[0].tolist(), hits[1].tolist()):
                found[ks[fi]].append(sp[pi])
            for k, ps in found.items():
                out.setdefault(k, ps)
    return out


def _deflection(f: FittingOut, near: Sequence[PipeOut]) -> Optional[float]:
    """How far the pipe turns at an elbow (degrees, 0 = straight on), from the two pipe arms
    leaving it; ``None`` when there are not exactly two."""
    arms: list[tuple[float, float]] = []
    for p in near:
        pts = p.points
        for a, b in zip(pts, pts[1:]):
            for here, there in ((a, b), (b, a)):
                if math.hypot(here[0] - f.x, here[1] - f.y) <= _JOIN_TOL_PT * 2:
                    dx, dy = there[0] - here[0], there[1] - here[1]
                    n = math.hypot(dx, dy)
                    if n > _EPS and not any(abs(dx / n * u + dy / n * v - 1.0) < 1e-3 for u, v in arms):
                        arms.append((dx / n, dy / n))
    if len(arms) != 2:
        return None
    (u1, v1), (u2, v2) = arms
    between = math.degrees(math.acos(max(-1.0, min(1.0, u1 * u2 + v1 * v2))))
    return 180.0 - between


#: A pipe passing this close to a fitting joins it (the detector puts fittings on the line).
_JOIN_TOL_PT = 1.5
#: A riser-centre elbow sits inside the riser circle, near (not on) its pipe.
_NEAR_PIPE_PT = 12.0


def _check_fittings_on_pipes(ctx: _Context, fittings: Sequence[FittingOut], pipes: Sequence[PipeOut]) -> None:
    """Tally counted auto fittings that no longer agree with the pipe under them.

    A detected fitting copies the size and system of the pipes it joins. After the
    estimator corrects or deletes those pipes, a fitting they reviewed (or one the service
    could not re-derive) may be stale: no pipe through it has its system and one of its
    sizes, or no pipe is left near it at all.
    """
    candidates: dict[str, list[FittingOut]] = defaultdict(list)
    for f in fittings:
        if f.source == "auto" and f.status != "edited" and math.isfinite(f.x) and math.isfinite(f.y):
            candidates[f.sheet_id].append(f)
    if not candidates:
        return
    by_sheet: dict[str, list[PipeOut]] = defaultdict(list)
    for p in pipes:
        if p.sheet_id in candidates and len(p.points) >= 2 and all(math.isfinite(c) for pt in p.points for c in pt):
            by_sheet[p.sheet_id].append(p)
    for sheet_id, fits in candidates.items():
        tally = ctx.tallies[sheet_id]
        sheet_pipes = by_sheet.get(sheet_id, [])
        if not sheet_pipes:
            tally.orphan_fittings += len(fits)
            continue
        tree = STRtree([LineString(p.points) for p in sheet_pipes])
        where = shapely_points(np.array([(f.x, f.y) for f in fits], dtype=float))
        near: dict[int, list[int]] = defaultdict(list)
        hits = tree.query(where, predicate="dwithin", distance=_JOIN_TOL_PT)
        for fi, pi in zip(hits[0].tolist(), hits[1].tolist()):
            near[fi].append(pi)
        close = set(tree.query(where, predicate="dwithin", distance=_NEAR_PIPE_PT)[0].tolist())
        for fi, f in enumerate(fits):
            if fi not in close:
                tally.orphan_fittings += 1
                continue
            if fi not in near:
                continue  # riser-centre elbow: near its pipe, not on it
            system = _system_code(f.system)
            sizes = {_clean_size(f.size_in), _clean_size(f.size2_in)}
            if not any(
                (system == "UNKNOWN" or _system_code(sheet_pipes[pi].system) == system)
                and (f.size_in is None or _clean_size(sheet_pipes[pi].size_in) in sizes)
                for pi in near[fi]
            ):
                tally.off_pipe_fittings += 1


# -------------------------------------------------------------------- fixtures

#: Sheets whose discipline is not known for sure (title block not read, a combined MEP sheet)
#: count with the plumbing sheets: occurrences there add up, as on any plumbing plan.
_PLUMBING_LIKE = frozenset({"plumbing", "mep", "unknown", "other", ""})


def _fixture_discipline(value: Optional[str]) -> str:
    """The discipline a fixture occurrence counts under (see :func:`_fixture_lines`)."""
    d = (value or "").strip().lower()
    return "plumbing" if d in _PLUMBING_LIKE else d


def _fixture_lines(
    ctx: _Context,
    fixtures: Iterable[FixtureOut],
    settings: ProjectSettings,
    warnings: _Warnings,
) -> list[TakeoffLine]:
    """One line per fixture type, tag and (for in-line devices on a pipe, such as cleanouts)
    system and size.

    The same mark drawn on sheets of two disciplines (a humidifier on the mechanical plan and
    again on the plumbing plan for its connections) is one unit: quantities add up within a
    discipline and the largest discipline's count is the quantity. The other discipline's
    occurrences stay in ``item_refs`` and a warning says so."""
    # (type, tag, system, size) -> discipline -> count
    groups: dict[tuple[str, Optional[str], Optional[str], Optional[float]], dict[str, _CountAcc]] = {}
    bad = 0
    suggestions = 0
    for fixture in fixtures:
        if fixture.sheet_id not in ctx.sheets:
            continue
        if is_suggestion(fixture):
            suggestions += 1  # not counted until accepted, but waiting for that review
            if ctx.review_flagged("fixture", fixture):
                ctx.tallies[fixture.sheet_id].flagged += 1
            continue
        try:
            ctx.tallies[fixture.sheet_id].items += 1
            if ctx.in_repeat_view(fixture.sheet_id, fixture.view_id, fixture.source, fixture=True, tag=fixture.tag):
                continue
            type_code = (fixture.type or "").strip() or "other"
            tag = (fixture.tag or "").strip().upper() or None
            size = _clean_size(getattr(fixture, "size_in", None))
            system = _system_code(fixture.system) if size is not None and fixture.system else None
            discipline = _fixture_discipline(getattr(ctx.sheets[fixture.sheet_id], "discipline", None))
            groups.setdefault((type_code, tag, system, size), {}).setdefault(discipline, _CountAcc()).add(
                ctx.labels[fixture.sheet_id], ctx.ref("fixture", fixture))
            if ctx.review_flagged("fixture", fixture):
                ctx.tallies[fixture.sheet_id].flagged += 1
        except Exception:
            log.exception("takeoff: skipping fixture %s", getattr(fixture, "id", "?"))
            bad += 1
    if suggestions:
        warnings.add(_suggestion_warning(suggestions, "fixture"))
    if bad:
        warnings.add(
            f"{_plural(bad, 'fixture')} {_verb(bad, 'was', 'were')} left out because {_verb(bad, 'its', 'their')} "
            "data is not valid."
        )

    lines = []
    for (type_code, tag, system, size), by_disc in groups.items():
        # the discipline that shows the most of them sets the quantity (ties: plumbing, this being
        # a plumbing takeoff, then the first in sheet order)
        top = max(a.count for a in by_disc.values())
        disc = min((d for d, a in by_disc.items() if a.count == top),
                   key=lambda d: (d != "plumbing", natural_sort_key(sorted_sheet_labels(by_disc[d].sheets)[0])))
        acc = by_disc[disc]
        refs = list(acc.refs)
        for other in by_disc.values():
            if other is not acc:
                refs += other.refs
        if len(by_disc) > 1:
            name_tag = tag or fixture_name(type_code).lower()
            others = sorted_sheet_labels({s for a in by_disc.values() if a is not acc for s in a.sheets})
            warnings.add(f"{name_tag} is drawn on {_listed(sorted_sheet_labels(acc.sheets))} and again on "
                         f"{_listed(others)} (another discipline's sheets): counted once, as on "
                         f"{_listed(sorted_sheet_labels(acc.sheets))}.")
        name = fixture_name(type_code)
        unit_cost = _price(settings.fixture_unit_cost.get(type_code))
        label = size_label(size) if size is not None else None
        desc = f"{name} ({tag})" if tag and not _names_tag(name, tag) else name
        if label:
            desc = f"{label} {desc}"
        lines.append(
            TakeoffLine(
                category="fixture",
                system=system,
                system_name=system_name(system) if system else None,
                description=desc,
                item_type=type_code,
                size_in=size,
                size_label=label,
                tag=tag,
                quantity=float(acc.count),
                unit="EA",
                quantity_with_waste=float(acc.count),
                unit_cost=unit_cost,
                extended_cost=round(acc.count * unit_cost, 2) if unit_cost else None,
                sheets=sorted_sheet_labels(acc.sheets),
                by_sheet=_by_sheet(acc.by_sheet, 0),
                item_refs=refs,
            )
        )
    return lines


# ------------------------------------------------- fixture names, groups, needs data

#: Sub-category of each fixture type: plumbing fixtures, equipment, specialties (Div 22
#: specialties: drains, cleanouts, arresters, trap primers, backflow preventers, mixing valves,
#: hose bibbs) and connections to equipment furnished or installed by others (a humidifier is
#: HVAC equipment the plumbing only connects). A type not listed is a specialty.
FIXTURE_SUBCATEGORY: dict[str, str] = {
    **{t: "fixture" for t in ("water_closet", "urinal", "lavatory", "sink", "mop_sink", "drinking_fountain",
                              "shower", "bathtub")},
    **{t: "equipment" for t in ("water_heater", "expansion_tank", "pump")},
    **{t: "specialty" for t in ("floor_drain", "floor_sink", "cleanout", "hose_bibb", "roof_drain", "trap_primer",
                                "backflow_preventer", "mixing_valve", "valve")},
    "humidifier": "by_others",
}
#: Words of a schedule description that make an 'other' fixture equipment.
_EQUIPMENT_WORDS = re.compile(r"\b(HEATER|PUMP|TANK|BOOSTER|SOFTENER|FILTER|COMPRESSOR|BOILER|INTERCEPTOR|"
                              r"SEPARATOR|HUMIDIFIER|CHILLER|EJECTOR)\b")
#: A description saying someone else furnishes or installs it: a connection by others.
#: 'Furnished / installed by' and 'by Div. NN' name someone else unless they name the plumbing
#: contractor or Division 22 ('FURNISHED BY P.C.', 'INSTALLED BY DIV 22' are this trade's own).
_PLUMBING_TRADE = r"(?:THE\s+)?(?:PLUMB|P\.?\s?C\b\.?|THIS\s+CONTRACTOR|CONTRACTOR\b|DIV(?:ISION)?\.?\s*22|SECTION\s*22)"
_BY_OTHERS = re.compile(r"\b(?:BY OTHERS|BY OWNER|NOT IN CONTRACT|N\.?I\.?C\b|"
                        r"(?:FURNISHED|INSTALLED|PROVIDED|SUPPLIED) BY (?!" + _PLUMBING_TRADE + r")|"
                        r"BY DIV(?:ISION)?\.?\s*(?!22\b)\d+|"
                        r"BY (?:THE )?(?:MECHANICAL|ELECTRICAL|GENERAL|HVAC) CONTRACTOR)")
#: The words a fixture or specialty name ends on ('WATER HAMMER ARRESTER', 'TIME SWITCH'):
#: a schedule description is cut after the last of these in its first clause, so a maker and
#: model number after it ('TIME SWITCH INTERMATIC #ET1705') stay out of the line.
_NAME_HEADS = frozenset("""
ARRESTER ARRESTOR SWITCH VALVE VALVES PRIMER HEATER TANK PUMP DRAIN DRAINS CLEANOUT METER GAUGE HYDRANT BIBB BOX
STATION UNIT PREVENTER FOUNTAIN COOLER SINK LAVATORY CLOSET URINAL SHOWER HEAD TUB BATHTUB BASIN GRATE CARRIER
SENSOR THERMOMETER REGULATOR TRAP MIXER BREAKER INTERCEPTOR FILTER SOFTENER STRAINER HUMIDIFIER EYEWASH
""".split())
_CLAUSE_END = re.compile(r"[:;,#(]|\s-\s|\s/\s")


def schedule_name(description: Optional[str]) -> Optional[str]:
    """The item name in a schedule description, as an estimator lists it: 'WATER HAMMER
    ARRESTER' -> 'Water hammer arrester'; 'TIME SWITCH INTERMATIC #ET1705CSPST, 7 DAY' ->
    'Time switch'; 'RECIRCULATION PUMP: BELL & GOSSETT # NBF-9U' -> 'Recirculation pump'.
    ``None`` when its first clause names nothing (a maker and model: 'A.O. SMITH # DEL-10')."""
    text = " ".join((description or "").upper().split())
    clause = _CLAUSE_END.split(text, maxsplit=1)[0].strip()
    words = clause.split()
    last = max((i for i, w in enumerate(words) if w.strip(".") in _NAME_HEADS), default=None)
    if last is None:
        return None
    name = " ".join(words[: last + 1])
    return name[:1] + name[1:].lower() if name else None


def _present_fixture_lines(lines: list[TakeoffLine], fixtures: Iterable[FixtureOut],
                           descriptions: Mapping[str, str]) -> list[TakeoffLine]:
    """Fixture lines as an estimator lists them: named from the schedule description of their
    tag when it names the item ('Water hammer arrester (WHA)', 'Time switch (TS)'; the type's
    name otherwise), split by size code where the plan gives one (an arrester's PDI size 'A'),
    and given their sub-category (:data:`FIXTURE_SUBCATEGORY`; a description saying 'by
    others' makes it a connection by others)."""
    by_id = {f.id: f for f in fixtures}
    desc = {str(k).strip().upper(): v for k, v in descriptions.items() if k and v}
    out: list[TakeoffLine] = []
    for line in lines:
        if line.category != "fixture":
            out.append(line)
            continue
        type_code = line.item_type or "other"
        raw = desc.get((line.tag or "").upper())
        name = schedule_name(raw) or fixture_name(type_code)
        if type_code == "other" and raw is None and line.tag:
            name = fixture_name(type_code)
        sub = FIXTURE_SUBCATEGORY.get(type_code) or (
            "equipment" if _EQUIPMENT_WORDS.search((raw or "").upper()) else "specialty")
        if _BY_OTHERS.search((raw or "").upper()):
            sub = "by_others"
        for part in _split_by_size_code(line, by_id):
            code = part[0]
            label = line.size_label
            head = f"{name} ({line.tag})" if line.tag and not _names_tag(name, line.tag) else name
            if code:
                head = f"{head}, size {code}"
            if label:
                head = f"{label} {head}"
            out.append(part[1].model_copy(update={"description": head, "subcategory": sub}))
    return out


def _split_by_size_code(line: TakeoffLine, by_id: Mapping[str, FixtureOut]) -> list[tuple[Optional[str], TakeoffLine]]:
    """A fixture line split by the size code at its tags ('"A"', a water hammer arrester's PDI
    size): one line per code, when every occurrence it lists is counted (no other discipline's
    copies) and they carry more than one code or one at all."""
    codes = [((getattr(by_id.get(r.id), "size_code", None) or "").strip().strip('"\u201c\u201d') or None, r)
             for r in line.item_refs]
    if not codes or not any(c for c, _ in codes) or len(codes) != int(round(line.quantity)):
        return [(None, line)]
    groups: dict[Optional[str], list[ItemRef]] = {}
    for c, r in codes:
        groups.setdefault(c, []).append(r)
    out = []
    for c in sorted(groups, key=lambda x: (x is None, x or "")):
        refs = groups[c]
        by_sheet: dict[str, float] = defaultdict(float)
        for r in refs:
            by_sheet[r.sheet_label] += 1
        unit_cost = line.unit_cost
        out.append((c, line.model_copy(update={
            "quantity": float(len(refs)), "quantity_with_waste": float(len(refs)), "item_refs": refs,
            "sheets": sorted_sheet_labels(by_sheet), "by_sheet": _by_sheet(by_sheet, 0),
            "extended_cost": round(len(refs) * unit_cost, 2) if unit_cost else None})))
    return out


def _with_group_and_data(line: TakeoffLine) -> TakeoffLine:
    """The line with its list (valves and specialties apart) and what it still needs."""
    group = None
    if line.category == "fitting" and (line.item_type or "") in COMPONENT_TYPES:
        group = "valves_specialties"
    elif line.category == "fixture" and line.subcategory == "specialty":
        group = "valves_specialties"
    need = line.needs_data
    if need is None:
        if line.category in ("pipe", "fitting", "hanger") and (line.system or "UNKNOWN") == "UNKNOWN":
            need = "no system"
        elif line.category in ("pipe", "hanger") and line.size_in is None:
            need = "no size"
        elif line.category == "fitting" and line.size_in is None and line.size2_label is None:
            need = "no size"
        elif line.category == "fixture" and (line.item_type or "other") == "other" and line.description.startswith(
                fixture_name("other")):
            need = "type not known"
        elif line.basis and re.search(r"\bassum", line.basis, re.I):
            need = "height assumed" if line.item_type == RISER_TYPE else "assumed"
    if group == line.group and need == line.needs_data:
        return line
    return line.model_copy(update={"group": group, "needs_data": need})


# --------------------------------------------------------------- sheet checks

def items_to_review(ctx: _Context) -> int:
    """Counted items the viewer still flags, on the included sheets: the total of the
    "items still need review" warning (``TakeoffSummary.items_to_review``)."""
    return sum(t.flagged for sid, t in ctx.tallies.items() if sid in ctx.sheets)


def counted_on_sheets(takeoff: Takeoff, labels: Collection[str]) -> tuple[float, int, int]:
    """(measured pipe LF, fittings, fixtures) the takeoff counts on the sheets with these
    labels, by the :func:`_summary` rules (computed couplings are not fittings). On every
    included sheet these are ``summary.total_pipe_ft``, ``.fittings`` and ``.fixtures``."""
    wanted = set(labels)
    pipe_ft = 0.0
    counts = Counter()
    for line in takeoff.lines:
        q = sum(v for label, v in line.by_sheet.items() if label in wanted)
        if not q:
            continue
        if line.category == "pipe":
            pipe_ft += q
        elif line.category == "fitting" and line.basis and line.item_type == vertical.COUPLING:
            continue
        elif line.category in ("fitting", "fixture"):
            counts[line.category] += int(round(q))
    return round(pipe_ft, 2), counts["fitting"], counts["fixture"]


def _in_riser_view(sheet: SheetOut, view_id: Optional[int]) -> bool:
    return view_id is not None and any(v.id == view_id and v.kind == "riser" for v in sheet.views)


def _sheet_warnings(ctx: _Context, sheets: Sequence[SheetOut], warnings: _Warnings,
                    diagram_sheets: Collection[str] = ()) -> None:
    """Sheet-level warnings, most important first.

    1. a sheet number included more than once (its quantities count twice);
    2. what the estimator has not checked yet: flagged items, unreviewed sheets, fittings
       that no longer match their pipe;
    3. per sheet, in sheet order: untouched scans, missing scale, unmeasured pipe, riser /
       detail pipe left out, the detector's doubts about the scale.

    Untouched scans are summarized in one message when there are more than
    :data:`_RASTER_LIST_MAX` of them (a fully scanned set must not drown the other notes).
    Pipe in the riser diagrams of ``diagram_sheets`` (labels) is not "without length": those
    diagrams give the job's vertical pipe from heights (:mod:`app.takeoff.vertical_drops`).
    """
    included = [s for s in sheets if s.id in ctx.sheets]

    def tally(s: SheetOut) -> _SheetTally:
        return ctx.tallies.get(s.id, _SheetTally())

    groups: dict[str, list[SheetOut]] = defaultdict(list)
    for s in included:
        if (s.sheet_number or "").strip():  # unnumbered sheets of different sets are not copies
            groups[sheet_label(s)].append(s)
    for base, group in groups.items():
        if len(group) < 2:
            continue
        files = list(dict.fromkeys(ctx.filenames.get(s.document_id) or "" for s in group))
        where = f" (in {_listed([f for f in files if f])})" if all(files) else ""
        warnings.add(
            f"Sheet {base} is included {len(group)} times{where}, so its quantities are counted {len(group)} times. "
            "Turn off In takeoff on the copy you don’t need on the Sheets tab."
        )

    flagged = [(ctx.labels[s.id], tally(s).flagged) for s in included if tally(s).flagged]
    if flagged:
        total = sum(n for _, n in flagged)
        shown = _listed([f"{label}: {n}" for label, n in flagged], more="more sheets")
        warnings.add(
            f"{_plural(total, 'item')} still {_verb(total, 'needs', 'need')} review ({shown}). "
            "Open the sheet and check them before you export."
        )
    # Every sheet in the takeoff counts, also one with nothing found on it (a scanned sheet to take
    # off by hand, or one detection missed): the same count as the project's "Sheets reviewed".
    unreviewed = [ctx.labels[s.id] for s in included if not s.reviewed]
    if unreviewed:
        n = len(unreviewed)
        warnings.add(
            f"{_plural(n, 'sheet')} in the takeoff {_verb(n, 'is', 'are')} not marked reviewed yet "
            f"({_listed(unreviewed, more='more')})."
        )
    off_pipe = [(ctx.labels[s.id], tally(s).off_pipe_fittings) for s in included if tally(s).off_pipe_fittings]
    if off_pipe:
        total = sum(n for _, n in off_pipe)
        warnings.add(
            f"{_plural(total, 'detected fitting')} {_verb(total, 'does', 'do')} not match the size or system of "
            f"the pipe {_verb(total, 'it sits', 'they sit')} on ({_listed([lb for lb, _ in off_pipe])}). "
            f"Check {_verb(total, 'it', 'them')} on the drawing."
        )
    orphans = [(ctx.labels[s.id], tally(s).orphan_fittings) for s in included if tally(s).orphan_fittings]
    if orphans:
        total = sum(n for _, n in orphans)
        warnings.add(
            f"{_plural(total, 'detected fitting')} {_verb(total, 'is', 'are')} no longer on any pipe "
            f"({_listed([lb for lb, _ in orphans])}). Delete {_verb(total, 'it', 'them')} or redraw the pipe."
        )

    scans = [
        ctx.labels[s.id] for s in included
        if s.is_raster and tally(s).items == 0 and s.sheet_type in _RASTER_TAKEOFF_SHEET_TYPES
    ]
    if len(scans) > _RASTER_LIST_MAX:
        warnings.add(
            f"{len(scans)} scanned sheets have no takeoff items yet ({_listed(scans)}). Set their scale and take "
            "them off with the manual tools."
        )
    for sheet in included:
        label = ctx.labels[sheet.id]
        t = tally(sheet)
        if sheet.is_raster and t.items == 0:
            # One actionable message for an untouched scan (calibration is part of manual takeoff).
            if sheet.sheet_type in _RASTER_TAKEOFF_SHEET_TYPES and len(scans) <= _RASTER_LIST_MAX:
                warnings.add(
                    f"{label} is a scanned sheet with no takeoff items yet. Set its scale and take it off with the "
                    "manual tools."
                )
            continue
        unmeasured = t.unmeasured_pipes - (t.unmeasured_riser_pipes if label in diagram_sheets else 0)
        has_scale = _has_scale(sheet)
        if not has_scale and not _is_nts(sheet) and (unmeasured or sheet.sheet_type in _MEASURED_SHEET_TYPES):
            if unmeasured:
                warnings.add(
                    f"{label} has no scale, so {_plural(unmeasured, 'pipe')} {_verb(unmeasured, 'has', 'have')} "
                    "no length. Set the sheet scale to include them."
                )
            else:
                warnings.add(f"{label} has no scale. Set the sheet scale before measuring pipe.")
        elif unmeasured:
            warnings.add(
                f"{label}: {_plural(unmeasured, 'pipe')} {_verb(unmeasured, 'is', 'are')} in not-to-scale views "
                f"(risers, details) and {_verb(unmeasured, 'has', 'have')} no length."
            )
        if t.ref_pipes:
            n = t.ref_pipes
            warnings.add(
                f"{label}: {_plural(n, 'pipe')} ({t.ref_ft:,.1f} LF) {_verb(n, 'is', 'are')} in reference-only "
                f"areas ({', '.join(t.ref_where)}) and {_verb(n, 'is', 'are')} counted there, not here."
            )
        if t.repeat_pipes:
            warnings.add(
                f"{label}: {_plural(t.repeat_pipes, 'pipe')} ({t.repeat_ft:,.1f} LF) in riser or detail views "
                f"{_verb(t.repeat_pipes, 'is', 'are')} not counted because those views repeat the plans. "
                "Vertical pipe is counted from the riser marks on the plans."
            )
        for where, note in _scale_doubts(sheet, has_scale):
            text = f"{label}{where}: {note}"
            warnings.add(text if note.endswith((".", "!", "?")) else f"{text}.")


def _scale_doubts(sheet: SheetOut, has_scale: bool) -> list[tuple[str, str]]:
    """(" (view title)" or "", warning) for the detector's scale doubts the estimator has not
    settled: the sheet's, then each measured view's that is not calibrated. Calibrating one
    view of a half-size print leaves the warning of every other view that still uses the guess."""
    out: dict[str, str] = {}
    if has_scale and sheet.scale.warning and sheet.scale.source != "calibrated":
        out.setdefault(sheet.scale.warning.strip(), "")
    for v in sheet.views:
        vs = v.scale
        ppf = vs.pts_per_ft
        if (vs.warning and vs.source != "calibrated" and not vs.nts and ppf is not None and math.isfinite(ppf)
                and ppf > 0 and v.reference is None):
            title = (v.title or "").strip()
            out.setdefault(vs.warning.strip(), f" ({title})" if title and len(sheet.views) > 1 else "")
    return [(where, note) for note, where in out.items() if note]


# --------------------------------------------------------------- sort / summary

def _line_sort_key(line: TakeoffLine) -> tuple:
    """Category, then system (SYSTEMS order), then size; type order breaks ties."""
    category = CATEGORY_ORDER.get(line.category, len(CATEGORY_ORDER))
    description = natural_sort_key(line.description)
    if line.category == "fixture":
        return (category, _FIXTURE_RANK.get(line.item_type or "", len(_FIXTURE_RANK)), description)
    if line.system is None:
        system_rank: tuple[int, str] = (len(_SYSTEM_RANK) + 1, "")
    else:
        system_rank = (_SYSTEM_RANK.get(line.system, len(_SYSTEM_RANK)), line.system)
    size_rank = (0, line.size_in) if line.size_in is not None else (1, 0.0)
    if line.category == "fitting":
        type_rank = _FITTING_RANK.get(line.item_type or "", len(_FITTING_RANK))
        return (category, system_rank, size_rank, type_rank, natural_sort_key(line.size2_label or ""), line.existing,
                description)
    return (category, system_rank, size_rank, line.existing, description)


def _unique_descriptions(lines: list[TakeoffLine]) -> list[TakeoffLine]:
    """Every line's description names it alone: lines that would read the same (a 4" 1/4 bend
    in hub-and-spigot and one in no-hub cast iron; two hanger spacings on one pipe size) add
    what tells them apart, the material first, then the size, the type and the tag, before
    the system name."""
    seen: dict[str, list[int]] = defaultdict(list)
    for i, line in enumerate(lines):
        seen[line.description].append(i)
    out = list(lines)
    for desc, idx in seen.items():
        if len(idx) < 2:
            continue
        head, sep, tail = desc.rpartition(" — ")
        if not sep:
            head, tail = desc, ""
        for parts in (("material",), ("material", "size2_label"), ("material", "size2_label", "item_type", "tag")):
            texts = []
            for i in idx:
                extra = [str(getattr(lines[i], a)).replace("_", " ") for a in parts if getattr(lines[i], a, None)]
                texts.append(", ".join([head, *extra]) + (f" — {tail}" if tail else ""))
            if len(set(texts)) == len(texts):
                break
        else:
            texts = [f"{t} ({k})" for k, t in enumerate(texts, start=1)]
        for i, text in zip(idx, texts):
            out[i] = lines[i].model_copy(update={"description": text})
    return out


def _summary(lines: Sequence[TakeoffLine]) -> TakeoffSummary:
    pipe = [line for line in lines if line.category == "pipe"]
    by_system: dict[str, float] = defaultdict(float)
    for line in pipe:
        by_system[line.system or "UNKNOWN"] += line.quantity
    ordered = sorted(by_system, key=lambda c: (_SYSTEM_RANK.get(c, len(_SYSTEM_RANK)), c))
    priced = [line.extended_cost for line in lines if line.extended_cost is not None]
    counts = Counter()
    for line in lines:
        if line.category == "fitting" and line.basis and line.item_type == vertical.COUPLING:
            counts["coupling"] += int(round(line.quantity))  # computed, reported apart (like hangers)
        elif line.category in ("fitting", "fixture"):
            counts[line.category] += int(round(line.quantity))
            if line.group == "valves_specialties":
                counts["valves_specialties"] += int(round(line.quantity))
    return TakeoffSummary(
        total_pipe_ft=round(sum(line.quantity for line in pipe), 2),
        total_pipe_ft_with_waste=round(sum(line.quantity_with_waste for line in pipe), 2),
        fittings=counts["fitting"],
        fixtures=counts["fixture"],
        couplings=counts["coupling"],
        valves_specialties=counts["valves_specialties"],
        confirmed_pipe_ft=round(sum(line.quantity for line in pipe if not line.needs_data), 2),
        needs_data_pipe_ft=round(sum(line.quantity for line in pipe if line.needs_data), 2),
        needs_data_lines=sum(1 for line in lines if line.needs_data),
        by_system_ft={code: round(by_system[code], 2) for code in ordered},
        total_cost=round(sum(priced), 2) if priced else None,
    )
