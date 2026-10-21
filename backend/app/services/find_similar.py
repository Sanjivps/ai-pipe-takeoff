"""Count-by-example: the estimator boxes one symbol, we find and count the rest.

Delegates matching to ``app.pipeline.fixtures.find_similar`` (vector signature match with
a raster template-match fallback, so it also works on image-only sheets) and turns the
matches into ``manual`` / ``edited`` fixture rows — the estimator initiated them.
"""
from __future__ import annotations

import importlib
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import storage
from app.models import Fixture, Sheet
from app.pipeline.types import PageData
from app.schemas import FindSimilarRequest, FindSimilarResult, FixtureCreate
from app.services import validation
from app.services.errors import InvalidInput, Unavailable
from app.services.geometry import bbox_iou, normalize_bbox
from app.services.items import create_fixture
from app.services.serializers import fixture_out

log = logging.getLogger(__name__)

#: A match overlapping an existing fixture of the same type this much is the same symbol.
OVERLAP_IOU = 0.3
#: Sheets never searched in project scope.
_SKIP_SHEET_TYPES = frozenset({"cover", "specs", "schedule", "legend"})
MAX_MATCHES_PER_SHEET = 2000


def _sheet_paths(sheet: Sheet) -> tuple[Path, Path]:
    doc_dir = storage.document_dir(sheet.project_id, sheet.document_id)
    return doc_dir, storage.resolve_inside(doc_dir, sheet.image_path)


def _load_page(sheet: Sheet) -> tuple[PageData, str]:
    pdf_extract = importlib.import_module("app.pipeline.pdf_extract")
    doc_dir, image = _sheet_paths(sheet)
    return pdf_extract.load_page(str(doc_dir), sheet.page_index), str(image)


def _create_matches(session: Session, sheet: Sheet, boxes: list, body: FindSimilarRequest, ftype: str) -> list[Fixture]:
    existing = [
        list(f.bbox) for f in session.scalars(select(Fixture).where(Fixture.sheet_id == sheet.id, Fixture.type == ftype))
    ]
    created: list[Fixture] = []
    for raw in boxes[:MAX_MATCHES_PER_SHEET]:
        try:
            b = validation.bbox(raw)
        except InvalidInput:
            continue
        if any(bbox_iou(b, e) >= OVERLAP_IOU for e in existing):
            continue
        fx = create_fixture(session, sheet, FixtureCreate(bbox=b, type=ftype, tag=body.tag))
        existing.append(list(b))
        created.append(fx)
    return created


def find_similar(session: Session, sheet: Sheet, body: FindSimilarRequest) -> FindSimilarResult:
    ftype = validation.fixture_type(body.type)
    example = normalize_bbox(validation.bbox(body.bbox))
    if not 0.0 < body.threshold <= 1.0:
        raise InvalidInput("threshold must be in (0, 1]")
    try:
        fixtures_mod = importlib.import_module("app.pipeline.fixtures")
        page, image_path = _load_page(sheet)
    except ImportError as exc:
        raise Unavailable("Symbol matching is not available on this server") from exc
    except (OSError, ValueError) as exc:
        raise InvalidInput(f"Sheet data is not available for matching: {exc}") from exc

    created: list[Fixture] = []
    matched_sheets = 0

    boxes = fixtures_mod.find_similar(page, example, threshold=body.threshold, image_path=image_path)
    same = _create_matches(session, sheet, list(boxes or []), body, ftype)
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
                boxes = fixtures_mod.find_similar(
                    page,
                    example,
                    threshold=body.threshold,
                    image_path=image_path,
                    target_page=target_page,
                    target_image_path=target_image,
                )
                found = _create_matches(session, target, list(boxes or []), body, ftype)
            except Exception:  # one unreadable sheet must not sink the whole search
                log.warning("find-similar failed on sheet %s", target.id, exc_info=True)
                continue
            created += found
            matched_sheets += bool(found)

    session.flush()
    return FindSimilarResult(created=[fixture_out(f) for f in created], matched_sheets=matched_sheets)
