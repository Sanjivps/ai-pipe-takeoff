"""Project-level statistics (grouped queries — one round trip per table for any number of projects)."""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Document, Fitting, Fixture, Pipe, Sheet
from app.schemas import ProjectStats


def project_stats(session: Session, project_ids: Sequence[str]) -> dict[str, ProjectStats]:
    """Stats per project. ``total_pipe_ft`` counts measured pipe on *included* sheets."""
    stats = {pid: ProjectStats() for pid in project_ids}
    if not project_ids:
        return stats
    ids = list(project_ids)

    for pid, n in session.execute(
        select(Document.project_id, func.count(Document.id)).where(Document.project_id.in_(ids)).group_by(Document.project_id)
    ):
        stats[pid].documents = int(n)

    for pid, n, analyzed, reviewed in session.execute(
        select(
            Sheet.project_id,
            func.count(Sheet.id),
            func.sum(case((Sheet.status == "ready", 1), else_=0)),
            func.sum(case((Sheet.reviewed.is_(True), 1), else_=0)),
        )
        .where(Sheet.project_id.in_(ids))
        .group_by(Sheet.project_id)
    ):
        stats[pid].sheets = int(n)
        stats[pid].sheets_analyzed = int(analyzed or 0)
        stats[pid].sheets_reviewed = int(reviewed or 0)

    for pid, n, ft in session.execute(
        select(
            Sheet.project_id,
            func.count(Pipe.id),
            func.coalesce(func.sum(case((Sheet.included.is_(True), Pipe.length_ft), else_=0.0)), 0.0),
        )
        .join(Sheet, Pipe.sheet_id == Sheet.id)
        .where(Sheet.project_id.in_(ids))
        .group_by(Sheet.project_id)
    ):
        stats[pid].pipes = int(n)
        stats[pid].total_pipe_ft = round(float(ft or 0.0), 2)

    for model, attr in ((Fitting, "fittings"), (Fixture, "fixtures")):
        for pid, n in session.execute(
            select(Sheet.project_id, func.count(model.id))
            .join(Sheet, model.sheet_id == Sheet.id)
            .where(Sheet.project_id.in_(ids))
            .group_by(Sheet.project_id)
        ):
            setattr(stats[pid], attr, int(n))
    return stats
