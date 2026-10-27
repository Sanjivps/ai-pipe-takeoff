"""Pydantic models for the HTTP API (the backend <-> frontend contract).

Geometry is in display-space PDF points (see app/pipeline/types.py docstring).
Lengths are in feet. Pipe sizes are nominal inches (float) plus a display label.
The frontend mirrors these in frontend/src/api/types.ts — keep them in sync.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas_audit import ApprovalInfo, ItemRef
from app.schemas_exports import ExportTemplate
from app.schemas_risers import CouplingRule, LevelOut, LevelSetting, RiserInfo, VerticalHeights
from app.schemas_specs import SpecRuleEdit
from app.schemas_views import ViewReference

Point = tuple[float, float]
BBox = tuple[float, float, float, float]

ItemSource = Literal["auto", "manual", "detector"]  # detector: symbol-detector suggestion
ItemStatus = Literal["auto", "verified", "edited"]  # auto = untouched detection
JobStatus = Literal["queued", "running", "done", "error"]
DocStatus = Literal["queued", "processing", "ready", "error"]
SheetStatus = Literal["pending", "analyzing", "ready", "skipped", "error"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ settings

class MaterialRule(BaseModel):
    system: str  # SYSTEMS code
    min_size_in: float = 0.0
    max_size_in: float = 99.0
    material: str  # e.g. "PVC DWV Sch 40", "Copper Type L", "Black Steel Sch 40"
    stick_length_ft: float = 20.0
    unit_cost_per_ft: float = 0.0  # optional pricing, 0 = not priced


class HangerRule(BaseModel):
    """Hanger spacing for a material (first rule whose words appear in the pipe's material and
    whose size range holds the pipe's size wins; see ``app.takeoff.catalog.default_hanger_rules``)."""

    name: str = Field(min_length=1, max_length=80)  # "Copper, 1-1/4\" and smaller"
    #: Words looked for in the pipe's material (case-insensitive); empty = every material.
    match: list[str] = Field(default_factory=list, max_length=20)
    min_size_in: float = Field(default=0.0, ge=0.0, le=99.0)
    max_size_in: float = Field(default=99.0, ge=0.0, le=99.0)
    spacing_ft: float = Field(gt=0.0, le=100.0)  # one hanger per this many feet (ceil, no waste)
    enabled: bool = True


class ProjectSettings(BaseModel):
    waste_factor_pct: float = 10.0  # applied to pipe LF
    include_existing: bool = False  # include "(E)" existing pipe in material totals
    use_llm: bool = True  # use vision LLM assists when an API key is configured
    # Hangers: the first matching ``hanger_rules`` entry sets the spacing per material and size
    # (None = the defaults in app.takeoff.catalog, [] = one spacing for all pipe); pipe no rule
    # covers uses ``hanger_spacing_ft``. 0 disables hanger line items altogether. Pipe below the
    # slab gets none unless ``hangers_below_slab``.
    hanger_spacing_ft: float = 8.0
    hanger_rules: Optional[list[HangerRule]] = Field(default=None, max_length=30)
    hangers_below_slab: bool = False
    fitting_unit_cost: dict[str, float] = Field(default_factory=dict)  # fitting type -> $/ea (optional)
    fixture_unit_cost: dict[str, float] = Field(default_factory=dict)  # fixture type -> $/ea (optional)
    materials: list[MaterialRule] = Field(default_factory=list)  # empty -> app.takeoff.catalog defaults
    style_overrides: dict[str, Optional[str]] = Field(default_factory=dict)  # project-wide style -> system|None
    # Pricing is outside the takeoff scope: off = no cost fields in the takeoff API (nulled) or exports.
    show_pricing: bool = False
    # Client Excel template mapping (managed by /projects/{pid}/export-template; PUT /settings keeps it).
    export_template: Optional[ExportTemplate] = None
    # Estimator edits of the material rules read from the specifications, by rule key
    # (managed by /projects/{pid}/material-rules; None on a PUT /settings keeps the stored edits).
    spec_rule_edits: Optional[dict[str, SpecRuleEdit]] = None
    # Vertical pipe (app.schemas_risers): floor elevations entered by the estimator (they win over the
    # elevations printed on the drawings) and a typical floor-to-floor height for levels neither gives.
    levels: list[LevelSetting] = Field(default_factory=list, max_length=60)
    typical_floor_height_ft: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    # Single-storey vertical pipe (app.takeoff.vertical_drops): piping elevation, roof deck, depth
    # below the slab and rough-in heights. None = not sent (an older client): the stored ones are kept.
    vertical_heights: Optional[VerticalHeights] = None
    # Couplings per material rule (empty rules -> app.schemas_risers.default_coupling_rules()).
    couplings: bool = True
    coupling_rules: list[CouplingRule] = Field(default_factory=list, max_length=30)


# ------------------------------------------------------------------ projects

class ProjectCreate(BaseModel):
    name: str
    client: Optional[str] = None
    notes: Optional[str] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    client: Optional[str] = None
    notes: Optional[str] = None


class ProjectStats(BaseModel):
    documents: int = 0
    sheets: int = 0
    sheets_analyzed: int = 0
    sheets_reviewed: int = 0  # marked reviewed, included or not (kept for compatibility)
    sheets_included: int = 0  # sheets counted in the takeoff (the base for review progress)
    sheets_included_reviewed: int = 0  # of those, marked reviewed
    pipes: int = 0
    fittings: int = 0
    fixtures: int = 0
    # measured NEW plan pipe on included sheets that the takeoff counts (no computed risers)
    total_pipe_ft: float = 0.0
    existing_pipe_ft: float = 0.0  # counted existing "(E)" pipe on included sheets
    # new auto pipe in reference-only / riser / detail views on included sheets (not counted)
    reference_pipe_ft: float = 0.0
    # counted vertical (riser) pipe: the vertical part of the default takeoff's measured pipe
    vertical_pipe_ft: float = 0.0
    # the default takeoff's summary.total_pipe_ft (plan + vertical, the project's own
    # "include existing" setting): what the project header and the Takeoff tab show
    measured_pipe_ft: float = 0.0
    # the default takeoff's summary.items_to_review: counted items the viewer still flags (with
    # sheets_included_reviewed, what "Approved, review open" reads, kept live)
    items_to_review: int = 0
    analyzing: bool = False  # an analysis job of the project is queued or running
    documents_failed: int = 0  # drawing sets whose analysis failed (stopped ones not counted)
    documents_stopped: int = 0  # drawing sets whose analysis someone stopped
    sheets_failed: int = 0  # sheets that could not be read or traced (status "error")


class ProjectOut(ORM):
    id: str
    name: str
    client: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    stats: ProjectStats = Field(default_factory=ProjectStats)
    approval: Optional[ApprovalInfo] = None  # current takeoff approval (None = not approved)


# ------------------------------------------------------------- docs / jobs

#: What the Stop button records ("Dana Estimator stopped the analysis.", or
#: ``app.jobs.CANCELLED_MESSAGE`` without a name): a stop by a person, not a failure.
STOPPED_BY_SUFFIX = " stopped the analysis."
CANCELLED_MESSAGE = "The analysis was stopped."


def is_stop_message(text: Optional[str]) -> bool:
    t = (text or "").strip()
    return t == CANCELLED_MESSAGE or t.endswith(STOPPED_BY_SUFFIX)


class DocumentOut(ORM):
    id: str
    project_id: str
    filename: str
    page_count: int = 0
    status: DocStatus
    kind: Optional[Literal["vector", "raster", "mixed"]] = None
    error: Optional[str] = None
    created_at: datetime
    #: The uploaded file's format: a PDF set, or a CAD drawing (DXF, or DWG converted to DXF).
    source_format: Literal["pdf", "dxf", "dwg"] = "pdf"
    #: Status "error" because someone pressed Stop (shown as stopped, not failed).
    stopped: bool = False

    @model_validator(mode="after")
    def _derive_stopped(self) -> "DocumentOut":
        self.stopped = self.status == "error" and is_stop_message(self.error)
        return self


#: Where each step of a drawing-set analysis starts in the job's progress (0..1): reading
#: the sheets, then title blocks and legends, then finding the items sheet by sheet. The
#: orchestrator's progress budget is built on these (app.pipeline.orchestrator).
ANALYZE_STEP_STARTS: tuple[float, ...] = (0.0, 0.35, 0.47)


class JobOut(ORM):
    id: str
    project_id: str
    document_id: Optional[str] = None
    sheet_id: Optional[str] = None
    kind: Literal["analyze_document", "reanalyze_sheet", "find_similar"]
    status: JobStatus
    progress: float = 0.0  # 0..1
    message: Optional[str] = None
    step: Optional[int] = None  # current step of ``steps`` (1-based) while a set is analyzed ("Step 2 of 3")
    steps: Optional[int] = None
    error: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None
    # A finished drawing-set analysis: seconds per step ({"stages": {extract, title_blocks,
    # legend, detect}, "sheets": [{sheet, page, seconds, stages: {views_scale, labels, pipes,
    # fixtures, valves_risers, save}}], "seconds"}). None for other jobs and older runs.
    timings: Optional[dict[str, Any]] = None
    #: Ended because someone pressed Stop (status "error", message "Stopped").
    stopped: bool = False

    @model_validator(mode="after")
    def _derive_step(self) -> "JobOut":
        """A running drawing-set analysis reports its step from its progress (no stored column)."""
        self.stopped = self.status == "error" and self.message == "Stopped"
        if self.steps is None and self.kind == "analyze_document" and self.status == "running":
            self.steps = len(ANALYZE_STEP_STARTS)
            self.step = sum(1 for start in ANALYZE_STEP_STARTS if self.progress >= start) or 1
        return self


class UploadResult(BaseModel):
    document: DocumentOut
    job: JobOut


# ------------------------------------------------------------------- sheets

class PrintSizeOut(BaseModel):
    """A print size the estimator can pick for a sheet whose print size is not known."""

    label: str  # "Half size (22 × 34)", "24 × 36 (ARCH D) fitted to the page"
    factor: float  # the printed scale × factor = the scale on this page


class ScaleOut(BaseModel):
    pts_per_ft: Optional[float] = None
    text: Optional[str] = None
    # text = scale note; measured = from dimension strings; calibrated = set by the estimator
    source: Literal["text", "measured", "inferred", "calibrated", "llm", "default", "none"] = "none"
    nts: bool = False
    confidence: float = 0.0
    warning: Optional[str] = None
    # The print size is not known: pts_per_ft is a provisional guess, so the lengths measured
    # with it are provisional until the estimator calibrates or picks the print size.
    needs_calibration: bool = False
    # The scale as printed (the note at full size) where the value in use depends on the print size.
    printed_pts_per_ft: Optional[float] = None
    print_sizes: list[PrintSizeOut] = Field(default_factory=list, max_length=20)


class ViewOut(BaseModel):
    id: int
    bbox: BBox
    title: Optional[str] = None
    number: Optional[str] = None
    kind: Literal["plan", "riser", "detail", "other"] = "plan"
    scale: ScaleOut = Field(default_factory=ScaleOut)
    reference: Optional[ViewReference] = None  # reference-only view (see app.schemas_views)


class SheetCounts(BaseModel):
    pipes: int = 0
    fittings: int = 0
    fixtures: int = 0
    pipe_ft: float = 0.0  # measured NEW pipe the takeoff counts (no computed risers)
    existing_pipe_ft: float = 0.0  # counted existing "(E)" pipe
    # new auto pipe in reference-only / riser / detail views: shown, counted elsewhere or not at all
    reference_pipe_ft: float = 0.0
    # fixtures in reference-only views (shown, counted on another sheet): part of ``fixtures``
    reference_fixtures: int = 0
    # items the viewer flags for review (app.takeoff.compute.needs_review, the viewer's
    # "Needs review" count): every flagged pipe, fitting and fixture on the sheet
    needs_review: int = 0


class SheetOut(ORM):
    id: str
    project_id: str
    document_id: str
    page_index: int
    sheet_number: Optional[str] = None
    title: Optional[str] = None
    discipline: str = "unknown"
    sheet_type: str = "other"
    width: float
    height: float
    rotation: int = 0
    image_url: str
    thumb_url: str
    image_dpi: int
    has_vector: bool
    is_raster: bool
    status: SheetStatus
    included: bool  # counted in the takeoff
    reviewed: bool  # estimator marked the sheet as reviewed
    scale: ScaleOut = Field(default_factory=ScaleOut)
    views: list[ViewOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    counts: SheetCounts = Field(default_factory=SheetCounts)
    levels: list[LevelOut] = Field(default_factory=list)  # floor elevations printed on the sheet
    riser_labels: dict[str, str] = Field(default_factory=dict)  # riser diagram: riser tag -> its pipe label
    #: Why the sheet started out of the takeoff as reference-only / work by others: the stamp
    #: or note read on it ("FOR REFERENCE ONLY"), None when nothing was read.
    reference_note: Optional[str] = None


class SheetUpdate(BaseModel):
    sheet_number: Optional[str] = None
    title: Optional[str] = None
    discipline: Optional[str] = None
    sheet_type: Optional[str] = None
    included: Optional[bool] = None
    reviewed: Optional[bool] = None


class ScaleSet(BaseModel):
    """Set a sheet's (or one view's) scale: either directly or by two-point calibration."""

    # None = whole sheet: views that follow the sheet scale take the new one; views with their
    # own different scale keep it, and NTS risers/details stay NTS unless every view is NTS
    # (then the estimator is overriding the note). Setting NTS makes every view NTS.
    view_id: Optional[int] = None
    pts_per_ft: Optional[float] = None
    p1: Optional[Point] = None
    p2: Optional[Point] = None
    distance_ft: Optional[float] = None  # real distance between p1 and p2
    preset: Optional[str] = None  # e.g. '1/4" = 1\'-0"' (parsed server-side)
    # The print size, as a share of full size (0.5 = half size): every view whose scale depends
    # on the print size (``printed_pts_per_ft``) takes its printed scale × this factor.
    print_factor: Optional[float] = None


class ViewScale(BaseModel):
    id: int
    scale: ScaleOut


class ScaleRestore(BaseModel):
    """Put a sheet's scales back as an earlier response showed them (undo of a scale change):
    the sheet scale, the listed views' scales (others keep theirs) and the sheet warnings
    the change cleared (only scale warnings come back; any other warning text is ignored)."""

    scale: ScaleOut
    views: list[ViewScale] = Field(default_factory=list, max_length=500)
    warnings: list[str] = Field(default_factory=list, max_length=200)


# -------------------------------------------------------------------- items

class PipeOut(ORM):
    id: str
    sheet_id: str
    points: list[Point]
    system: str
    size_in: Optional[float] = None
    size_label: Optional[str] = None
    existing: bool = False
    material: Optional[str] = None
    length_ft: Optional[float] = None  # None when no scale applies (NTS view / uncalibrated)
    view_id: Optional[int] = None
    style: Optional[str] = None
    confidence: float = 1.0
    source: ItemSource = "auto"
    status: ItemStatus = "auto"
    notes: Optional[str] = None
    # Material basis (app.services.materials): "Estimator", 'Label "4\"S PVC"', "Spec 22 13 16 2.2 (P3.0)"…;
    # set on takeoff pipes, "Estimator" / None elsewhere. material_label: the pipe's label naming a material.
    material_source: Optional[str] = None
    material_label: Optional[str] = None
    location: Optional[Literal["above_grade", "below_grade"]] = None  # takeoff pipes: above / below grade


class PipeCreate(BaseModel):
    points: list[Point] = Field(min_length=2)
    system: str = "UNKNOWN"
    size_in: Optional[float] = None
    existing: bool = False
    material: Optional[str] = None
    notes: Optional[str] = None


class PipeUpdate(BaseModel):
    points: Optional[list[Point]] = None
    system: Optional[str] = None
    size_in: Optional[float] = None
    existing: Optional[bool] = None
    material: Optional[str] = None
    status: Optional[ItemStatus] = None
    notes: Optional[str] = None


class FittingOut(ORM):
    id: str
    sheet_id: str
    x: float
    y: float
    type: str
    system: str
    size_in: Optional[float] = None
    size2_in: Optional[float] = None
    size_label: Optional[str] = None
    existing: bool = False  # on existing "(E)" pipe
    view_id: Optional[int] = None
    confidence: float = 1.0
    source: ItemSource = "auto"
    status: ItemStatus = "auto"
    tag: Optional[str] = None  # in-line components: the plan tag ('BV-1'); risers: the riser tag ('WS-1')
    riser: Optional[RiserInfo] = None  # type 'riser' only (app.schemas_risers)


class FittingCreate(BaseModel):
    x: float
    y: float
    type: str
    system: str = "UNKNOWN"
    size_in: Optional[float] = None
    size2_in: Optional[float] = None
    existing: Optional[bool] = None  # None = new
    tag: Optional[str] = Field(default=None, max_length=50)
    riser: Optional[RiserInfo] = None


class FittingUpdate(BaseModel):
    x: Optional[float] = None
    y: Optional[float] = None
    type: Optional[str] = None
    system: Optional[str] = None
    size_in: Optional[float] = None
    size2_in: Optional[float] = None
    existing: Optional[bool] = None
    status: Optional[ItemStatus] = None
    tag: Optional[str] = Field(default=None, max_length=50)
    riser: Optional[RiserInfo] = None


class FixtureOut(ORM):
    id: str
    sheet_id: str
    bbox: BBox
    type: str
    tag: Optional[str] = None
    system: Optional[str] = None
    view_id: Optional[int] = None
    confidence: float = 1.0
    source: ItemSource = "auto"
    status: ItemStatus = "auto"
    size_in: Optional[float] = None  # an in-line device on a pipe (a cleanout): the pipe's size
    size_code: Optional[str] = None  # a quoted qualifier at the tag ('"A"': a water hammer arrester's PDI size)


class FixtureCreate(BaseModel):
    bbox: BBox
    type: str
    tag: Optional[str] = None


class FixtureUpdate(BaseModel):
    bbox: Optional[BBox] = None
    type: Optional[str] = None
    tag: Optional[str] = None
    status: Optional[ItemStatus] = None


class FindSimilarRequest(BaseModel):
    """Count-by-example: the estimator boxes one symbol, we find the rest."""

    bbox: BBox
    type: str  # fixture type to assign to matches
    tag: Optional[str] = None
    scope: Literal["sheet", "project"] = "sheet"
    threshold: float = 0.8  # similarity 0..1


class FindSimilarResult(BaseModel):
    created: list[FixtureOut]
    matched_sheets: int
    already_counted: int = 0  # matches an existing fixture already stands for (not created again)


class BulkItems(BaseModel):
    op: Literal["update", "delete", "verify"]
    pipe_ids: list[str] = Field(default_factory=list)
    fitting_ids: list[str] = Field(default_factory=list)
    fixture_ids: list[str] = Field(default_factory=list)
    # for op=update: fields applied to every selected item where applicable
    system: Optional[str] = None
    size_in: Optional[float] = None
    existing: Optional[bool] = None
    type: Optional[str] = None


class ItemsRestore(BaseModel):
    """Undo of a delete: the deleted items exactly as the API returned them. They come back
    with the same ids, source, confidence and review status (not as new hand-placed items).
    Only items the change history shows deleted from this sheet are restored."""

    pipes: list[PipeOut] = Field(default_factory=list, max_length=5000)
    fittings: list[FittingOut] = Field(default_factory=list, max_length=5000)
    fixtures: list[FixtureOut] = Field(default_factory=list, max_length=5000)


class StyleStatOut(BaseModel):
    style: str
    width: float
    color: str
    dashes: str
    layer: str
    n_segments: int
    total_length: float
    ortho_ratio: float
    label_hits: int
    classification: Optional[str] = None
    score: float
    sample: Optional[BBox] = None
    # The estimator set this style's reading: on this sheet, or project-wide in Settings.
    overridden: Optional[Literal["sheet", "project"]] = None


class SheetDetail(BaseModel):
    sheet: SheetOut
    pipes: list[PipeOut]
    fittings: list[FittingOut]
    fixtures: list[FixtureOut]
    style_stats: list[StyleStatOut] = Field(default_factory=list)
    # Items of the sheet's riser diagrams the takeoff counts although those views repeat the
    # plans (single-storey job: the drop marks behind the vertical pipe, the riser-only fittings):
    # the viewer's review queue counts their flags like the takeoff (ReviewScope.diagram_items).
    diagram_items: list[str] = Field(default_factory=list)


class ReanalyzeRequest(BaseModel):
    style_overrides: dict[str, Optional[str]] = Field(default_factory=dict)  # merged into sheet overrides
    keep_reviewed: bool = True  # keep manual / verified / edited items


# ------------------------------------------------------------------ takeoff

class TakeoffLine(BaseModel):
    category: Literal["pipe", "fitting", "fixture", "hanger"]
    system: Optional[str] = None
    system_name: Optional[str] = None
    description: str  # e.g. '2" PVC DWV Sch 40 — Sanitary / Waste'
    item_type: Optional[str] = None  # fitting / fixture type code
    size_in: Optional[float] = None
    size_label: Optional[str] = None
    size2_label: Optional[str] = None
    material: Optional[str] = None
    quantity: float  # LF for pipe (before waste), EA otherwise
    unit: Literal["LF", "EA"]
    waste_pct: float = 0.0
    quantity_with_waste: float
    sticks: Optional[int] = None  # pipe only: ceil(LF w/ waste / stick length)
    unit_cost: Optional[float] = None
    extended_cost: Optional[float] = None
    existing: bool = False
    tag: Optional[str] = None  # fixture lines: the plan tag, e.g. "WC-1"
    sheets: list[str] = Field(default_factory=list)  # sheet numbers contributing
    by_sheet: dict[str, float] = Field(default_factory=dict)  # sheet number -> quantity (LF / EA, before waste)
    item_refs: list[ItemRef] = Field(default_factory=list)  # the drawing items counted in this line
    # How a derived quantity was worked out: couplings ("ceil(23.80 LF / 10 ft) = 3 sticks + 14 fitting
    # ends"), vertical riser pipe ("WS-1: LEVEL 1 0'-0\" to LEVEL 2 14'-0\" = 14 LF").
    basis: Optional[str] = None
    # Where an estimator lists the line when it is not its category's own list:
    # "valves_specialties" (valves, unions and other in-line components; cleanouts, arresters,
    # trap primers, mixing valves, backflow preventers ...). None = its category.
    group: Optional[Literal["valves_specialties"]] = None
    # Fixture lines: "fixture" | "equipment" | "specialty" | "by_others" (a connection to
    # equipment furnished or installed by others).
    subcategory: Optional[Literal["fixture", "equipment", "specialty", "by_others"]] = None
    # Why the quantity is not confirmed yet ("no system", "no size", "height assumed" ...);
    # None = confirmed. The summary totals the two apart.
    needs_data: Optional[str] = None


class TakeoffSummary(BaseModel):
    total_pipe_ft: float = 0.0
    total_pipe_ft_with_waste: float = 0.0
    fittings: int = 0  # counted fittings and components (computed couplings not included)
    fixtures: int = 0
    couplings: int = 0  # computed couplings (item_type "coupling" lines with a basis)
    # valves and specialties (lines of group "valves_specialties"), counted within fittings / fixtures
    valves_specialties: int = 0
    # measured pipe whose lines need no more data, and the rest (no system, no size, assumed heights)
    confirmed_pipe_ft: float = 0.0
    needs_data_pipe_ft: float = 0.0
    needs_data_lines: int = 0  # lines of any category with ``needs_data``
    by_system_ft: dict[str, float] = Field(default_factory=dict)
    total_cost: Optional[float] = None
    # counted items the viewer still flags (the takeoff's "items still need review" warning and
    # the approval's open issues read this one number)
    items_to_review: int = 0


class Takeoff(BaseModel):
    project_id: str
    generated_at: datetime
    lines: list[TakeoffLine]
    summary: TakeoffSummary
    warnings: list[str] = Field(default_factory=list)  # e.g. "P1.0B has no scale — pipe lengths excluded"
    sheets_included: list[str] = Field(default_factory=list)
    approval: Optional[ApprovalInfo] = None  # current takeoff approval (None = not approved)
