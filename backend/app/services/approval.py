"""Takeoff approval: an estimator signs off the current quantities.

An approval stores who approved, when, an optional note and a fingerprint (SHA-256) of the
takeoff's lines and quantities at that moment. Any later change that alters the takeoff (an
item edit, a scale, a sheet included or excluded, the waste factor, a re-analysis ...)
changes the fingerprint, so the approval is reported ``stale`` ("changed since approval")
until someone approves again. Changes that leave every quantity as it was (verifying an
item, marking a sheet reviewed, renaming the project) keep the approval valid.

The fingerprint covers the project's default takeoff (every sheet, the project's
"include existing work" setting) and never the item ids, so a re-analysis that finds the
same quantities keeps the approval. The approved rows are kept too, so LF that moves only by
rounding noise (under :data:`LF_TOLERANCE`, e.g. a re-measure of kept pipes) is not a change. Approvals are never deleted: withdrawing one marks it
withdrawn, and both are in the history.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Job, Project, Sheet, new_id, utcnow
from app.models_audit import AuditEvent, TakeoffApproval
from app.schemas import Takeoff
from app.schemas_audit import ApprovalInfo, ApproveResult
from app.services import audit, project_settings, validation
from app.services import takeoff as takeoff_service
from app.services.takeoff import ProjectItems
from app.takeoff import compute

#: Roles allowed to approve when accounts are in use.
APPROVER_ROLES = frozenset({"admin", "estimator"})
MAX_NOTE = 2000


#: Line quantities in LF closer than this to the approved ones are rounding noise (the UI
#: shows 0.1 LF): a re-measure that moves a total from 88.25 to 88.26 LF keeps the approval.
LF_TOLERANCE = 0.05


def takeoff_rows(t: Takeoff) -> list[list[Any]]:
    """The approval fingerprint's rows: one per line, quantities rounded, sorted."""
    rows = []
    for line in t.lines:
        rows.append([
            line.category,
            line.system,
            line.item_type,
            line.size_label,
            line.size2_label,
            line.material,
            bool(line.existing),
            line.tag,
            line.unit,
            round(float(line.quantity), 2),
            round(float(line.quantity_with_waste), 2),
            line.sticks,
            sorted((k, round(float(v), 2)) for k, v in line.by_sheet.items()),
        ])
    rows.sort(key=lambda r: json.dumps(r, sort_keys=True, default=str))
    return rows


def takeoff_hash(t: Takeoff) -> str:
    """Deterministic fingerprint of a takeoff's lines and quantities (order-independent)."""
    payload = json.dumps(takeoff_rows(t), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _same_quantities(approved: Any, rows: list[list[Any]]) -> bool:
    """Same lines with LF quantities within :data:`LF_TOLERANCE` (counts exact; a stick count
    may move by one with its LF)."""
    if not isinstance(approved, list) or len(approved) != len(rows):
        return False
    try:
        old = sorted(approved, key=lambda r: json.dumps(r[:9], sort_keys=True, default=str))
        new = sorted(json.loads(json.dumps(rows, default=str)), key=lambda r: json.dumps(r[:9], sort_keys=True))
        for a, b in zip(old, new):
            if a[:9] != b[:9]:
                return False
            if a[8] != "LF":
                if a[9:] != b[9:]:
                    return False
                continue
            if abs(a[9] - b[9]) > LF_TOLERANCE or abs(a[10] - b[10]) > LF_TOLERANCE:
                return False
            if (a[11] is None) != (b[11] is None) or (a[11] is not None and abs(a[11] - b[11]) > 1):
                return False
            sa, sb = dict(a[12]), dict(b[12])
            if sa.keys() != sb.keys() or any(abs(sa[k] - sb[k]) > LF_TOLERANCE for k in sa):
                return False
        return True
    except (TypeError, ValueError, KeyError, IndexError):
        return False


def effective_hash(session: Session, project: Project, t: Takeoff) -> str:
    """The fingerprint to compare with the approval in force: the approved one when ``t``
    has the approved quantities up to rounding noise (a re-analysis that re-measures kept
    pipes 0.01 LF differently is not a change), else ``t``'s own."""
    digest = takeoff_hash(t)
    row = current(session, project.id)
    if row is not None and digest != row.takeoff_hash and isinstance(row.totals, dict) \
            and _same_quantities(row.totals.get("rows"), takeoff_rows(t)):
        return row.takeoff_hash
    return digest


def current(session: Session, project_id: str) -> Optional[TakeoffApproval]:
    """The approval in force (newest, not withdrawn), if any."""
    return session.scalar(
        select(TakeoffApproval)
        .where(TakeoffApproval.project_id == project_id, TakeoffApproval.withdrawn_at.is_(None))
        .order_by(TakeoffApproval.approved_at.desc(), TakeoffApproval.id.desc())
        .limit(1)
    )


def default_takeoff(session: Session, project: Project) -> tuple[Takeoff, ProjectItems]:
    """The takeoff an approval covers: every sheet, the project's own settings."""
    return takeoff_service.build(session, project, None, None)


def counted_items(session: Session, project: Project, sheet_ids: Sequence[str]) -> tuple[float, int, int]:
    """(measured pipe LF, fittings, fixtures) the project's default takeoff counts on these
    sheets: the project header's figures when the sheets are the whole project (job messages
    and the Activity entry of an analysis say these, not the raw detections)."""
    takeoff, items = default_takeoff(session, project)
    labels = compute.sheet_labels([sh for sh in items.sheets if sh.included], items.filenames)
    return compute.counted_on_sheets(takeoff, {labels[i] for i in sheet_ids if i in labels})


def _open_count(row: TakeoffApproval, key: str) -> int:
    totals = row.totals if isinstance(row.totals, dict) else {}
    try:
        return max(0, int(totals.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def _info(row: TakeoffApproval, current_hash: str) -> ApprovalInfo:
    return ApprovalInfo(
        approved=True,
        stale=current_hash != row.takeoff_hash,
        approved_by=row.approved_by_name,
        approved_at=row.approved_at,
        note=row.note,
        takeoff_hash=row.takeoff_hash,
        open_sheets=_open_count(row, "open_sheets"),
        open_items=_open_count(row, "open_items"),
    )


# ------------------------------------------------------------- default-takeoff cache
#
# Telling "approved" from "changed since approval" needs the hash of the project's current
# takeoff, and the project list and header show the takeoff's measured pipe (plan + vertical):
# both need a full takeoff build per project, which the project list paid for every project
# on every load. One build per project gives both, and the result is cached per project,
# keyed on what any quantity change also changes: the newest history event (every edit,
# scale, sheet include/exclude, settings change, upload and re-analysis records one), the
# newest sheet update, the newest finished job, the project row and its settings. Entries
# also expire after ``_HASH_TTL_S`` as a backstop for a change that records none of these.

_HASH_TTL_S = 300.0
_HASH_CACHE_MAX = 1024


@dataclass(frozen=True)
class TakeoffFacts:
    """What the project list needs from the default takeoff."""

    digest: str  # :func:`effective_hash` of the default takeoff
    measured_pipe_ft: float  # summary.total_pipe_ft: plan + vertical pipe the takeoff counts
    vertical_pipe_ft: float  # the vertical (riser) part of it
    items_to_review: int = 0  # summary.items_to_review: counted items the viewer still flags


_hash_cache: "OrderedDict[str, tuple[tuple, float, TakeoffFacts]]" = OrderedDict()
_hash_lock = threading.Lock()


def vertical_pipe_ft(t: Takeoff) -> float:
    """The vertical riser pipe the takeoff counts (its ``item_type="riser"`` pipe lines)."""
    return round(sum(line.quantity for line in t.lines if line.category == "pipe" and line.item_type == "riser"), 2)


def _facts(session: Session, project: Project, t: Takeoff, digest: Optional[str] = None) -> TakeoffFacts:
    return TakeoffFacts(
        digest=digest if digest is not None else effective_hash(session, project, t),
        measured_pipe_ft=round(t.summary.total_pipe_ft, 2),
        vertical_pipe_ft=vertical_pipe_ft(t),
        items_to_review=int(t.summary.items_to_review or 0),
    )


def _version_keys(session: Session, projects: list[Project]) -> dict[str, tuple]:
    """A cheap fingerprint of each project's data version (three grouped queries in all)."""
    ids = [p.id for p in projects]
    if not ids:
        return {}
    audit_max = dict(session.execute(
        select(AuditEvent.project_id, func.max(AuditEvent.id))
        .where(AuditEvent.project_id.in_(ids)).group_by(AuditEvent.project_id)
    ).all())
    sheet_max = {
        pid: (latest, n) for pid, latest, n in session.execute(
            select(Sheet.project_id, func.max(Sheet.updated_at), func.count(Sheet.id))
            .where(Sheet.project_id.in_(ids)).group_by(Sheet.project_id)
        ).all()
    }
    job_max = dict(session.execute(
        select(Job.project_id, func.max(Job.finished_at))
        .where(Job.project_id.in_(ids)).group_by(Job.project_id)
    ).all())
    url = str(session.get_bind().url)
    out: dict[str, tuple] = {}
    for p in projects:
        settings = json.dumps(p.settings or {}, sort_keys=True, default=str)
        out[p.id] = (url, audit_max.get(p.id), str(sheet_max.get(p.id)), str(job_max.get(p.id)),
                     str(p.updated_at), settings)
    return out


def _cached(project_id: str, key: tuple) -> Optional[TakeoffFacts]:
    with _hash_lock:
        hit = _hash_cache.get(project_id)
        if hit is None:
            return None
        hit_key, stored_at, facts = hit
        if hit_key != key or time.monotonic() - stored_at > _HASH_TTL_S:
            _hash_cache.pop(project_id, None)
            return None
        _hash_cache.move_to_end(project_id)
        return facts


def _store(project_id: str, key: tuple, facts: TakeoffFacts) -> None:
    with _hash_lock:
        _hash_cache[project_id] = (key, time.monotonic(), facts)
        _hash_cache.move_to_end(project_id)
        while len(_hash_cache) > _HASH_CACHE_MAX:
            _hash_cache.popitem(last=False)


def clear_cache() -> None:
    """Forget every cached takeoff result (tests; never needed for correctness)."""
    with _hash_lock:
        _hash_cache.clear()


def cache_stats() -> dict[str, Any]:
    with _hash_lock:
        return {"entries": len(_hash_cache), "ttl_s": _HASH_TTL_S}


def _current_facts(session: Session, project: Project, key: Optional[tuple]) -> TakeoffFacts:
    if key is not None and (facts := _cached(project.id, key)) is not None:
        return facts
    facts = _facts(session, project, default_takeoff(session, project)[0])
    if key is not None:
        _store(project.id, key, facts)
    return facts


def info(session: Session, project: Project, *, current_hash: Optional[str] = None,
         takeoff: Optional[Takeoff] = None, facts: Optional[TakeoffFacts] = None) -> Optional[ApprovalInfo]:
    """The project's approval status, or ``None`` when the takeoff is not approved.

    ``current_hash`` (the hash of the default takeoff) saves rebuilding it when the caller
    already has it; with ``takeoff`` (that default takeoff) it also refreshes the cache.
    Otherwise ``facts`` (from :func:`takeoff_totals` in the same request), else the cached
    hash is used while the project's data version is unchanged.
    """
    row = current(session, project.id)
    if row is not None and current_hash is None and facts is not None:
        return _info(row, facts.digest)
    key = _version_keys(session, [project]).get(project.id)
    if current_hash is not None and takeoff is not None and key is not None:
        _store(project.id, key, _facts(session, project, takeoff, current_hash))
    if row is None:
        return None
    if current_hash is None:
        current_hash = _current_facts(session, project, key).digest
    return _info(row, current_hash)


def takeoff_totals(session: Session, projects: list[Project]) -> dict[str, TakeoffFacts]:
    """Measured and vertical pipe of each project's default takeoff (cached as above; a
    project without sheets has none and costs nothing)."""
    if not projects:
        return {}
    with_sheets = set(session.scalars(
        select(Sheet.project_id).where(Sheet.project_id.in_([p.id for p in projects])).distinct()
    ))
    todo = [p for p in projects if p.id in with_sheets]
    keys = _version_keys(session, todo)
    return {p.id: _current_facts(session, p, keys.get(p.id)) for p in todo}


def is_default_request(include_existing: Optional[bool], sheet_ids: Optional[list[str]], project: Project) -> bool:
    """True when a takeoff request asks for exactly the takeoff an approval covers."""
    if sheet_ids is not None:
        return False
    if include_existing is None:
        return True
    return bool(include_existing) == project_settings.load(project).include_existing


def open_issues(items: ProjectItems, takeoff: Takeoff) -> list[str]:
    """What the estimator has not checked yet (approval is allowed, but says so).

    The counts are the takeoff's own (``takeoff`` built from ``items``): the sheets in the
    takeoff not marked reviewed, and ``summary.items_to_review``, the counted items the viewer
    still flags. The Approve dialog and "Before you export" read the same takeoff, so the
    numbers agree (suggestions, repeat / reference views and excluded existing work are not
    counted items)."""
    included = {s.id: s for s in items.sheets if s.included}
    labels = compute.sheet_labels(list(included.values()), items.filenames)
    out: list[str] = []
    # Every sheet in the takeoff, as the project's "Sheets reviewed" and the takeoff warning count.
    unreviewed = [labels[s.id] for s in items.sheets if s.id in included and not s.reviewed]
    if unreviewed:
        n = len(unreviewed)
        shown = ", ".join(unreviewed[:6]) + (f" and {n - 6} more" if n > 6 else "")
        out.append(
            f"{audit.plural(n, 'sheet')} in the takeoff {'is' if n == 1 else 'are'} not marked reviewed ({shown})."
        )
    flagged = int(takeoff.summary.items_to_review or 0)
    if flagged:
        out.append(f"{audit.plural(flagged, 'item')} still {'needs' if flagged == 1 else 'need'} review.")
    return out


def approve(session: Session, project: Project, note: Optional[str]) -> ApproveResult:
    """Approve the current takeoff (replaces any earlier approval)."""
    actor = audit.current_actor(session)
    takeoff, items = default_takeoff(session, project)
    digest = takeoff_hash(takeoff)
    clean_note = validation.clean_text(note or "").strip()[:MAX_NOTE] or None
    previous = current(session, project.id)
    now = utcnow()
    if previous is not None:
        previous.withdrawn_at = now
        previous.withdrawn_by_name = actor.name
    totals = {
        "pipe_ft": takeoff.summary.total_pipe_ft,
        "fittings": takeoff.summary.fittings,
        "fixtures": takeoff.summary.fixtures,
        "lines": len(takeoff.lines),
    }
    # Review work still open, kept with the approval for the export stamp ("open at approval").
    open_sheets = sum(1 for s in items.sheets if s.included and not s.reviewed)
    open_items = int(takeoff.summary.items_to_review or 0)
    row = TakeoffApproval(
        id=new_id(),
        project_id=project.id,
        approved_by_id=actor.id,
        approved_by_name=actor.name,
        approved_at=now,
        note=clean_note,
        takeoff_hash=digest,
        # rows: see effective_hash
        totals={**totals, "rows": takeoff_rows(takeoff), "open_sheets": open_sheets, "open_items": open_items},
    )
    session.add(row)
    warnings = open_issues(items, takeoff)
    summary = "Approved the takeoff" if previous is None else "Approved the takeoff again"
    summary += (
        f" ({round(takeoff.summary.total_pipe_ft):,} LF of pipe, {audit.plural(takeoff.summary.fittings, 'fitting')}, "
        f"{audit.plural(takeoff.summary.fixtures, 'fixture')})"
    )
    if warnings:
        summary += f" with {_open_work_text(open_items, open_sheets) or 'open review items'}"
    audit.record(
        session, project_id=project.id, entity_type="approval", entity_id=row.id, action="approve",
        summary=summary,
        before={"takeoff_hash": previous.takeoff_hash} if previous is not None else None,
        after={"takeoff_hash": digest, "note": clean_note, **totals, "open_issues": warnings},
    )
    return ApproveResult(approval=_info(row, digest), warnings=warnings)


def _open_work_text(open_items: int, open_sheets: int) -> str:
    """"38 items still needing review and 3 sheets not reviewed" (Activity)."""
    parts = []
    if open_items:
        parts.append(f"{audit.plural(open_items, 'item')} still needing review")
    if open_sheets:
        parts.append(f"{audit.plural(open_sheets, 'sheet')} not reviewed")
    return " and ".join(parts)


def withdraw(session: Session, project: Project) -> bool:
    """Withdraw the current approval. Returns False when there was none."""
    row = current(session, project.id)
    if row is None:
        return False
    actor = audit.current_actor(session)
    row.withdrawn_at = utcnow()
    row.withdrawn_by_name = actor.name
    audit.record(
        session, project_id=project.id, entity_type="approval", entity_id=row.id, action="unapprove",
        summary=f"Withdrew the takeoff approval given by {row.approved_by_name}",
        before={"takeoff_hash": row.takeoff_hash, "approved_by": row.approved_by_name,
                "approved_at": row.approved_at.isoformat() if row.approved_at else None},
    )
    return True


def infos(session: Session, projects: list[Project],
          facts: Optional[dict[str, TakeoffFacts]] = None) -> dict[str, ApprovalInfo]:
    """Approval status of several projects.

    The takeoff is rebuilt only for approved projects whose data changed since the last
    look (see the hash cache above); unchanged ones cost a few grouped queries in all.
    ``facts`` (from :func:`takeoff_totals` in the same request) are used as they are.
    """
    if not projects:
        return {}
    ids = [p.id for p in projects]
    rows: dict[str, TakeoffApproval] = {}
    for row in session.scalars(
        select(TakeoffApproval)
        .where(TakeoffApproval.project_id.in_(ids), TakeoffApproval.withdrawn_at.is_(None))
        .order_by(TakeoffApproval.approved_at.desc(), TakeoffApproval.id.desc())
    ):
        rows.setdefault(row.project_id, row)  # newest first: keep the first per project
    known = facts or {}
    approved = [p for p in projects if p.id in rows]
    keys = _version_keys(session, [p for p in approved if p.id not in known])
    return {
        p.id: _info(rows[p.id], (known.get(p.id) or _current_facts(session, p, keys.get(p.id))).digest)
        for p in approved
    }
