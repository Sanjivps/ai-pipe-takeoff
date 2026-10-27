"""Intermediate data model of the analysis pipeline (the module contract).

COORDINATE CONVENTION — read this before touching geometry
-----------------------------------------------------------
Every coordinate in this module is in *display space*: PDF points (1/72 in),
origin at the top-left of the page AS DISPLAYED (i.e. after /Rotate is applied),
x to the right, y DOWN. This is the same space as the rendered sheet image divided
by (dpi / 72), and the same space the frontend uses for its SVG overlay
(``viewBox="0 0 width height"``).

The PDF engine (``pdf_engine``) returns drawing and text geometry in UNROTATED page
space; the extractor multiplies every point by the page's rotation matrix (and
re-normalizes rects) so nothing downstream ever has to think about /Rotate.

Text angle: degrees counter-clockwise from +x as seen on screen. 0 = normal
left-to-right text, 90 = text reading bottom-to-top, -90 = top-to-bottom.

Everything here is plain dataclasses so pages can be cached as JSON
(see ``to_json`` / ``page_from_json``).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Literal, Optional

Point = tuple[float, float]
BBox = tuple[float, float, float, float]  # x0, y0, x1, y1 (x0<=x1, y0<=y1)


# --------------------------------------------------------------------------- page

@dataclass
class Style:
    """A stroke style signature. Segments sharing a key were drawn with the same pen."""

    key: str  # stable id, e.g. "w1.40|#000000|6 3|P-SANR-PIPE"
    width: float  # stroke width in pt, rounded to 0.05 (0 = hairline)
    color: str  # "#rrggbb" or "none"
    dashes: str  # normalized dash array, "" = solid, e.g. "6 3" (phase dropped)
    layer: str = ""  # Optional Content Group (CAD layer) name, "" if none


@dataclass
class Segment:
    """A straight piece of stroked linework. Curves are flattened into short segments."""

    id: int
    x1: float
    y1: float
    x2: float
    y2: float
    style: str  # Style.key
    path_id: int  # index into PageData.paths
    curve: bool = False  # True if produced by flattening a bezier / arc


@dataclass
class VPath:
    """One PDF drawing path (a CAD entity or block piece)."""

    id: int
    bbox: BBox
    style: str  # Style.key ("" for fill-only paths)
    fill: Optional[str]  # "#rrggbb" or None
    closed: bool
    seg_ids: list[int]
    n_curves: int
    seqno: int  # paint order on the page (one step per paint operation)


@dataclass
class TextSpan:
    id: int
    text: str
    bbox: BBox
    size: float  # font size in pt
    angle: float  # see module docstring
    font: str = ""


@dataclass
class PageData:
    index: int  # 0-based page index in the source PDF
    width: float  # display-space width in pt
    height: float
    rotation: int
    has_vector: bool  # enough stroked linework for automatic detection
    is_raster: bool  # page is essentially one big image (scanned / flattened)
    image: str  # path of rendered PNG, relative to the document dir
    image_dpi: int
    thumb: str  # path of thumbnail PNG, relative to the document dir
    styles: dict[str, Style] = field(default_factory=dict)
    paths: list[VPath] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    texts: list[TextSpan] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)  # OCG names present on the page
    #: Human-readable extraction problems on this page (broken content stream, unreadable
    #: text, render fallback...). Surfaced as sheet warnings by the orchestrator.
    warnings: list[str] = field(default_factory=list)
    #: Drawing views known exactly from the source file (CAD viewports, read by
    #: ``dxf_extract``): bbox and exact scale. Empty for PDFs. When set, the
    #: orchestrator uses them instead of guessing scales from the sheet text.
    cad_views: list["View"] = field(default_factory=list)


# ------------------------------------------------------------------ sheet / scale

Discipline = Literal[
    "plumbing", "mechanical", "mep", "architectural", "electrical", "fire", "civil", "structural", "other", "unknown"
]
SheetType = Literal["plan", "enlarged_plan", "riser", "detail", "schedule", "legend", "specs", "cover", "other"]


@dataclass
class SheetMeta:
    sheet_number: Optional[str] = None  # e.g. "P1.0A", "P-101"
    title: Optional[str] = None  # e.g. "PLUMBING PLAN"
    discipline: Discipline = "unknown"
    sheet_type: SheetType = "other"
    confidence: float = 0.0
    # Whether automatic pipe detection should run on this sheet by default
    # (plans / enlarged plans / risers of plumbing or mechanical disciplines).
    analyze: bool = True
    #: The sheet is marked as not in this contract (a large FOR REFERENCE ONLY / BY OTHERS
    #: stamp, or a note saying all work shown on it is by the landlord / owner / others):
    #: ``{"trigger": "stamp" | "note", "text": evidence as read, "key": what the set-level
    #: guard compares}``, else None. Detection still runs; the sheet starts out of the takeoff
    #: (see sheet_meta.reference_scope and persistence.apply_meta).
    reference: Optional[dict] = None


#: text = read from a scale note; measured = derived from dimension strings (e.g. a
#: half-size print whose note says 1/4" but whose dimensions measure 1/8"); inferred =
#: estimated from the lettering height (a half-size print with no dimensions to measure);
#: calibrated = set by the estimator.
ScaleSource = Literal["text", "measured", "inferred", "calibrated", "llm", "default", "none"]


@dataclass
class ScaleInfo:
    pts_per_ft: Optional[float] = None  # page points per real-world foot
    text: Optional[str] = None  # as written, e.g. '1/4" = 1\'-0"'
    source: ScaleSource = "none"
    nts: bool = False  # explicitly "NOT TO SCALE" / "SCALE: NONE" (e.g. isometric risers)
    confidence: float = 0.0
    warning: Optional[str] = None  # e.g. "This page is 11x17, which is often a half-size print. …"
    #: The print size is not known (a reduced print with no paper outline and no dimensions to
    #: measure, or door swings that contradict the outline): ``pts_per_ft`` is a provisional
    #: guess and every length measured with it is provisional until the estimator calibrates
    #: or picks the print size.
    needs_calibration: bool = False
    #: The scale as printed on the sheet (the note's value at full size), kept where the value
    #: in use depends on the print size (``needs_calibration``, or a print size the estimator
    #: picked), so another print size can be picked.
    printed_pts_per_ft: Optional[float] = None
    #: Print sizes the estimator can pick from, largest factor first:
    #: ``[{"label": "Half size (22 × 34)", "factor": 0.5}, ...]``
    #: (``scale_views.print_size_options``); empty when the print size does not matter.
    print_sizes: list[dict] = field(default_factory=list)


@dataclass
class View:
    """A drawing viewport on a sheet (plan, enlarged plan, riser diagram, detail...)."""

    id: int
    bbox: BBox  # page region the view's linework occupies
    title: Optional[str] = None  # e.g. "PLUMBING PLAN", "WATER RISER DIAGRAM"
    number: Optional[str] = None  # the view bubble number, e.g. "1"
    kind: Literal["plan", "riser", "detail", "other"] = "plan"
    scale: ScaleInfo = field(default_factory=ScaleInfo)
    #: Reference-only view (items counted elsewhere), or None. A dict
    #: ``{"kind": "enlarged"|"duplicate"|"matchline", "sheet", "view", "items": "all"|"fixtures", "note"}``,
    #: see ``app.schemas_views`` (set by ``scale_views.detect_views``).
    reference: Optional[dict] = None
    #: The view's own annotation on the sheet: title, scale note, view bubble and title
    #: underline (``scale_views``); not persisted. Linework there is never pipe.
    annotation: Optional[BBox] = None


# ----------------------------------------------------------------- legend / labels

@dataclass
class LegendLineType:
    system: str  # canonical system code (app.systems.SYSTEMS)
    label: str  # legend text, e.g. "SANITARY WASTE"
    bbox: BBox  # bbox of the sample line
    style: Optional[str] = None  # matched Style.key of the sample linework
    abbreviation: Optional[str] = None  # inline text in the sample, e.g. "CW", "G"
    page: Optional[int] = None  # PageData.index of the page the sample is on
    #: The sample's breaks outside its inline text (pt, in order): [] = drawn solid, None = not
    #: measured (an older legend, an AI-read one). A linetype printed as loose pieces (every dash
    #: its own stroke) keeps its pattern here; a PDF dash array is in the style key instead.
    dash_gaps: Optional[list[float]] = None
    dash_pieces: Optional[list[float]] = None  # lengths of the drawn pieces between those breaks


@dataclass
class LegendSymbol:
    label: str  # e.g. "FLOOR DRAIN"
    bbox: BBox  # bbox of the symbol graphic
    fixture_type: Optional[str] = None  # app.systems.FIXTURE_TYPES code
    abbreviation: Optional[str] = None
    page: Optional[int] = None  # PageData.index of the page the symbol graphic is on


@dataclass
class FixtureTagInfo:
    """One row of a plumbing fixture schedule / fixture connection schedule."""

    tag: str  # e.g. "WC-1", "P-1", "LV"
    fixture_type: str  # FIXTURE_TYPES code
    description: str = ""
    connections: dict[str, float] = field(default_factory=dict)  # system code -> branch size (in)
    #: The schedule says its sizes are minimums ('PIPE SIZES SHOWN ARE MINIMUM'): a larger
    #: branch drawn on the plan is not a mismatch.
    sizes_minimum: bool = False


@dataclass
class Legend:
    """Project-wide knowledge gathered from legend, abbreviation and schedule sheets."""

    abbreviations: dict[str, str] = field(default_factory=dict)  # "CW" -> "DOMESTIC COLD WATER"
    system_aliases: dict[str, str] = field(default_factory=dict)  # label token -> system code (overrides defaults)
    line_types: list[LegendLineType] = field(default_factory=list)
    symbols: list[LegendSymbol] = field(default_factory=list)
    fixture_tags: dict[str, FixtureTagInfo] = field(default_factory=dict)  # tag (upper) -> info
    source_pages: list[int] = field(default_factory=list)


@dataclass
class PipeLabel:
    """A parsed pipe annotation such as '2"V', '(E)4"S', '1 1/4"CD', '3/4" HW', '4" SAN'."""

    raw: str
    text_ids: list[int]  # TextSpan ids composing the label
    bbox: BBox
    angle: float
    size_in: Optional[float] = None  # nominal size, snapped to app.systems.NOMINAL_SIZES
    size_label: Optional[str] = None  # app.systems.size_label(size_in)
    system: Optional[str] = None  # canonical system code, None if no system token
    existing: bool = False  # "(E)" / "EXIST" prefix
    extra: dict[str, Any] = field(default_factory=dict)  # e.g. {"cfh": 214.5, "tons": 7.5, "alt_systems": ["CW","HW"]}


@dataclass
class FixtureTag:
    """A fixture/equipment tag found on a plan, e.g. the 'WC' inside an oval."""

    raw: str
    tag: str  # normalized upper-case, e.g. "WC", "WC-1", "P-1"
    text_ids: list[int]
    bbox: BBox  # bbox of the tag text
    enclosure_bbox: Optional[BBox] = None  # bbox of the surrounding oval/circle/hexagon if found
    fixture_type: Optional[str] = None


# -------------------------------------------------------------- detection results

@dataclass
class DetectedPipe:
    points: list[Point]  # polyline in display space
    system: str  # SYSTEMS code ("UNKNOWN" if undetermined)
    size_in: Optional[float] = None
    size_label: Optional[str] = None
    existing: bool = False
    style: Optional[str] = None
    view_id: Optional[int] = None
    confidence: float = 0.5
    label_ids: list[int] = field(default_factory=list)  # TextSpan ids of labels used
    notes: str = ""
    #: Extra facts stored on the row (``app.pipeline.materials`` / ``schedule_check``):
    #: ``material_label``, ``material_text``, ``schedule_checks``.
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectedFitting:
    x: float
    y: float
    type: str  # app.systems.FITTING_TYPES code
    system: str
    size_in: Optional[float] = None
    size2_in: Optional[float] = None  # branch / reduced size for tees and reducers
    angle: Optional[float] = None
    view_id: Optional[int] = None
    confidence: float = 0.5
    existing: bool = False  # on existing "(E)" pipe (all connected runs existing)
    #: Extra facts for in-line components and riser marks (``app.pipeline.components`` /
    #: ``app.pipeline.risers``): ``tag``, ``riser`` {...}, ``detector``. Stored on the row.
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectedFixture:
    bbox: BBox
    type: str  # app.systems.FIXTURE_TYPES code
    tag: Optional[str] = None
    system: Optional[str] = None
    view_id: Optional[int] = None
    confidence: float = 0.5
    source: Literal["tag", "symbol", "example", "llm", "detector"] = "tag"  # detector: a symbol_detector suggestion
    #: Extra facts stored on the row, e.g. an in-line cleanout's pipe size ``{"size_in": 4}``.
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class StyleStat:
    """Per-style summary shown in the UI 'Layers' panel; lets estimators fix classification."""

    style: str
    width: float
    color: str
    dashes: str
    layer: str
    n_segments: int
    total_length: float  # pt
    ortho_ratio: float  # fraction of length that is horizontal / vertical / 45°
    label_hits: int  # pipe labels associated with this style
    classification: Optional[str]  # system code if treated as pipe, None if not pipe
    score: float  # pipe-likeness score 0..1
    sample: Optional[BBox] = None  # bbox of a representative piece, for UI zoom-to


@dataclass
class PipeDetectionResult:
    pipes: list[DetectedPipe] = field(default_factory=list)
    fittings: list[DetectedFitting] = field(default_factory=list)
    style_stats: list[StyleStat] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class PipelineSettings:
    """Tunables + estimator overrides passed into detection."""

    # style key -> system code to force-treat as pipe, or None to force-ignore.
    style_overrides: dict[str, Optional[str]] = field(default_factory=dict)
    snap_tol_pt: float = 2.5  # endpoint snapping tolerance
    gap_bridge_pt: float = 36.0  # max collinear gap to bridge (dashes, text breaks)
    min_pipe_len_pt: float = 6.0  # drop runs shorter than this
    use_llm: bool = False
    #: The page is a scan traced by ``raster_extract`` (its pens are the tracer's ink classes).
    traced: bool = False


@dataclass
class SheetAnalysis:
    meta: SheetMeta
    views: list[View]
    scale: ScaleInfo  # scale of the primary (largest scaled) view
    pipes: list[DetectedPipe] = field(default_factory=list)
    fittings: list[DetectedFitting] = field(default_factory=list)
    fixtures: list[DetectedFixture] = field(default_factory=list)
    style_stats: list[StyleStat] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Floor levels read on the sheet ({name, elevation_ft, text, bbox}; ``app.pipeline.risers``).
    levels: list[dict[str, Any]] = field(default_factory=list)
    #: The sheet's pipe labels in plan views, as compared across the set (``app.pipeline.reconcile``
    #: digest; JSON, kept on the sheet row). Empty when not read.
    label_digest: dict[str, Any] = field(default_factory=dict)
    #: Seconds per detection stage (views_scale, labels, pipes, fixtures, valves_risers).
    timings: dict[str, float] = field(default_factory=dict)


# --------------------------------------------------------------------- JSON cache

def to_json(obj: Any) -> str:
    return json.dumps(asdict(obj), separators=(",", ":"))


def _tup(v: Any) -> Any:
    return tuple(v) if isinstance(v, list) else v


def _from_columns(cls: type, cols: dict, tuple_fields: tuple[str, ...] = ()) -> list:
    """Rebuild dataclass rows from a column-by-column dict (page cache format 2)."""
    names = [f.name for f in fields(cls)]
    columns = [map(tuple, cols[n]) if n in tuple_fields else cols[n] for n in names]
    return list(map(cls, *columns))


def page_from_json(s: str) -> PageData:
    """PageData from ``to_json`` output (row by row) or the columnar page cache (format 2)."""
    d = json.loads(s)
    d.pop("format", None)
    d["styles"] = {k: Style(**v) for k, v in d.get("styles", {}).items()}
    paths, segs, texts = d.get("paths", []), d.get("segments", []), d.get("texts", [])
    d["paths"] = (_from_columns(VPath, paths, ("bbox",)) if isinstance(paths, dict)
                  else [VPath(**{**p, "bbox": _tup(p["bbox"])}) for p in paths])
    d["segments"] = _from_columns(Segment, segs) if isinstance(segs, dict) else [Segment(**sg) for sg in segs]
    d["texts"] = (_from_columns(TextSpan, texts, ("bbox",)) if isinstance(texts, dict)
                  else [TextSpan(**{**t, "bbox": _tup(t["bbox"])}) for t in texts])
    d["cad_views"] = [view_from_dict(v) for v in d.get("cad_views") or []]
    return PageData(**d)


def view_from_dict(v: dict) -> "View":
    """A ``View`` from its ``asdict`` form (nested ``ScaleInfo``)."""
    return View(**{**v, "bbox": _tup(v["bbox"]), "scale": ScaleInfo(**(v.get("scale") or {}))})


def legend_from_dict(d: dict) -> Legend:
    return Legend(
        abbreviations=d.get("abbreviations", {}),
        system_aliases=d.get("system_aliases", {}),
        line_types=[LegendLineType(**{**x, "bbox": _tup(x["bbox"])}) for x in d.get("line_types", [])],
        symbols=[LegendSymbol(**{**x, "bbox": _tup(x["bbox"])}) for x in d.get("symbols", [])],
        fixture_tags={k: FixtureTagInfo(**v) for k, v in d.get("fixture_tags", {}).items()},
        source_pages=d.get("source_pages", []),
    )
