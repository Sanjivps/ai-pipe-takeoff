"""The cross-sheet label check on a stored document (``app.pipeline.reconcile``, Track A2).

Reads every analysed sheet's label digest (``Sheet.meta["label_digest"]``, written by the
orchestrator), matches them, and records the outcome on the sheets: the numbers in
``Sheet.meta["reconcile"]``; a sheet the whole-sheet rule reads as existing work starts out of
the takeoff with a warning (unless the estimator set In takeoff); on included sheets each run
the per-run rule finds goes to review (confidence below the review bar, the reason in its notes).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from sqlalchemy import select

from app import db
from app.models import Pipe, Sheet
from app.pipeline.reconcile import (
    DIGEST_KEY,
    RESULT_KEY,
    REVIEW_CONFIDENCE,
    REVIEW_NOTE,
    SheetResult,
    join_names,
    reconcile,
    runs_to_review,
    whole_sheet_warning,
)
from app.services import persistence


def apply_document(document_id: str, only: Optional[Sequence[str]] = None) -> dict[str, SheetResult]:
    """Reconcile the analysed sheets of a document and record the outcome: every sheet's
    numbers in ``Sheet.meta["reconcile"]``; a sheet the whole-sheet rule reads as existing
    work starts out of the takeoff (unless the estimator set In takeoff) with a warning; on
    included sheets, each run the per-run rule finds is flagged for review. ``only`` limits the
    changes to those sheets (a re-analysis); every sheet's digest is still compared."""
    with db.session_scope() as s:
        sheets = list(s.scalars(select(Sheet).where(Sheet.document_id == document_id)))
        digests = {sh.id: (sh.meta or {}).get(DIGEST_KEY) for sh in sheets if sh.status == "ready"}
        results = reconcile({k: v for k, v in digests.items() if v})
        for sh in sheets:
            res = results.get(sh.id)
            if res is None or (only is not None and sh.id not in only):
                continue
            stored = dict(sh.meta or {})
            stored[RESULT_KEY] = {**res.summary(), "flagged_pipes": 0}
            locked = "included" in persistence.user_fields(sh)
            already_out = bool(((stored.get("detected") or {}).get("reference")))
            if res.whole_sheet and not already_out and not locked:
                sh.included = False
                sh.warnings = persistence.dedupe([*(sh.warnings or []), whole_sheet_warning(res)])
            elif sh.included and not res.whole_sheet:
                pipes = list(s.scalars(select(Pipe).where(Pipe.sheet_id == sh.id)))
                flagged = 0
                for run, where in runs_to_review(pipes, digests[sh.id] or {}, res):
                    note = REVIEW_NOTE.format(where=join_names(where))
                    for i in run:
                        p = pipes[i]
                        if persistence.is_reviewed(p) or p.source != "auto":
                            continue
                        p.confidence = min(float(p.confidence or 0.0), REVIEW_CONFIDENCE)
                        p.notes = f"{p.notes} {note}" if p.notes and note not in p.notes else (p.notes or note)
                        flagged += 1
                stored[RESULT_KEY]["flagged_pipes"] = flagged
            sh.meta = stored
    return results


__all__ = ["apply_document"]
