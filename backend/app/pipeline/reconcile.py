"""Cross-sheet label reconciliation: new-looking work that another sheet draws as existing.

Second line of defence behind the sheet-scope stamp and note (``sheet_meta.reference_scope``,
docs/realset/PLAN.md Track A2). Tenant sets often carry the landlord's shell sheet: the gas
main with its CFH loads, the condensate with its tonnages, the utility stubs, all drawn as
NEW work (no "(E)") because they are new to the landlord. The tenant's own plans of the same
area draw the same runs as existing: ``(E)2"G (572 CFH)``. When the landlord sheet carries no
FOR REFERENCE ONLY stamp and no "all work by the landlord" note, those repeated labels are the
evidence left.

Each analysed sheet gets a small JSON digest (:func:`sheet_digest`, kept on the sheet row):
its pipe labels in plan views as keys ``(system, size, load)``, whether each is marked existing
and whether it is demolition, the grid bubbles printed on the sheet, the sheets its matchlines
name, and the floor level its title names. :func:`reconcile` compares the digests of a set:

* **Same area only.** Two sheets are compared when they share a grid intersection (a lettered
  and a numbered grid bubble both on each sheet) or one's matchline names the other, and their
  titles do not name different floor levels.
* **The existing side** is plan-view labels marked existing on another sheet of the same area.
  Demolition is left out: a view or sheet titled DEMOLITION / DEMO / REMOVAL, a "(D)" label, or
  a label with TO BE REMOVED / REMOVE / DEMOLISH / ABANDON lettered beside it (replacement-in-
  kind work draws the old run as demolished and the new one as new with the same load).
* **Whole-sheet rule.** A sheet with at least 5 new labels that carry a load (CFH, MBH, TON,
  GPM), at least 80 % of them repeating an existing label of the same system, size and load on
  another sheet of the area, and none repeating a NEW label elsewhere, reads as a copy of
  existing / landlord work: it starts out of the takeoff with a warning naming the other sheets
  (unless the estimator set In takeoff). Taking a whole sheet out is the costly mistake, so the
  rule also needs:

  - the existing labels to be on a plan that is not the existing half of a replacement: a
    sheet or view titled EXISTING (an existing-conditions plan; not EXISTING AND NEW), or a
    sheet that says anywhere that work is removed, demolished, abandoned or replaced in kind
    (a general note or keynote rather than a label beside the run), is the usual companion of
    a new-work plan of the same runs and loads; it never takes the new-work plan out;
  - the sheet itself to letter no existing pipe (two or more "(E)" labels: it told new from
    existing on purpose, as for the per-run rule below);
  - no PHASE or ALTERNATE in the titles of the sheet or of the sheets of its area: a phase 2
    plan draws phase 1 as existing, an alternate draws the base bid as existing, and both
    phases or the alternate can be in the estimate;
  - the sheet not to be an ENLARGED or PARTIAL plan (sheet or plan view title): an enlarged
    plan often re-letters the existing mains of the overall plan without "(E)" around new
    work of its own that carries no load.
* **Per-run rule.** Otherwise a connected new run goes to review (its pipes' confidence drops
  below the review bar and the note says why) when one of its labels with a load repeats an
  existing label, or two different labels without a load do (``4"S`` lettered twice on one
  run is one fact). Nothing is excluded by this rule. It applies to sheets that mark no
  existing pipe themselves: a plan that letters "(E)" on some runs has told new from existing
  on purpose, and its new run carrying an existing run's label is the tie-in or extension
  (a new 1-1/4" condensate continuing the existing one, with the same tonnage).

A load is what makes a label specific: ``1"G (84.5 CFH)`` names one branch to one unit, while
``4"S`` appears on every plan. So the whole-sheet rule counts loaded labels only, exact
matches only (an existing ``(E)2"G`` with no load does not confirm ``2"G (383.5 CFH)``).

Pure functions over digests and plain item objects; ``app.services.label_check.apply_document``
is the DB hook the orchestrator calls after every sheet of a document is analysed (and after a
re-analysis).
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import Any, Optional

from app.systems import size_label

DIGEST_VERSION = 1
#: Sheet.meta keys: the digest of the sheet's labels and the last reconciliation result.
DIGEST_KEY = "label_digest"
RESULT_KEY = "reconcile"

#: Load units a label can carry (``labels._LOAD_KEYS``), in the order a key prefers them.
LOAD_KINDS = ("cfh", "mbh", "tons", "gpm")
_LOAD_UNIT = {"cfh": "CFH", "mbh": "MBH", "tons": "TON", "gpm": "GPM"}

#: Whole-sheet rule: at least this many loaded new labels, this share of them repeating
#: existing work elsewhere, and none repeating new work elsewhere.
MIN_LOADED = 5
MIN_SHARE = 0.8
#: Per-run rule: different labels without a load that must repeat existing work on one run.
MIN_UNLOADED_ON_RUN = 2
#: Per-run rule: a sheet with at least this many existing labels of its own marks existing
#: work itself, so its new runs are new on purpose.
OWN_EXISTING = 2
#: Confidence of a pipe flagged by the per-run rule (below the review bar, compute._LOW_CONFIDENCE).
REVIEW_CONFIDENCE = 0.5
REVIEW_NOTE = "Drawn as existing on {where}: check that this run is new work in your scope."

_DEMO_TITLE_RE = re.compile(r"\b(?:DEMOLITION|DEMO|REMOVALS?)\b")
#: An existing-conditions title (``EXISTING MECHANICAL PLAN``; not ``EXISTING AND NEW ...``).
_EXISTING_TITLE_RE = re.compile(r"\bEXIST(?:ING)?\b")
_NEW_TITLE_RE = re.compile(r"\bNEW\b")
#: Phased work or bid alternates in a title: the whole-sheet rule stays off (see the docstring).
_ENLARGED_RE = re.compile(r"\b(?:ENLARGED|PARTIAL)\b")
_PHASED_RE = re.compile(r"\b(?:PHASES?|PHASED|ALTERNATES?|ALT\.?\s*#?\s*\d+)\b")
_REMOVAL_RE = re.compile(
    r"\b(?:TO\s+BE\s+REMOVED|REMOVED?|DEMOLISH(?:ED)?|DEMO|ABANDON(?:ED)?|REPLACED?\s+IN\s+KIND)\b")
#: Grid bubble text: a lettered (A, B, a doubled AA, A.1) or numbered (1, 12, 2.5) grid line
#: (a tag such as WC in a circle beside a wall is not a grid name).
_GRID_RE = re.compile(r"^(?:(?P<letter>([A-Z])\2?)|(?P<number>\d{1,2}))(?:\.\d)?$")
_ORDINALS = {"FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5", "SIXTH": "6",
             "SEVENTH": "7", "EIGHTH": "8", "NINTH": "9", "TENTH": "10", "GROUND": "1", "BASEMENT": "B",
             "CELLAR": "B", "LOWER": "L", "MEZZANINE": "M", "ROOF": "R", "PENTHOUSE": "PH"}
_LEVEL_RE = re.compile(
    r"\b(?:(?P<word>FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|GROUND|LOWER)\s+(?:FLOOR|LEVEL)"
    r"|(?P<ord>\d{1,2})(?:ST|ND|RD|TH)\s+(?:FLOOR|LEVEL)"
    r"|(?:LEVEL|FLOOR)\s+(?P<num>\d{1,2}|[A-Z]\d?)"
    r"|(?P<typ>TYPICAL)\s+(?:FLOOR|LEVEL)"
    r"|(?P<named>BASEMENT|CELLAR|MEZZANINE|ROOF|PENTHOUSE))\b")


# ===================================================================== label keys

def load_of(extra: Optional[Mapping[str, Any]]) -> Optional[tuple[str, float]]:
    """``(unit, value)`` of the load written with a label (``(84.5 CFH)`` -> ``("cfh", 84.5)``)."""
    for kind in LOAD_KINDS:
        v = (extra or {}).get(kind)
        if isinstance(v, (int, float)) and math.isfinite(v) and v > 0:
            return kind, float(v)
    return None


def _load_text(load: Optional[tuple[str, float]]) -> str:
    if load is None:
        return ""
    kind, value = load
    return f"{round(value, 2):g} {_LOAD_UNIT[kind]}"


def label_key(system: Optional[str], size_in: Optional[float], extra: Optional[Mapping[str, Any]] = None
              ) -> Optional[tuple[str, str, str]]:
    """The comparable key of a pipe label: ``(system, size, load)``, e.g. ``("GAS", '1"',
    "84.5 CFH")``; the load is ``""`` when none is written. The label parser has already
    normalised the reading (``1-1/4"`` / ``1 1/4"``, ``G`` / ``GAS``, ``TON`` / ``TONS``,
    ``84.5CFH``, ``(37.5 TON).``); here only the value is rounded so 7.50 and 7.5 agree.
    None without both a system and a size."""
    if not system or str(system).upper() == "UNKNOWN":
        return None
    size = size_label(size_in) if isinstance(size_in, (int, float)) and size_in > 0 else None
    if not size:
        return None
    return str(system).upper(), size, _load_text(load_of(extra))


def key_text(key: Sequence[str]) -> str:
    """How a key reads in a note: ``1" GAS (84.5 CFH)``."""
    system, size, load = key
    return f"{size} {system}" + (f" ({load})" if load else "")


# ===================================================================== sheet digest

def _center(b: Sequence[float]) -> tuple[float, float]:
    return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0


def _inside(p: tuple[float, float], b: Sequence[float]) -> bool:
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


def _box_gap(a: Sequence[float], b: Sequence[float]) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def level_of(title: Optional[str]) -> Optional[str]:
    """The floor level a sheet or view title names (``FIRST FLOOR PLUMBING PLAN`` -> ``"1"``,
    ``LEVEL 2`` -> ``"2"``, ``ROOF PLAN`` -> ``"R"``), or None."""
    m = _LEVEL_RE.search((title or "").upper())
    if not m:
        return None
    if m.group("word"):
        return _ORDINALS[m.group("word")]
    if m.group("ord"):
        return str(int(m.group("ord")))
    if m.group("typ"):
        return "TYP"  # typical floors: never the same area as a numbered floor's own plan
    if m.group("num"):
        n = m.group("num")
        return str(int(n)) if n.isdigit() else n
    return _ORDINALS[m.group("named")]


def is_demolition_title(title: Optional[str]) -> bool:
    return bool(_DEMO_TITLE_RE.search((title or "").upper()))


def is_existing_title(title: Optional[str]) -> bool:
    """An existing-conditions title: ``EXISTING MECHANICAL PLAN`` (not ``EXISTING AND NEW``)."""
    t = (title or "").upper()
    return bool(_EXISTING_TITLE_RE.search(t)) and not _NEW_TITLE_RE.search(t)


def is_phased_title(title: Optional[str]) -> bool:
    """A title naming a phase or a bid alternate (``PHASE 1 PLUMBING PLAN``, ``ADD ALTERNATE 2``)."""
    return bool(_PHASED_RE.search((title or "").upper()))


def grid_bubbles(page: Any) -> list[str]:
    """Grid line names printed on the sheet: a letter or number in a circle that a long grid
    line runs out of (``notes._on_grid_line``: many diameters along its axis)."""
    from app.pipeline import notes

    texts = [t for t in (page.texts or []) if _GRID_RE.match((t.text or "").strip().upper())]
    if not texts:
        return []
    geo = notes._Geometry(page)
    out: set[str] = set()
    for t in texts:
        enc = notes._enclosure(geo, t)
        if enc is None or enc.shape not in ("circle", "other"):
            continue
        if enc.shape == "other":
            w, h = enc.bbox[2] - enc.bbox[0], enc.bbox[3] - enc.bbox[1]
            if not 0.7 < w / max(h, 1e-6) < 1.45:
                continue
        if notes._on_grid_line(geo, enc.bbox):
            out.add((t.text or "").strip().upper())
    return sorted(out)


def _view_of(center: tuple[float, float], views: Sequence[Any]) -> Optional[Any]:
    """The smallest view containing the point (a matchline strip or enlarged area sits
    inside its host plan)."""
    best, area = None, math.inf
    for v in views:
        b = v.bbox
        if _inside(center, b):
            a = (b[2] - b[0]) * (b[3] - b[1])
            if a < area:
                best, area = v, a
    return best


def sheet_digest(page: Any, views: Sequence[Any], labels: Iterable[Any], meta: Any) -> dict[str, Any]:
    """The JSON digest of one analysed sheet (see the module docstring). ``labels`` are the
    sheet's :class:`~app.pipeline.types.PipeLabel` s; only those in plan views are kept."""
    sheet_title = getattr(meta, "title", None)
    demo_sheet = is_demolition_title(sheet_title)
    record_sheet = is_existing_title(sheet_title)
    phased = is_phased_title(sheet_title)
    enlarged = bool(_ENLARGED_RE.search((sheet_title or "").upper()))
    labs = [lb for lb in labels if label_key(lb.system, lb.size_in, lb.extra) is not None]
    heights = [min(lb.bbox[2] - lb.bbox[0], lb.bbox[3] - lb.bbox[1]) for lb in labs]
    text_h = float(median([h for h in heights if h > 0])) if any(h > 0 for h in heights) else 6.0
    removal = [t.bbox for t in (page.texts or []) if _REMOVAL_RE.search((t.text or "").upper())]
    out_labels: list[dict[str, Any]] = []
    for lb in labs:
        c = _center(lb.bbox)
        view = _view_of(c, views)
        if view is None or getattr(view, "kind", "plan") != "plan":
            continue  # riser diagrams and details repeat plan labels: plan views only
        demo = (demo_sheet or bool(lb.extra.get("demolish")) or is_demolition_title(view.title)
                or any(_box_gap(lb.bbox, b) <= 2.5 * text_h for b in removal))
        phased = phased or is_phased_title(view.title)
        enlarged = enlarged or bool(_ENLARGED_RE.search((view.title or "").upper()))
        out_labels.append({
            "key": list(label_key(lb.system, lb.size_in, lb.extra) or ()),
            "existing": bool(lb.existing),
            "demo": bool(demo),
            "record": bool(record_sheet or is_existing_title(view.title)),
            "view": view.id,
            "ids": [int(i) for i in (lb.text_ids or [])],
            "at": [round(c[0], 1), round(c[1], 1)],
        })
    matchlines = sorted({str(v.reference["sheet"]).strip().upper() for v in views
                         if isinstance(getattr(v, "reference", None), dict)
                         and v.reference.get("kind") == "matchline" and v.reference.get("sheet")})
    return {
        "v": DIGEST_VERSION,
        "number": (str(getattr(meta, "sheet_number", None) or "").strip().upper() or None),
        "level": level_of(sheet_title),
        "phased": bool(phased),
        "enlarged": bool(enlarged),
        "removal": bool(removal),
        "grids": grid_bubbles(page),
        "matchlines": matchlines,
        "text_h": round(text_h, 2),
        "labels": out_labels,
    }


# ===================================================================== matching

def same_area(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Do two sheets draw the same part of the building? A matchline on one naming the other,
    or a shared grid intersection (a lettered and a numbered grid line on both), and no
    different floor levels in their titles."""
    la, lb = a.get("level"), b.get("level")
    if la and lb and la != lb:
        return False
    na, nb = a.get("number"), b.get("number")
    if (nb and nb in (a.get("matchlines") or [])) or (na and na in (b.get("matchlines") or [])):
        return True
    shared = set(a.get("grids") or []) & set(b.get("grids") or [])
    kinds = set()
    for g in shared:
        m = _GRID_RE.match(g)
        if m:
            kinds.add("letter" if m.group("letter") else "number")
    return kinds == {"letter", "number"}


@dataclass
class LabelMatch:
    """One new label of a sheet and what it repeats on other sheets of the same area."""

    index: int  # into the digest's labels
    key: tuple[str, str, str]
    existing_on: list[str] = field(default_factory=list)  # sheets drawing the same key as existing
    confirmed_on: list[str] = field(default_factory=list)  # ... of them evidence for the whole-sheet rule
    partial_on: list[str] = field(default_factory=list)  # same system and size, one side unloaded
    new_on: list[str] = field(default_factory=list)  # sheets drawing the same loaded key as new

    @property
    def loaded(self) -> bool:
        return bool(self.key[2])


@dataclass
class SheetResult:
    sheet: str  # the sheet id (digests are keyed by it)
    number: Optional[str]
    labels: int = 0  # new plan-view labels with a key
    own_existing: int = 0  # plan-view labels marked existing on the sheet itself
    loaded: int = 0  # ... of them with a load
    matched_loaded: int = 0  # loaded, repeating an existing label exactly
    confirmed: int = 0  # ... of them counting for the whole-sheet rule
    matched: int = 0  # any repeat of existing work (exact or system and size)
    new_hits: int = 0  # loaded, repeating a NEW label on another sheet
    areas: list[str] = field(default_factory=list)  # sheets of the same area
    others: list[str] = field(default_factory=list)  # sheets the matched existing labels are on
    whole_sheet: bool = False
    #: why the whole-sheet rule did not hold although the labels repeat existing work
    #: ("own_existing", "phased", "enlarged", or "replacement": the repeats are on existing-conditions or
    #: removal plans), or None
    held: Optional[str] = None
    matches: list[LabelMatch] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"labels": self.labels, "own_existing": self.own_existing, "loaded": self.loaded,
                "matched_loaded": self.matched_loaded, "confirmed": self.confirmed, "matched": self.matched,
                "new_hits": self.new_hits, "areas": self.areas, "others": self.others,
                "whole_sheet": self.whole_sheet, "held": self.held}


def _name(digest: Mapping[str, Any], sid: str) -> str:
    return str(digest.get("number") or sid)


def reconcile(digests: Mapping[str, Mapping[str, Any]]) -> dict[str, SheetResult]:
    """Match every sheet's new plan labels against existing labels on the other sheets of the
    same area (see the module docstring). ``digests``: sheet id -> :func:`sheet_digest`."""
    ok = {sid: d for sid, d in digests.items() if isinstance(d, Mapping) and d.get("v") == DIGEST_VERSION}
    exact: dict[str, set[tuple]] = {}
    work: dict[str, set[tuple]] = {}  # existing keys that count for the whole-sheet rule
    sized: dict[str, set[tuple]] = {}  # (system, size) of existing labels without a load
    sized_any: dict[str, set[tuple]] = {}  # (system, size) of every existing label
    new_loaded: dict[str, set[tuple]] = {}
    for sid, d in ok.items():
        ex, wk, sz, sza, nl = set(), set(), set(), set(), set()
        for lab in d.get("labels") or []:
            if lab.get("demo") or len(lab.get("key") or ()) != 3:
                continue
            k = tuple(lab["key"])
            if lab.get("existing"):
                ex.add(k)
                if not lab.get("record"):
                    wk.add(k)
                sza.add(k[:2])
                if not k[2]:
                    sz.add(k[:2])
            elif k[2]:
                nl.add(k)
        # a sheet saying anywhere that work is removed or replaced (a general note, a keynote)
        # may be the existing half of a replacement: its existing labels are no evidence
        exact[sid], work[sid] = ex, (set() if d.get("removal") else wk)
        sized[sid], sized_any[sid], new_loaded[sid] = sz, sza, nl

    results: dict[str, SheetResult] = {}
    for sid, d in ok.items():
        res = SheetResult(sheet=sid, number=d.get("number"))
        results[sid] = res
        areas = [t for t in ok if t != sid and same_area(d, ok[t])]
        res.areas = sorted(_name(ok[t], t) for t in areas)
        others: set[str] = set()
        confirmed_by: set[str] = set()
        for i, lab in enumerate(d.get("labels") or []):
            if lab.get("demo") or len(lab.get("key") or ()) != 3:
                continue
            if lab.get("existing"):
                res.own_existing += 1
                continue
            k = tuple(lab["key"])
            m = LabelMatch(i, k)  # type: ignore[arg-type]
            res.labels += 1
            for t in areas:
                name = _name(ok[t], t)
                if k in exact[t]:
                    m.existing_on.append(name)
                    if k in work[t]:
                        m.confirmed_on.append(name)
                elif (k[:2] in sized[t]) if k[2] else (k[:2] in sized_any[t]):
                    m.partial_on.append(name)
                if k[2] and k in new_loaded[t]:
                    m.new_on.append(name)
            res.loaded += int(m.loaded)
            res.matched_loaded += int(m.loaded and bool(m.existing_on))
            res.confirmed += int(m.loaded and bool(m.confirmed_on))
            res.matched += int(bool(m.existing_on or m.partial_on))
            res.new_hits += int(bool(m.new_on))
            others.update(m.existing_on)
            if m.loaded:
                confirmed_by.update(m.confirmed_on)
            res.matches.append(m)
        repeats = res.loaded >= MIN_LOADED and res.matched_loaded >= MIN_SHARE * res.loaded and res.new_hits == 0
        if not repeats:
            res.others = sorted(others)
        elif res.own_existing >= OWN_EXISTING:
            res.held, res.others = "own_existing", sorted(others)
        elif d.get("phased") or any(ok[t].get("phased") for t in areas):
            res.held, res.others = "phased", sorted(others)
        elif d.get("enlarged"):
            res.held, res.others = "enlarged", sorted(others)
        elif res.confirmed < MIN_SHARE * res.loaded:
            res.held, res.others = "replacement", sorted(others)
        else:
            res.whole_sheet, res.others = True, sorted(confirmed_by)
    return results


# ===================================================================== runs

def _endpoints(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    return [(float(points[0][0]), float(points[0][1])), (float(points[-1][0]), float(points[-1][1]))]


def _seg_dist(p: tuple[float, float], a: Sequence[float], b: Sequence[float]) -> float:
    ax, ay, bx, by = float(a[0]), float(a[1]), float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _touches(p: tuple[float, float], points: Sequence[Sequence[float]], tol: float) -> bool:
    return any(_seg_dist(p, points[i], points[i + 1]) <= tol for i in range(len(points) - 1))


def connected_runs(pipes: Sequence[Any], tol: float) -> list[list[int]]:
    """Indexes of ``pipes`` grouped into connected runs: same view and system, new, joined
    end to end or at a tee (an end within ``tol`` of the other pipe's line)."""
    idx = [i for i, p in enumerate(pipes) if not getattr(p, "existing", False)
           and len(getattr(p, "points", None) or []) >= 2]
    parent = {i: i for i in idx}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    groups: dict[tuple, list[int]] = {}
    for i in idx:
        groups.setdefault((getattr(pipes[i], "view_id", None), getattr(pipes[i], "system", None)), []).append(i)
    for members in groups.values():
        boxes = {}
        for i in members:
            pts = pipes[i].points
            xs, ys = [float(q[0]) for q in pts], [float(q[1]) for q in pts]
            boxes[i] = (min(xs) - tol, min(ys) - tol, max(xs) + tol, max(ys) + tol)
        for a_pos, i in enumerate(members):
            for j in members[a_pos + 1:]:
                if find(i) == find(j) or _box_gap(boxes[i], boxes[j]) > 0:
                    continue
                if (any(_touches(e, pipes[j].points, tol) for e in _endpoints(pipes[i].points))
                        or any(_touches(e, pipes[i].points, tol) for e in _endpoints(pipes[j].points))):
                    parent[find(j)] = find(i)
    runs: dict[int, list[int]] = {}
    for i in idx:
        runs.setdefault(find(i), []).append(i)
    return list(runs.values())


def runs_to_review(pipes: Sequence[Any], digest: Mapping[str, Any], result: SheetResult
                   ) -> list[tuple[list[int], list[str]]]:
    """``(pipe indexes, sheets)`` of each connected new run the per-run rule sends to review:
    one of its labels with a load repeats an existing label on another sheet of the area, or
    :data:`MIN_UNLOADED_ON_RUN` different labels without a load do. None on a sheet that marks
    existing pipe itself (:data:`OWN_EXISTING`). A pipe carries the labels whose text it was
    labelled from (``meta["label_ids"]``)."""
    if result.own_existing >= OWN_EXISTING:
        return []
    labels = digest.get("labels") or []
    by_text: dict[int, list[LabelMatch]] = {}
    for m in result.matches:
        if m.existing_on:
            for tid in labels[m.index].get("ids") or []:
                by_text.setdefault(int(tid), []).append(m)
    if not by_text:
        return []
    out = []
    for run in connected_runs(pipes, float(digest.get("text_h") or 6.0)):
        hits: dict[int, LabelMatch] = {}
        for i in run:
            meta = getattr(pipes[i], "meta", None) or {}
            for tid in meta.get("label_ids") or []:
                for m in by_text.get(int(tid), []):
                    hits[m.index] = m
        loaded = [m for m in hits.values() if m.loaded]
        unloaded = {m.key for m in hits.values() if not m.loaded}
        if loaded or len(unloaded) >= MIN_UNLOADED_ON_RUN:
            where = sorted({s for m in hits.values() for s in m.existing_on})
            out.append((sorted(run), where))
    return out


def join_names(names: Sequence[str]) -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def whole_sheet_warning(result: SheetResult) -> str:
    return (f"Not in the takeoff: {result.confirmed} of the {result.loaded} labels with a load on this sheet "
            f"are drawn as existing (E) on {join_names(result.others)}, and none as new work elsewhere, so this "
            "sheet reads as existing or landlord work shown for coordination. Its drawing and detected items are "
            "still shown. If the work is in your scope, turn on In takeoff on the Sheets tab.")


__all__ = ["DIGEST_KEY", "REVIEW_CONFIDENCE", "REVIEW_NOTE", "RESULT_KEY", "LabelMatch", "SheetResult", "connected_runs",
           "grid_bubbles", "is_demolition_title", "is_existing_title", "is_phased_title", "key_text", "label_key",
           "level_of", "load_of", "reconcile", "join_names", "runs_to_review", "same_area", "sheet_digest",
           "whole_sheet_warning"]
