"""Project-level statistics (grouped queries — one round trip per table for any number of projects)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Document, Fitting, Fixture, Job, Pipe, Project, Sheet
from app.schemas import ProjectStats, is_stop_message
from app.schemas_views import uncounted_pipe_view_ids


# ------------------------------------------------------------------ pipe footage

@dataclass
class PipeFootage:
    """Measured pipe on one sheet, split by the takeoff's counting rule."""

    new_ft: float = 0.0  # new pipe the takeoff counts
    existing_ft: float = 0.0  # existing "(E)" pipe the takeoff counts when existing is included
    reference_ft: float = 0.0  # new auto pipe in reference-only / riser / detail views: not counted here


def uncounted_views(session: Session, sheet_ids: Iterable[str]) -> dict[str, frozenset[int]]:
    """Sheet id -> view ids whose auto-detected pipe the takeoff skips
    (:func:`app.schemas_views.uncounted_pipe_view_ids`, against the project's included sheets)."""
    ids = list(sheet_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(Sheet.id, Sheet.project_id, Sheet.sheet_number, Sheet.views).where(Sheet.id.in_(ids))
    ).all()
    numbers: dict[str, list[str]] = defaultdict(list)
    for pid, number in session.execute(
        select(Sheet.project_id, Sheet.sheet_number).where(
            Sheet.project_id.in_({r.project_id for r in rows}), Sheet.included.is_(True), Sheet.sheet_number.is_not(None)
        )
    ):
        numbers[pid].append(number)
    return {r.id: uncounted_pipe_view_ids(r.views or [], r.sheet_number, numbers[r.project_id]) for r in rows}


def split_pipe(footage: PipeFootage, skip: frozenset[int], view_id: Optional[int], source: Any,
               existing: Any, length_ft: Optional[float]) -> None:
    """Add one pipe row to ``footage`` (same rule as ``_Context.in_repeat_view`` in the takeoff)."""
    length = float(length_ft or 0.0)
    if source != "manual" and view_id is not None and view_id in skip:
        if not existing:
            footage.reference_ft += length
    elif existing:
        footage.existing_ft += length
    else:
        footage.new_ft += length


def pipe_footage(session: Session, sheet_ids: Iterable[str]) -> dict[str, PipeFootage]:
    """Sheet id -> :class:`PipeFootage` (one pass over the pipe rows; no N+1)."""
    ids = list(sheet_ids)
    out = {sid: PipeFootage() for sid in ids}
    if not ids:
        return out
    skip = uncounted_views(session, ids)
    for sid, view_id, source, existing, length_ft in session.execute(
        select(Pipe.sheet_id, Pipe.view_id, Pipe.source, Pipe.existing, Pipe.length_ft).where(Pipe.sheet_id.in_(ids))
    ):
        split_pipe(out[sid], skip.get(sid, frozenset()), view_id, source, existing, length_ft)
    return out


# ------------------------------------------------------------------ project stats


def project_stats(session: Session, project_ids: Sequence[str],
                  facts: Optional[Mapping[str, Any]] = None) -> dict[str, ProjectStats]:
    """Stats per project.

    ``total_pipe_ft`` is the measured NEW plan pipe on *included* sheets that the takeoff
    counts: auto-detected pipe in reference-only views (an enlarged-plan callout whose
    enlarged plan is in the takeoff, a repeated partial plan) and in riser diagrams / details
    is left out, as in the takeoff, and reported in ``reference_pipe_ft``. It does not include
    the vertical riser pipe the takeoff works out from riser marks, so the takeoff's measured
    total can be higher by that LF. ``existing_pipe_ft`` is the counted existing "(E)" pipe on
    those sheets.
    ``measured_pipe_ft`` is the default takeoff's measured pipe (``summary.total_pipe_ft``:
    plan + vertical, existing work as the project's setting says) and ``vertical_pipe_ft``
    its vertical riser part, and ``items_to_review`` its count of counted items the viewer
    still flags; all three come from the takeoff itself (cached per project data
    version, :func:`app.services.approval.takeoff_totals`; ``facts`` passes them in when
    the caller already has them). ``analyzing`` is true while an
    analysis job of the project is queued or running.
    ``sheets_included`` counts the sheets in the takeoff and ``sheets_included_reviewed``
    those of them marked reviewed (the review progress); ``sheets_reviewed`` counts every
    reviewed sheet, included or not.
    """
    stats = {pid: ProjectStats() for pid in project_ids}
    if not project_ids:
        return stats
    ids = list(project_ids)

    for pid, n in session.execute(
        select(Document.project_id, func.count(Document.id)).where(Document.project_id.in_(ids)).group_by(Document.project_id)
    ):
        stats[pid].documents = int(n)

    included = Sheet.included.is_(True)
    reviewed = Sheet.reviewed.is_(True)
    for pid, n, analyzed, n_reviewed, n_included, included_reviewed in session.execute(
        select(
            Sheet.project_id,
            func.count(Sheet.id),
            func.sum(case((Sheet.status == "ready", 1), else_=0)),
            func.sum(case((reviewed, 1), else_=0)),
            func.sum(case((included, 1), else_=0)),
            func.sum(case((included & reviewed, 1), else_=0)),
        )
        .where(Sheet.project_id.in_(ids))
        .group_by(Sheet.project_id)
    ):
        stats[pid].sheets = int(n)
        stats[pid].sheets_analyzed = int(analyzed or 0)
        stats[pid].sheets_reviewed = int(n_reviewed or 0)
        stats[pid].sheets_included = int(n_included or 0)
        stats[pid].sheets_included_reviewed = int(included_reviewed or 0)

    for pid, n in session.execute(
        select(Sheet.project_id, func.count(Pipe.id))
        .join(Sheet, Pipe.sheet_id == Sheet.id)
        .where(Sheet.project_id.in_(ids))
        .group_by(Sheet.project_id)
    ):
        stats[pid].pipes = int(n)
    owners = dict(session.execute(select(Sheet.id, Sheet.project_id).where(Sheet.project_id.in_(ids), included)).all())
    totals = {pid: PipeFootage() for pid in ids}
    for sid, footage in pipe_footage(session, owners).items():
        t = totals[owners[sid]]
        t.new_ft += footage.new_ft
        t.existing_ft += footage.existing_ft
        t.reference_ft += footage.reference_ft
    for pid, t in totals.items():
        stats[pid].total_pipe_ft = round(t.new_ft, 2)
        stats[pid].existing_pipe_ft = round(t.existing_ft, 2)
        stats[pid].reference_pipe_ft = round(t.reference_ft, 2)

    for model, attr in ((Fitting, "fittings"), (Fixture, "fixtures")):
        for pid, n in session.execute(
            select(Sheet.project_id, func.count(model.id))
            .join(Sheet, model.sheet_id == Sheet.id)
            .where(Sheet.project_id.in_(ids))
            .group_by(Sheet.project_id)
        ):
            setattr(stats[pid], attr, int(n))

    for pid in session.scalars(
        select(Job.project_id).where(Job.project_id.in_(ids), Job.status.in_(("queued", "running"))).distinct()
    ):
        stats[pid].analyzing = True

    for pid, error in session.execute(
        select(Document.project_id, Document.error).where(Document.project_id.in_(ids), Document.status == "error")
    ):
        if is_stop_message(error):
            stats[pid].documents_stopped += 1
        else:
            stats[pid].documents_failed += 1
    # sheets that could not be read (a set someone stopped leaves its unread sheets "error" too:
    # those are not failures)
    for pid, doc_status, doc_error, n in session.execute(
        select(Sheet.project_id, Document.status, Document.error, func.count(Sheet.id))
        .join(Document, Sheet.document_id == Document.id)
        .where(Sheet.project_id.in_(ids), Sheet.status == "error")
        .group_by(Sheet.project_id, Document.id, Document.status, Document.error)
    ):
        if not (doc_status == "error" and is_stop_message(doc_error)):
            stats[pid].sheets_failed += int(n)

    if facts is None:
        from app.services import approval  # approval -> takeoff service -> serializers -> this module

        facts = approval.takeoff_totals(session, list(session.scalars(select(Project).where(Project.id.in_(ids)))))
    for pid, f in facts.items():
        if pid in stats:
            stats[pid].measured_pipe_ft = f.measured_pipe_ft
            stats[pid].vertical_pipe_ft = f.vertical_pipe_ft
            stats[pid].items_to_review = f.items_to_review
    return stats
