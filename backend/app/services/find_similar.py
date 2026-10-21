"""Count-by-example: the estimator boxes one symbol, we find and count the rest.

Delegates matching to ``app.pipeline.fixtures.find_similar`` (vector signature match with
a raster template-match fallback, so it also works on image-only sheets) and turns the
matches into ``manual`` / ``edited`` fixture rows — the estimator initiated them.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

import numpy as np
from scipy.optimize import linear_sum_assignment

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import storage
from app.models import Fixture, Sheet
from app.pipeline import fixtures, pdf_extract
from app.pipeline.types import PageData
from app.schemas import FindSimilarRequest, FindSimilarResult, FixtureCreate
from app.services import audit, validation
from app.services.errors import InvalidInput
from app.services.geometry import bbox_iou, normalize_bbox
from app.services.items import create_fixture
from app.services.serializers import fixture_out

log = logging.getLogger(__name__)

#: A match overlapping an existing fixture of the same type this much is the same symbol.
OVERLAP_IOU = 0.3
#: A fixture counted at its tag stands for a symbol within this many times the tag box's
#: long side (the reach the tag detector uses to pair a tag with its symbol).
_TAG_REACH = 3.0
#: A tag box is at most this many times the area of its text (oval / box around the text).
_TAG_BOX_AREA = 6.0
#: Sheets never searched in project scope.
_SKIP_SHEET_TYPES = frozenset({"cover", "specs", "schedule", "legend"})
MAX_MATCHES_PER_SHEET = 2000


def _sheet_paths(sheet: Sheet) -> tuple[Path, Path]:
    doc_dir = storage.document_dir(sheet.project_id, sheet.document_id)
    return doc_dir, storage.resolve_inside(doc_dir, sheet.image_path)


def _load_page(sheet: Sheet) -> tuple[PageData, str]:
    doc_dir, image = _sheet_paths(sheet)
    return pdf_extract.load_page(str(doc_dir), sheet.page_index), str(image)


def _gap(a: Sequence[float], b: Sequence[float]) -> float:
    """Distance between two boxes (0 when they touch or overlap)."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _area(b: Sequence[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _counted_at_tag(fx: Fixture, page: Optional[PageData]) -> bool:
    """True when a detected fixture's box is its plan tag, not its symbol.

    The tag detector places a fixture on its tag when it cannot follow the leader to the
    symbol. Newer analyses record that (``meta.at_tag``); for older ones the box holds a
    text span equal to the tag and is not much bigger than it.
    """
    meta = fx.meta or {}
    if meta.get("at_tag"):
        return True
    if fx.source != "auto" or meta.get("detector") != "tag" or not fx.tag or page is None:
        return False
    tag = fx.tag.strip().upper()
    b = fx.bbox
    for t in page.texts:
        if t.text.strip().upper() != tag:
            continue
        cx, cy = (t.bbox[0] + t.bbox[2]) / 2, (t.bbox[1] + t.bbox[3]) / 2
        if b[0] <= cx <= b[2] and b[1] <= cy <= b[3] and _area(b) <= _TAG_BOX_AREA * max(_area(t.bbox), 1e-6):
            return True
    return False


def _create_matches(
    session: Session, sheet: Sheet, boxes: list, body: FindSimilarRequest, ftype: str, page: Optional[PageData]
) -> tuple[list[Fixture], int]:
    """Create a fixture for every match not already counted. Returns (created, already counted)."""
    rows = list(session.scalars(select(Fixture).where(Fixture.sheet_id == sheet.id, Fixture.type == ftype)))
    existing = [list(f.bbox) for f in rows]
    at_tag = [list(f.bbox) for f in rows if _counted_at_tag(f, page)]
    cand: list[list[float]] = []
    seen = 0
    for raw in boxes[:MAX_MATCHES_PER_SHEET]:
        try:
            b = validation.bbox(raw)
        except InvalidInput:
            continue
        if any(bbox_iou(b, e) >= OVERLAP_IOU for e in existing):
            seen += 1
            continue
        if any(bbox_iou(b, e) >= OVERLAP_IOU for e in cand):
            continue
        cand.append(list(b))
    # A fixture counted at its tag already stands for the nearest symbol: pair tags and
    # matches one-to-one within reach (optimal pairing; greedy mis-pairs dense rows).
    absorbed: set[int] = set()
    if cand and at_tag:
        big = 1e9
        cost = np.array([
            [g if (g := _gap(t, m)) <= _TAG_REACH * max(t[2] - t[0], t[3] - t[1]) else big for t in at_tag]
            for m in cand
        ])
        r, c = linear_sum_assignment(cost)
        absorbed = {int(i) for i, j in zip(r, c) if cost[i, j] < big}
    created = [
        create_fixture(session, sheet, FixtureCreate(bbox=tuple(b), type=ftype, tag=body.tag), record=False)
        for i, b in enumerate(cand) if i not in absorbed
    ]
    return created, seen + len(absorbed)


def find_similar(session: Session, sheet: Sheet, body: FindSimilarRequest) -> FindSimilarResult:
    ftype = validation.fixture_type(body.type)
    example = normalize_bbox(validation.bbox(body.bbox))
    if not 0.0 < body.threshold <= 1.0:
        raise InvalidInput("threshold must be in (0, 1]")
    try:
        page, image_path = _load_page(sheet)
    except (OSError, ValueError) as exc:
        raise InvalidInput(f"Sheet data is not available for matching: {exc}") from exc

    created: list[Fixture] = []
    matched_sheets = 0

    boxes = fixtures.find_similar(page, example, threshold=body.threshold, image_path=image_path)
    same, already = _create_matches(session, sheet, list(boxes or []), body, ftype, page)
    created += same
    matched_sheets += bool(same)

    if body.scope == "project":
        others = session.scalars(
            select(Sheet)
            .where(
                Sheet.project_id == sheet.project_id,
                Sheet.id != sheet.id,
                Sheet.included.is_(True),
                Sheet.status != "error",
            )
            .order_by(Sheet.document_id, Sheet.page_index)
        )
        for target in others:
            if target.sheet_type in _SKIP_SHEET_TYPES:
                continue
            try:
                target_page, target_image = _load_page(target)
                boxes = fixtures.find_similar(
                    page,
                    example,
                    threshold=body.threshold,
                    image_path=image_path,
                    target_page=target_page,
                    target_image_path=target_image,
                )
                found, seen = _create_matches(session, target, list(boxes or []), body, ftype, target_page)
            except Exception:  # one unreadable sheet must not sink the whole search
                log.warning("find-similar failed on sheet %s", target.id, exc_info=True)
                continue
            created += found
            already += seen
            matched_sheets += bool(found)

    _record(session, sheet, created, ftype, body)
    session.flush()
    return FindSimilarResult(
        created=[fixture_out(f) for f in created], matched_sheets=matched_sheets, already_counted=already
    )


def _record(session: Session, sheet: Sheet, created: list[Fixture], ftype: str, body: FindSimilarRequest) -> None:
    """One history event for the whole count-by-example (linked to every fixture it added)."""
    if not created:
        return
    sheets = list(dict.fromkeys(f.sheet_id for f in created))
    name = audit.fixture_type_name(ftype)
    tag = (created[0].tag or "").strip()
    what = f"{audit.plural(len(created), name, name + 's' if not name.endswith('s') else name)}" + (f" ({tag})" if tag else "")
    where = "" if sheets == [sheet.id] else f" across {audit.plural(len(sheets), 'sheet')}"
    audit.record(
        session,
        project_id=sheet.project_id,
        sheet=sheet,
        entity_type="fixture",
        entity_id=created[0].id if len(created) == 1 else None,
        action="find_similar",
        summary=f"Counted {what} by example{where}",
        after={"type": ftype, "tag": tag or None, "created": len(created), "sheets": len(sheets),
               "scope": body.scope, "example_bbox": list(body.bbox)},
        items=[("fixture", f.id, f.sheet_id) for f in created],
    )
