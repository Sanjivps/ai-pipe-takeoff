"""Count-by-example: the estimator boxes one symbol, we find and count the rest.

Delegates matching to ``app.pipeline.fixtures.find_similar`` (vector signature match with
a raster template-match fallback, so it also works on image-only sheets) and turns the
matches into ``manual`` / ``edited`` fixture rows — the estimator initiated them.
"""
from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from scipy.optimize import linear_sum_assignment

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import db, jobs, storage
from app.jobs import ProgressFn
from app.models import Fixture, Job, Sheet
from app.pipeline import fixtures, pdf_extract
from app.pipeline.types import BBox, PageData
from app.schemas import FindSimilarRequest, FindSimilarResult, FixtureCreate
from app.services import audit, validation
from app.services.errors import Conflict, InvalidInput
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
#: Threads searching other sheets in project scope (matching is NumPy/OpenCV work that
#: releases the GIL). ``FIND_SIMILAR_WORKERS`` overrides it.
PROJECT_SEARCH_WORKERS = max(1, min(8, int(os.environ.get("FIND_SIMILAR_WORKERS") or 3)))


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


@dataclass(frozen=True)
class _Target:
    """What a worker thread needs to search one sheet (plain data, no ORM objects)."""

    sheet_id: str
    project_id: str
    document_id: str
    page_index: int
    image_path: str
    label: str


def _target(sheet: Sheet) -> _Target:
    return _Target(sheet.id, sheet.project_id, sheet.document_id, int(sheet.page_index or 0),
                   sheet.image_path or "", audit.sheet_label(sheet) or "sheet")


def _search(t: _Target, page: PageData, example: BBox, threshold: float, image_path: str):
    """Match the example on one other sheet (CPU only, safe in a worker thread)."""
    doc_dir = storage.document_dir(t.project_id, t.document_id)
    target_page = pdf_extract.load_page(str(doc_dir), t.page_index)
    target_image = str(storage.resolve_inside(doc_dir, t.image_path))
    boxes = fixtures.find_similar(page, example, threshold=threshold, image_path=image_path,
                                  target_page=target_page, target_image_path=target_image)
    return target_page, list(boxes or [])


def _prepare(sheet: Sheet, body: FindSimilarRequest) -> tuple[str, BBox, PageData, str]:
    """Validate a request and load the example's sheet (raises ``InvalidInput``)."""
    ftype = validation.fixture_type(body.type)
    example = normalize_bbox(validation.bbox(body.bbox))
    if not 0.0 < body.threshold <= 1.0:
        raise InvalidInput("threshold must be in (0, 1]")
    try:
        page, image_path = _load_page(sheet)
    except (OSError, ValueError) as exc:
        raise InvalidInput(f"Sheet data is not available for matching: {exc}") from exc
    return ftype, example, page, image_path


def _project_targets(session: Session, sheet: Sheet) -> list[Sheet]:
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
    return [t for t in others if t.sheet_type not in _SKIP_SHEET_TYPES]


def find_similar(
    session: Session, sheet: Sheet, body: FindSimilarRequest, progress: Optional[ProgressFn] = None
) -> FindSimilarResult:
    """Count-by-example on ``sheet`` (and, for ``scope="project"``, every other sheet).

    Matching runs first (read-only; other sheets on ``PROJECT_SEARCH_WORKERS`` threads),
    then every new fixture is written in one short transaction, so a background job never
    holds the database's write lock while it searches. ``progress(fraction, message)`` is
    called as sheets finish.
    """
    ftype, example, page, image_path = _prepare(sheet, body)
    report = progress or (lambda _f, _m=None: None)
    targets = _project_targets(session, sheet) if body.scope == "project" else []
    total = len(targets) + 1
    report(0.0, f"Searching {audit.sheet_label(sheet)}")

    same_boxes = list(fixtures.find_similar(page, example, threshold=body.threshold, image_path=image_path) or [])
    found: list[tuple[str, Optional[PageData], list]] = [(sheet.id, page, same_boxes)]
    report(1 / total * 0.95, f"Searched 1 of {total} sheets")

    if targets:
        plain = [_target(t) for t in targets]
        workers = max(1, min(PROJECT_SEARCH_WORKERS, len(plain)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="find-similar") as pool:
            futures = {pool.submit(_search, t, page, example, body.threshold, image_path): t for t in plain}
            results: dict[str, tuple[Optional[PageData], list]] = {}
            for done, fut in enumerate(as_completed(futures), start=2):
                t = futures[fut]
                try:
                    results[t.sheet_id] = fut.result()
                except Exception:  # one unreadable sheet must not sink the whole search
                    log.warning("find-similar failed on sheet %s", t.sheet_id, exc_info=True)
                report(done / total * 0.95, f"Searched {done} of {total} sheets ({t.label})")
        found += [(t.sheet_id, *results[t.sheet_id]) for t in plain if t.sheet_id in results]

    report(0.96, "Adding the matches")
    by_id = {sheet.id: sheet, **{t.id: t for t in targets}}
    created: list[Fixture] = []
    matched_sheets = 0
    already = 0
    for sheet_id, target_page, boxes in found:
        made, seen = _create_matches(session, by_id[sheet_id], boxes, body, ftype, target_page)
        created += made
        already += seen
        matched_sheets += bool(made)

    _record(session, sheet, created, ftype, body)
    session.flush()
    return FindSimilarResult(
        created=[fixture_out(f) for f in created], matched_sheets=matched_sheets, already_counted=already
    )


# --------------------------------------------------------------- background job

JOB_KIND = "find_similar"
BUSY_MESSAGE = "A count-by-example is already running on this project. Wait for it to finish."


def summarize(result: FindSimilarResult) -> str:
    """One line for the job's final message."""
    added = len(result.created)
    found = added + result.already_counted
    if found == 0:
        return "No matches found"
    where = f" on {audit.plural(result.matched_sheets, 'sheet')}" if result.matched_sheets > 1 else ""
    text = f"Found {audit.plural(found, 'match', 'matches')}{where}"
    if result.already_counted:
        text += f" ({result.already_counted} already counted)"
    return text


def start_job(session: Session, sheet: Sheet, body: FindSimilarRequest) -> Job:
    """Queue a count-by-example as a background job (for project scope: many sheets).

    The request is validated first (bad input is refused before anything is queued); one
    such job runs per project at a time. The new fixtures, the history event (attributed to
    the person who asked) and the result are written when it finishes; the result is read
    back with :func:`job_result`.
    """
    _prepare(sheet, body)
    busy = session.scalar(
        select(Job.id).where(Job.project_id == sheet.project_id, Job.kind == JOB_KIND,
                             Job.status.in_(jobs.ACTIVE_STATUSES)).limit(1)
    )
    if busy:
        raise Conflict(BUSY_MESSAGE)
    actor = audit.current_actor(session)
    job = jobs.create_job(
        session, JOB_KIND, sheet.project_id, sheet_id=sheet.id,  # type: ignore[arg-type]
        params={"request": body.model_dump(mode="json")}, message="Queued",
    )
    session.commit()
    jobs.submit(job.id, _worker(job.id, sheet.id, body, actor))
    log.info("find-similar job %s queued", job.id,
             extra={"job_id": job.id, "project_id": sheet.project_id, "scope": body.scope})
    return job


def _worker(job_id: str, sheet_id: str, body: FindSimilarRequest, actor: audit.Actor):
    def run(progress: ProgressFn) -> None:
        t0 = time.perf_counter()
        with db.session_scope() as s:
            audit.bind_actor(s, actor)
            sheet = s.get(Sheet, sheet_id)
            if sheet is None:
                raise RuntimeError("The sheet was deleted before the search started")
            result = find_similar(s, sheet, body, progress=progress)
            job = s.get(Job, job_id)
            if job is not None:
                job.params = {**(job.params or {}), "result": result.model_dump(mode="json")}
        # Through the progress writer: the runner flushes it last, so it is the final message.
        progress(1.0, summarize(result))
        log.info("find-similar job %s done in %.1fs: %d created", job_id, time.perf_counter() - t0,
                 len(result.created), extra={"job_id": job_id, "duration_s": round(time.perf_counter() - t0, 3)})

    return run


def job_result(job: Job) -> Optional[FindSimilarResult]:
    """The finished job's result (``None`` while it runs or when it failed)."""
    if job.kind != JOB_KIND or job.status != "done":
        return None
    raw = (job.params or {}).get("result")
    if not isinstance(raw, dict):
        return None
    try:
        return FindSimilarResult.model_validate(raw)
    except Exception:
        log.warning("Stored find-similar result of job %s is unreadable", job.id, exc_info=True)
        return None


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
