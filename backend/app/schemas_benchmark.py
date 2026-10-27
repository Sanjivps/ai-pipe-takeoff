"""API models for validation against a manual takeoff (``/api/.../benchmarks``).

A *benchmark* is an estimator-completed manual takeoff (.xlsx / .csv) uploaded to a project.
Its rows are read into :class:`ManualLine` objects (category, system, size, item type,
quantity in LF or EA) using a column mapping the estimator can correct, and compared with
the project's own takeoff (:class:`Comparison`).

Mirrored in ``frontend/src/features/compare/types.ts``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas_audit import ItemRef

#: What a spreadsheet column holds. ``length`` is always LF and ``count`` always EA;
#: ``quantity`` takes its unit from the Unit column (or the row's own text).
ColumnRole = Literal[
    "description", "size", "system", "material", "quantity", "length", "count", "unit", "category", "sheet", "tag",
    "notes",
]
LineCategory = Literal["pipe", "fitting", "valve", "fixture", "other"]
CompareCategory = Literal["pipe", "fitting", "valve", "fixture"]
#: match = within tolerance; over / under = ours is more / less than the manual takeoff;
#: missing = only in the manual takeoff; extra = only in ours (not in the manual takeoff).
RowStatus = Literal["match", "over", "under", "missing", "extra"]


# ------------------------------------------------------------------ mapping

class WorksheetMapping(BaseModel):
    """How one worksheet of the uploaded file is read."""

    name: str
    included: bool = True  # read this worksheet's rows
    header_row: Optional[int] = Field(default=None, ge=1)  # 1-based; None = no header row
    columns: dict[ColumnRole, int] = Field(default_factory=dict)  # role -> 0-based column index
    detected: bool = True  # False once the estimator edited it
    note: Optional[str] = None  # why it was guessed / left out, for the estimator


class WorksheetPreview(BaseModel):
    """The first rows of a worksheet as text, for checking the mapping."""

    name: str
    rows: list[list[str]]  # from row 1
    n_rows: int
    n_cols: int


# ------------------------------------------------------------------- lines

class ManualLine(BaseModel):
    """One row of the manual takeoff as it was read."""

    worksheet: str
    row: int  # 1-based row number in the worksheet
    text: str  # the description as written (or the row's cells joined)
    category: Optional[LineCategory] = None
    system: Optional[str] = None
    size_in: Optional[float] = None
    size2_in: Optional[float] = None
    size_label: Optional[str] = None
    item_type: Optional[str] = None  # fitting / fixture type code, "valve" for valves
    material: Optional[str] = None
    quantity: Optional[float] = None  # LF for pipe, EA otherwise
    unit: Optional[Literal["LF", "EA"]] = None
    existing: bool = False
    sheet_ref: Optional[str] = None  # sheet named on the row (traceability)
    tag: Optional[str] = None
    compared: bool = True
    reason_code: Optional[str] = None
    reason: Optional[str] = None  # why it is not compared (sentence)
    notes: list[str] = Field(default_factory=list)  # how it was read (assumptions)


class BenchmarkStats(BaseModel):
    rows_read: int = 0  # rows with any content below the header
    lines: int = 0  # rows that are takeoff lines (compared or not)
    compared: int = 0
    not_compared: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)  # compared lines per category
    not_compared_by_reason: dict[str, int] = Field(default_factory=dict)


# ----------------------------------------------------------------- settings

class BenchmarkSettings(BaseModel):
    """Tolerances for row statuses, and the proposed acceptance thresholds (to agree with the client)."""

    pipe_tolerance_pct: float = Field(default=5.0, ge=0, le=100)
    #: A pipe row also matches when it is off by no more than this many feet (whole-foot rounding).
    pipe_tolerance_lf: float = Field(default=1.0, ge=0, le=1000)
    fitting_tolerance_pct: float = Field(default=0.0, ge=0, le=100)
    valve_tolerance_pct: float = Field(default=0.0, ge=0, le=100)
    fixture_tolerance_pct: float = Field(default=0.0, ge=0, le=100)
    #: None = automatic: included when the manual takeoff lists existing (E) work.
    include_existing: Optional[bool] = None
    accept_total_lf_pct: float = Field(default=3.0, ge=0, le=100)
    accept_system_lf_pct: float = Field(default=5.0, ge=0, le=100)
    accept_size_lf_pct: float = Field(default=10.0, ge=0, le=100)
    #: Size rows shorter than this (in the manual takeoff) are left out of the size criterion.
    accept_size_min_lf: float = Field(default=10.0, ge=0, le=100000)
    accept_fitting_type_pct: float = Field(default=10.0, ge=0, le=100)
    accept_review_minutes_per_sheet: float = Field(default=15.0, ge=0, le=10000)


# --------------------------------------------------------------- benchmarks

class BenchmarkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    filename: str
    size_bytes: int = 0
    created_at: datetime
    updated_at: datetime
    stats: BenchmarkStats = Field(default_factory=BenchmarkStats)
    warnings: list[str] = Field(default_factory=list)


class BenchmarkDetail(BenchmarkOut):
    mapping: list[WorksheetMapping] = Field(default_factory=list)
    settings: BenchmarkSettings = Field(default_factory=BenchmarkSettings)
    lines: list[ManualLine] = Field(default_factory=list)
    previews: list[WorksheetPreview] = Field(default_factory=list)


class BenchmarkUpdate(BaseModel):
    """PATCH body: any field given replaces the stored one; a new mapping re-reads the file."""

    name: Optional[str] = Field(default=None, max_length=300)
    mapping: Optional[list[WorksheetMapping]] = None
    settings: Optional[BenchmarkSettings] = None
    #: True: forget edits and detect the columns again.
    redetect: bool = False


# --------------------------------------------------------------- comparison

class ManualRef(BaseModel):
    """A manual-takeoff row contributing to a comparison row."""

    worksheet: str
    row: int
    text: str
    quantity: float
    sheet_ref: Optional[str] = None


class ComparisonRow(BaseModel):
    key: str
    category: CompareCategory
    system: Optional[str] = None  # None: compared across systems (or a fixture)
    system_name: Optional[str] = None
    size_in: Optional[float] = None
    size_label: Optional[str] = None
    item_type: Optional[str] = None
    item_name: Optional[str] = None
    existing: bool = False
    label: str  # e.g. '2" Domestic Cold Water', '3/4" 90° Elbow', 'Water Closet'
    unit: Literal["LF", "EA"]
    ours: float
    theirs: float
    difference: float  # ours - theirs
    difference_pct: Optional[float] = None  # of theirs; None when theirs is 0
    status: RowStatus
    our_sheets: list[str] = Field(default_factory=list)  # sheets the takeoff quantity comes from
    our_by_sheet: dict[str, float] = Field(default_factory=dict)
    our_descriptions: list[str] = Field(default_factory=list)
    #: The drawing items behind our quantity (open them in the viewer: traceability).
    our_items: list[ItemRef] = Field(default_factory=list)
    manual_refs: list[ManualRef] = Field(default_factory=list)
    manual_materials: list[str] = Field(default_factory=list)
    our_material: Optional[str] = None


class ComparisonTotal(BaseModel):
    key: str  # system code, or category for category totals
    label: str
    unit: Literal["LF", "EA"]
    ours: float
    theirs: float
    difference: float
    difference_pct: Optional[float] = None
    status: RowStatus
    rows: int = 0
    rows_matched: int = 0


class SheetEffort(BaseModel):
    sheet_id: Optional[str] = None
    sheet: str  # label shown to the estimator
    additions: int = 0
    edits: int = 0
    deletions: int = 0
    verified: int = 0
    other: int = 0  # scale changes, re-analysis, sheet edits
    active_minutes: Optional[float] = None  # approx. review time from the history timestamps


class CorrectionEffort(BaseModel):
    """How much the estimator changed: from the change history when it exists, else from item status."""

    source: Literal["history", "items"]
    note: str
    sheets: list[SheetEffort] = Field(default_factory=list)
    additions: int = 0
    edits: int = 0
    deletions: Optional[int] = None  # unknown without the change history
    verified: int = 0
    active_minutes: Optional[float] = None
    events: int = 0


class AcceptanceCheck(BaseModel):
    id: str
    criterion: str  # what is measured
    threshold: str  # proposed threshold, to agree with the client
    method: str  # how it is measured
    measured: str  # the value on this project
    passed: Optional[bool] = None  # None: not measurable here (information only)


class Comparison(BaseModel):
    benchmark_id: str
    project_id: str
    generated_at: datetime
    settings: BenchmarkSettings
    include_existing: bool
    #: How fittings / valves are keyed: by system ("system") or across systems ("all")
    #: because the manual takeoff does not split them by system.
    granularity: dict[str, Literal["system", "all"]] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    rows: list[ComparisonRow] = Field(default_factory=list)
    systems: list[ComparisonTotal] = Field(default_factory=list)  # pipe LF per system
    categories: list[ComparisonTotal] = Field(default_factory=list)  # pipe LF, fittings, valves, fixtures
    status_counts: dict[str, int] = Field(default_factory=dict)
    #: Overlap of the two takeoffs: sum of min(ours, theirs) / sum of max(ours, theirs), in %.
    pipe_agreement_pct: Optional[float] = None
    count_agreement_pct: Optional[float] = None
    not_compared: list[ManualLine] = Field(default_factory=list)
    #: Takeoff quantities left out because the manual takeoff lists nothing to compare them with:
    #: vertical pipe read from riser diagrams (LF), their fittings and VTRs (EA), calculated couplings.
    left_out_vertical_ft: float = 0.0
    left_out_vertical_items: int = 0
    left_out_couplings: int = 0
    takeoff_warnings: list[str] = Field(default_factory=list)
    correction: Optional[CorrectionEffort] = None
    acceptance: list[AcceptanceCheck] = Field(default_factory=list)
