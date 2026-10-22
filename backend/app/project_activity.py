"""A project's ``updated_at`` is its last activity, not just the last change to its own row.

The projects list sorts by it and the project header says "Updated 5 min ago", so every
change to the project's data moves it: an upload or analysis (documents, sheets, items),
an item edit, a scale, a sheet marked reviewed, an approval, a benchmark, a settings
change. One ``before_flush`` hook on the app's sessions does it, so no write path can
forget: it collects the projects behind the new, changed and deleted rows and stamps them.
Bulk SQL deletes do not pass through the flush, but every user action also records a
history event (``app.services.audit.record``), which does. Reads never flush a change,
so they never move it; a job's own progress rows do not count either (its results do).

The same hook remembers which projects a session changed (their data, or the project row
itself, such as its settings) and, once the transaction commits, tells the listener set with
:func:`set_commit_listener` (the takeoff cache rebuilds them in the background). A rollback
forgets them.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from itertools import chain
from typing import Any, Optional

from sqlalchemy import event, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import Fitting, Fixture, Job, Pipe, Project, Sheet, utcnow

log = logging.getLogger(__name__)

#: Rows that belong to a sheet rather than to the project directly.
_SHEET_ROWS = (Pipe, Fitting, Fixture)


def _project_ids(session: Session) -> set[str]:
    """Projects whose data this flush changes (not counting their own rows)."""
    ids: set[str] = set()
    sheet_ids: set[str] = set()
    for obj in chain(session.new, session.dirty, session.deleted):
        if isinstance(obj, (Project, Job)):
            continue  # the project row stamps itself (onupdate); job progress is not activity
        if obj in session.dirty and not session.is_modified(obj, include_collections=False):
            continue
        if isinstance(obj, _SHEET_ROWS):
            sid = getattr(obj, "sheet_id", None)
            if isinstance(sid, str):
                sheet_ids.add(sid)
            continue
        pid = getattr(obj, "project_id", None)
        if isinstance(pid, str):  # history events without a project (user administration) have none
            ids.add(pid)
    if sheet_ids:
        # sheets added in this same flush are not in the database yet
        for obj in session.new:
            if isinstance(obj, Sheet) and obj.id in sheet_ids:
                sheet_ids.discard(obj.id)
                if isinstance(obj.project_id, str):
                    ids.add(obj.project_id)
        if sheet_ids:
            with session.no_autoflush:
                ids.update(session.scalars(select(Sheet.project_id).where(Sheet.id.in_(sheet_ids))))
    # a project created or deleted in this flush needs no stamp
    ids.difference_update(o.id for o in chain(session.new, session.deleted) if isinstance(o, Project))
    return ids


#: ``session.info`` key: projects changed in the open transaction.
_CHANGED = "project_activity.changed"
_commit_listener: Optional[Callable[[set[str]], Any]] = None


def set_commit_listener(listener: Optional[Callable[[set[str]], Any]]) -> None:
    """Call ``listener(project_ids)`` after each commit that changed those projects (None: stop)."""
    global _commit_listener
    _commit_listener = listener


def _touch(session: Session, _flush_context: Any, _instances: Any) -> None:
    ids = _project_ids(session)
    changed = session.info.setdefault(_CHANGED, set())
    changed.update(ids)
    changed.update(o.id for o in session.dirty if isinstance(o, Project) and isinstance(o.id, str)
                   and session.is_modified(o, include_collections=False))
    if not ids:
        return
    now = utcnow()
    loaded = {o.id: o for o in session.identity_map.values() if isinstance(o, Project) and o.id in ids}
    for project in loaded.values():
        project.updated_at = now  # part of this flush
    rest = ids - loaded.keys()
    if rest:
        session.execute(
            update(Project).where(Project.id.in_(rest)).values(updated_at=now),
            execution_options={"synchronize_session": False},
        )


def _committed(session: Session) -> None:
    ids = session.info.pop(_CHANGED, None)
    listener = _commit_listener
    if ids and listener is not None:
        try:
            listener(set(ids))
        except Exception:  # noqa: BLE001 - a listener never fails the request that committed
            log.warning("project change listener failed", exc_info=True)


def _rolled_back(session: Session) -> None:
    session.info.pop(_CHANGED, None)


def install(factory: sessionmaker[Session]) -> None:
    """Stamp project activity on every flush of sessions made by ``factory`` and report the
    changed projects after each commit."""
    for name, fn in (("before_flush", _touch), ("after_commit", _committed), ("after_rollback", _rolled_back)):
        if not event.contains(factory, name, fn):
            event.listen(factory, name, fn)
