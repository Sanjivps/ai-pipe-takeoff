"""Persist pipeline results (``SheetAnalysis``) into sheet / pipe / fitting / fixture rows.

Detector output is treated as untrusted: invalid geometry is dropped, unknown codes are
mapped to ``UNKNOWN`` / ``other``, sizes are snapped to nominal sizes. Problems are
reported back as warnings instead of exceptions.

Re-analysis with ``keep_reviewed`` keeps every item the estimator touched (manual,
verified or edited) and drops fresh detections that duplicate one of them.
"""
from __future__ import annotations

import dataclasses
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
from scipy.spatial import cKDTree
from shapely import STRtree
from shapely.geometry import LineString
from shapely.geometry import box as shapely_box
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app import systems
from app.models import Fitting, Fixture, Pipe, Sheet
from app.pipeline import scale_views
from app.pipeline.types import (
    DetectedFitting,
    DetectedFixture,
    DetectedPipe,
    PageData,
    ScaleInfo,
    SheetAnalysis,
    SheetMeta,
)
from app.services import fitting_sync, risers, validation
from app.services.geometry import all_finite, bbox_iou, normalize_bbox
from app.services.scales import ScaleResolver, coerce_scale, recompute_sheet_lengths

log = logging.getLogger(__name__)

REVIEWED_STATUSES = ("verified", "edited")
#: Sheet fields the estimator can edit; once edited, re-analysis leaves them alone.
USER_EDITABLE_SHEET_FIELDS = ("sheet_number", "title", "discipline", "sheet_type", "included")

_DUP_PIPE_TOL_PT = 3.0
_DUP_PIPE_COVERED = 0.85
_DUP_FITTING_TOL_PT = 4.0
_DUP_FIXTURE_IOU = 0.3


def as_dict(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return obj


def _clamp01(v: Any, default: float = 0.5) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if not math.isfinite(f) else min(1.0, max(0.0, f))


def _system_or_unknown(code: Optional[str]) -> str:
    c = (code or "").strip().upper()
    return c if c in systems.SYSTEMS else "UNKNOWN"


def _opt_int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


# ------------------------------------------------------------------------- sheets

def new_sheet_from_page(project_id: str, document_id: str, page: PageData) -> Sheet:
    """A ``pending`` sheet row for an extracted page (meta filled in later).

    A scanned page of a half-size format (11x17, 12x18 …) starts with a scale warning: its
    printed scale cannot be checked against dimension strings and is usually 2x too large.
    """
    warnings = [str(w) for w in (getattr(page, "warnings", None) or [])]
    scale = coerce_scale({})
    if page.is_raster:
        half = scale_views.scanned_half_size_warning(float(page.width), float(page.height))
        if half:
            scale = coerce_scale({"warning": half})
            warnings.append(half)
    return Sheet(
        project_id=project_id,
        document_id=document_id,
        page_index=int(page.index),
        width=float(page.width),
        height=float(page.height),
        rotation=int(page.rotation or 0),
        image_path=page.image,
        thumb_path=page.thumb,
        image_dpi=int(page.image_dpi),
        has_vector=bool(page.has_vector),
        is_raster=bool(page.is_raster),
        status="pending",
        included=True,
        reviewed=False,
        scale=scale,
        views=[],
        warnings=dedupe(warnings),
        style_stats=[],
        style_overrides={},
        meta={},
    )


def user_fields(sheet: Sheet) -> set[str]:
    return set((sheet.meta or {}).get("user_fields", []))


def mark_user_fields(sheet: Sheet, fields: Iterable[str]) -> None:
    meta = dict(sheet.meta or {})
    meta["user_fields"] = sorted(set(meta.get("user_fields", [])) | set(fields))
    sheet.meta = meta


def apply_meta(sheet: Sheet, meta: SheetMeta) -> None:
    """Copy detected sheet metadata onto the row, respecting estimator edits."""
    locked = user_fields(sheet)
    if "sheet_number" not in locked:
        sheet.sheet_number = (meta.sheet_number or None) and str(meta.sheet_number)[:50]
    if "title" not in locked:
        sheet.title = (meta.title or None) and str(meta.title)[:300]
    if "discipline" not in locked:
        sheet.discipline = meta.discipline if meta.discipline in validation.DISCIPLINES else "unknown"
    if "sheet_type" not in locked:
        sheet.sheet_type = meta.sheet_type if meta.sheet_type in validation.SHEET_TYPES else "other"
    if "included" not in locked:
        # a sheet stamped FOR REFERENCE ONLY / noted as by others is analysed but not counted
        sheet.included = bool(meta.analyze) and not getattr(meta, "reference", None)
    stored = dict(sheet.meta or {})
    stored["detected"] = as_dict(meta)
    sheet.meta = stored


def stored_meta(sheet: Sheet) -> SheetMeta:
    d = (sheet.meta or {}).get("detected") or {}
    try:
        return SheetMeta(**{k: v for k, v in d.items() if k in SheetMeta.__dataclass_fields__})
    except Exception:
        return SheetMeta()


def _views_json(views: Sequence[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for v in views or []:
        d = as_dict(v)
        if not isinstance(d, dict) or not isinstance(d.get("id"), int):
            continue
        bb = d.get("bbox")
        if not bb or len(bb) != 4 or not all_finite(bb):
            continue
        out.append(
            {
                "id": d["id"],
                "bbox": list(normalize_bbox(bb)),
                "title": d.get("title"),
                "number": d.get("number"),
                "kind": d.get("kind") if d.get("kind") in ("plan", "riser", "detail", "other") else "other",
                "scale": coerce_scale(as_dict(d.get("scale"))),
                "reference": d.get("reference") if isinstance(d.get("reference"), dict) else None,
            }
        )
    return out


def dedupe(seq: Iterable[str]) -> list[str]:
    """Unique strings in first-seen order. Wordings that differ only in the apostrophe
    (``'`` stored by older versions, ``’`` now) are one: the later text is kept."""
    at: dict[str, int] = {}
    out: list[str] = []
    for s in seq:
        if not s:
            continue
        key = s.replace("\u2019", "'")
        if key in at:
            out[at[key]] = s
        else:
            at[key] = len(out)
            out.append(s)
    return out


# -------------------------------------------------------------------------- items

def is_reviewed(item: Pipe | Fitting | Fixture) -> bool:
    return item.source == "manual" or item.status in REVIEWED_STATUSES


def _reviewed_clause(model: type[Pipe] | type[Fitting] | type[Fixture]):
    return or_(model.source == "manual", model.status.in_(REVIEWED_STATUSES))


def clear_items(session: Session, sheet_id: str, keep_reviewed: bool) -> None:
    for model in (Pipe, Fitting, Fixture):
        stmt = delete(model).where(model.sheet_id == sheet_id)
        if keep_reviewed:
            stmt = stmt.where(~_reviewed_clause(model))
        session.execute(stmt)


def pipe_row(sheet_id: str, d: DetectedPipe, resolver: ScaleResolver) -> Optional[Pipe]:
    pts = [(float(p[0]), float(p[1])) for p in (d.points or []) if len(p) == 2 and all_finite(p)]
    if len(pts) < 2:
        return None
    view_id = _opt_int(d.view_id)
    return Pipe(
        sheet_id=sheet_id,
        points=[list(p) for p in pts],
        system=_system_or_unknown(d.system),
        size_in=validation.snap_size_lenient(d.size_in),
        existing=bool(d.existing),
        view_id=view_id,
        style=(d.style or None) and str(d.style)[:300],
        confidence=_clamp01(d.confidence),
        source="auto",
        status="auto",
        notes=d.notes or None,
        length_ft=resolver.length_ft(pts, view_id),
        # + material label / schedule cross-check facts (app.pipeline.materials / schedule_check)
        meta={**(getattr(d, "meta", None) if isinstance(getattr(d, "meta", None), dict) else {}),
              "label_ids": list(d.label_ids or [])},
    )


def fitting_row(sheet_id: str, d: DetectedFitting) -> Optional[Fitting]:
    if not all_finite((d.x, d.y)) or d.type not in systems.FITTING_TYPES:
        return None
    angle = d.angle if isinstance(d.angle, (int, float)) and math.isfinite(d.angle) else None
    return Fitting(
        sheet_id=sheet_id,
        x=float(d.x),
        y=float(d.y),
        type=d.type,
        system=_system_or_unknown(d.system),
        size_in=validation.snap_size_lenient(d.size_in),
        size2_in=validation.snap_size_lenient(d.size2_in),
        angle=angle,
        existing=bool(getattr(d, "existing", False)),
        view_id=_opt_int(d.view_id),
        confidence=_clamp01(d.confidence),
        source=item_source(getattr(d, "meta", None)),
        status="auto",
        meta=_json_meta(getattr(d, "meta", None)),  # component tag / riser facts (app.pipeline.components, risers)
    )


#: Item source of a symbol-detector suggestion (``meta["suggestion"] == "detector"``, see
#: ``raster_extract.add_detected_symbols``): flagged for review and left out of the takeoff
#: until an estimator accepts it (status verified / edited).
DETECTOR_SOURCE = "detector"


def item_source(meta: Any) -> str:
    """``"detector"`` for a symbol-detector suggestion, else ``"auto"``."""
    return DETECTOR_SOURCE if isinstance(meta, dict) and meta.get("suggestion") == DETECTOR_SOURCE else "auto"


def _json_meta(meta: Any) -> dict[str, Any]:
    """A detector's ``meta`` dict as plain JSON values (numpy scalars and tuples converted)."""
    if not isinstance(meta, dict):
        return {}

    def plain(v: Any) -> Any:
        if isinstance(v, dict):
            return {str(k): plain(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [plain(x) for x in v]
        if isinstance(v, (np.floating, float)):
            f = float(v)
            return f if math.isfinite(f) else None
        if isinstance(v, np.integer):
            return int(v)
        return v if v is None or isinstance(v, (str, int, bool)) else str(v)

    return plain(meta)


def fixture_row(sheet_id: str, d: DetectedFixture) -> Optional[Fixture]:
    if not d.bbox or len(d.bbox) != 4 or not all_finite(d.bbox):
        return None
    sys_code = (d.system or "").upper()
    return Fixture(
        sheet_id=sheet_id,
        bbox=list(normalize_bbox(d.bbox)),
        type=d.type if d.type in systems.FIXTURE_TYPES else "other",
        tag=(d.tag or None) and str(d.tag)[:50],
        system=sys_code if sys_code in systems.SYSTEMS else None,
        view_id=_opt_int(d.view_id),
        confidence=_clamp01(d.confidence),
        source=item_source(getattr(d, "meta", None)),
        status="auto",
        # at_tag: the box is the tag, not the symbol (count-by-example must not count it twice)
        meta={**_json_meta(getattr(d, "meta", None)),  # e.g. an in-line cleanout's pipe size
              "detector": d.source, **({"at_tag": True} if getattr(d, "at_tag", False) else {})},
    )


class _KeptIndex:
    """Spatial indexes over the items kept on re-analysis, to drop duplicate detections.

    Every lookup is a tree query (STRtree / cKDTree), so re-analysing a sheet whose
    thousands of items were all verified stays fast.
    """

    def __init__(self, pipes: Sequence[Pipe], fittings: Sequence[Fitting], fixtures: Sequence[Fixture]) -> None:
        self._pipe_lines = [LineString(p.points) for p in pipes if p.points and len(p.points) >= 2]
        self._pipe_tree = STRtree(self._pipe_lines) if self._pipe_lines else None
        self._fitting_types = [f.type for f in fittings]
        self._fitting_tree = cKDTree(np.array([(f.x, f.y) for f in fittings], dtype=float)) if fittings else None
        self._fixtures = [(list(f.bbox), f.type) for f in fixtures if f.bbox and len(f.bbox) == 4]
        self._fixture_tree = STRtree([shapely_box(*b) for b, _ in self._fixtures]) if self._fixtures else None

    def pipe_duplicate(self, row: Pipe) -> bool:
        if self._pipe_tree is None:
            return False
        line = LineString(row.points)
        if line.length <= 0:
            return False
        for idx in self._pipe_tree.query(line, predicate="dwithin", distance=_DUP_PIPE_TOL_PT):
            covered = line.intersection(self._pipe_lines[int(idx)].buffer(_DUP_PIPE_TOL_PT)).length
            if covered >= _DUP_PIPE_COVERED * line.length:
                return True
        return False

    def fitting_duplicate(self, row: Fitting) -> bool:
        if self._fitting_tree is None:
            return False
        near = self._fitting_tree.query_ball_point((row.x, row.y), r=_DUP_FITTING_TOL_PT)
        return any(self._fitting_types[i] == row.type for i in near)

    def fixture_duplicate(self, row: Fixture) -> bool:
        if self._fixture_tree is None:
            return False
        for idx in self._fixture_tree.query(shapely_box(*row.bbox), predicate="intersects"):
            b, t = self._fixtures[int(idx)]
            if t == row.type and bbox_iou(b, row.bbox) >= _DUP_FIXTURE_IOU:
                return True
        return False


def _no_scale_warning() -> str:
    from app.pipeline.orchestrator import NO_SCALE_WARNING  # late: the orchestrator imports this module

    return NO_SCALE_WARNING


@dataclass
class PersistResult:
    pipes: int = 0
    fittings: int = 0
    fixtures: int = 0
    dropped: int = 0
    duplicates: int = 0


#: Two views are the same view across analyses when their boxes overlap this much.
_SAME_VIEW_IOU = 0.5


def _keep_calibrated_views(
    new_views: list[dict[str, Any]], old_views: list[dict[str, Any]], old_scale: dict[str, Any]
) -> list[dict[str, Any]]:
    """Carry the estimator's calibrated scales over to freshly detected views.

    A view calibrated on its own keeps its scale on the matching new view (same place on the
    sheet). A sheet calibrated before it had views (e.g. while still pending) applies to the
    new views with the same rule as a whole-sheet scale set (NTS views stay NTS).
    """
    calibrated = [
        v for v in old_views if coerce_scale(v.get("scale"))["source"] == "calibrated" and v.get("bbox")
    ]
    sheet_wide = old_scale["source"] == "calibrated" and not calibrated
    for v in new_views:
        match = max(calibrated, key=lambda o: bbox_iou(o["bbox"], v["bbox"]), default=None)
        if match is not None and bbox_iou(match["bbox"], v["bbox"]) >= _SAME_VIEW_IOU:
            v["scale"] = coerce_scale(match["scale"])
        elif sheet_wide and (old_scale["nts"] or not v["scale"]["nts"]):
            v["scale"] = dict(old_scale)
    return new_views


def apply_analysis(session: Session, sheet: Sheet, analysis: SheetAnalysis, *, keep_reviewed: bool = True) -> PersistResult:
    """Replace the sheet's automatic items with ``analysis`` (caller sets status & commits).

    A scale the estimator set (``source == "calibrated"``, sheet or view) survives, and
    every pipe on the sheet — kept reviewed / manual ones included — is measured with the
    final scale, so one sheet never mixes two scales.
    """
    apply_meta(sheet, analysis.meta)
    risers.store_levels(sheet, getattr(analysis, "levels", None))  # floor elevations printed on the sheet
    old_scale = coerce_scale(sheet.scale)
    old_views = [v for v in (sheet.views or []) if isinstance(v, dict)]
    scale = analysis.scale if analysis.scale is not None else ScaleInfo()
    sheet.views = _keep_calibrated_views(_views_json(analysis.views), old_views, old_scale)
    calibrated = old_scale["source"] == "calibrated"
    sheet.scale = old_scale if calibrated else coerce_scale(as_dict(scale))
    sheet.style_stats = [as_dict(s) for s in (analysis.style_stats or [])]

    clear_items(session, sheet.id, keep_reviewed)
    session.flush()
    kept = _KeptIndex(
        list(session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id))),
        list(session.scalars(select(Fitting).where(Fitting.sheet_id == sheet.id))),
        list(session.scalars(select(Fixture).where(Fixture.sheet_id == sheet.id))),
    )

    resolver = ScaleResolver.for_sheet(sheet)
    result = PersistResult()
    rows: list[Pipe | Fitting | Fixture] = []
    for builder, items, is_dup, attr in (
        (lambda d: pipe_row(sheet.id, d, resolver), analysis.pipes, kept.pipe_duplicate, "pipes"),
        (lambda d: fitting_row(sheet.id, d), analysis.fittings, kept.fitting_duplicate, "fittings"),
        (lambda d: fixture_row(sheet.id, d), analysis.fixtures, kept.fixture_duplicate, "fixtures"),
    ):
        for det in items or []:
            try:
                row = builder(det)
            except Exception:
                log.debug("Dropping malformed detection on sheet %s", sheet.id, exc_info=True)
                row = None
            if row is None:
                result.dropped += 1
                continue
            if is_dup(row):  # type: ignore[arg-type]
                result.duplicates += 1
                continue
            rows.append(row)
            setattr(result, attr, getattr(result, attr) + 1)
    session.add_all(rows)
    session.flush()
    recompute_sheet_lengths(session, sheet)  # kept and manual pipes measured at the final scale
    if keep_reviewed:
        # Fresh detections near an estimator-corrected pipe carry the detector's (stale) view of
        # it: re-derive those fittings from the kept pipes.
        kept_geoms = [p.points for p in session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id))
                      if is_reviewed(p)]
        fitting_sync.resync_fittings(session, sheet, kept_geoms)

    warnings = list(analysis.warnings or [])
    scale_warning = getattr(scale, "warning", None)
    if calibrated:
        # The estimator already set the scale: the detector's doubts about it no longer apply.
        warnings = [w for w in warnings if w != scale_warning]
    elif scale_warning:
        warnings.append(scale_warning)
    half = scale_views.scanned_half_size_warning(float(sheet.width or 0), float(sheet.height or 0)) \
        if sheet.is_raster else None
    if half and scale_warning and scale_warning != half and not calibrated:
        # The analysis's own scale warning (a half-size print's scale inferred or measured)
        # says the same, with the numbers: drop the generic one the scan started with.
        warnings = [w for w in warnings if w != half]
    if ScaleResolver.for_sheet(sheet).has_scale():
        warnings = [w for w in warnings if w != _no_scale_warning()]
    if result.dropped:
        n = result.dropped
        warnings.append(f"{n} detected {'item' if n == 1 else 'items'} could not be read and {'was' if n == 1 else 'were'} left out.")
    sheet.warnings = dedupe(str(w) for w in warnings)
    return result
