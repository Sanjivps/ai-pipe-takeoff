"""Project-level statistics (grouped queries — one round trip per table for any number of projects)."""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Document, Fitting, Fixture, Pipe, Sheet
from app.schemas import ProjectStats


def project_stats(session: Session, project_ids: Sequence[str]) -> dict[str, ProjectStats]:
    """Stats per project.

    ``total_pipe_ft`` is measured NEW pipe on *included* sheets (what the takeoff buys by
    default); ``existing_pipe_ft`` the measured existing "(E)" pipe on those sheets.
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

    for pid, n, new_ft, existing_ft in session.execute(
        select(
            Sheet.project_id,
            func.count(Pipe.id),
            func.coalesce(func.sum(case((included & Pipe.existing.is_(False), Pipe.length_ft), else_=0.0)), 0.0),
            func.coalesce(func.sum(case((included & Pipe.existing.is_(True), Pipe.length_ft), else_=0.0)), 0.0),
        )
        .join(Sheet, Pipe.sheet_id == Sheet.id)
        .where(Sheet.project_id.in_(ids))
        .group_by(Sheet.project_id)
    ):
        stats[pid].pipes = int(n)
        stats[pid].total_pipe_ft = round(float(new_ft or 0.0), 2)
        stats[pid].existing_pipe_ft = round(float(existing_ft or 0.0), 2)

    for model, attr in ((Fitting, "fittings"), (Fixture, "fixtures")):
        for pid, n in session.execute(
            select(Sheet.project_id, func.count(model.id))
            .join(Sheet, model.sheet_id == Sheet.id)
            .where(Sheet.project_id.in_(ids))
            .group_by(Sheet.project_id)
        ):
            setattr(stats[pid], attr, int(n))
    return stats
