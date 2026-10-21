"""Reviewed projects -> detector training tiles (``scripts/export_training_data.py``).

What counts as a label
----------------------
For every sheet of the selected projects (all projects by default):

* **Trusted sheets** — the estimator marked the sheet reviewed, or the project's takeoff is
  approved (and the sheet is included): every fixture and inline component still on the
  sheet is a label. Detections the estimator deleted are gone, so what is left was
  accepted; symbols the estimator added by hand are there too.
* **Partly reviewed sheets** — otherwise, only items an estimator verified or edited, or
  drew by hand (``status`` verified / edited, ``source`` manual) are labels; the remaining
  automatic detections become *ignore* regions (neither right nor wrong for training), and
  only tiles holding at least one label are exported.
* Sheets with nothing reviewed are skipped.

Fixtures come with their box. Inline components stored as fittings (a valve, union,
strainer ... at a point on a pipe) use the symbol box ``meta["bbox"]`` that
``app.pipeline.components`` records, else a ``component_box_pt`` square around the point
(components an estimator added by hand). Types are mapped with
:func:`detector.classes.normalize`; anything else (``other``, unknown types) becomes an
ignore region.

Each sheet image (the stored render or scan, ``pages/page_NNN.png``) is resampled to the
model resolution and cut into the same overlapping tiles inference uses. Reviewed sheets
also contribute up to ``negatives_per_sheet`` tiles without any symbol, the inkiest first:
title blocks, stamps, logos and equipment are exactly the false positives the model must
unlearn.

The output holds client drawings: keep it outside git (``backend/datasets/`` is ignored)
and delete it when the project data must be deleted.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import cv2
import numpy as np

from app.pipeline.symbol_detector import DEFAULT_PX_PER_PT

from .classes import ALL_CLASSES, normalize
from .dataset import CocoWriter, LabeledImage, rescale, tiles

log = logging.getLogger(__name__)

LABEL_STATUSES = ("verified", "edited")
COMPONENT_BOX_PT = 10.0


def _sheet_items(sheet: Any, trusted: bool, component_box_pt: float
                 ) -> tuple[list[tuple[list[float], str]], list[list[float]]]:
    """(labels in pt, ignore boxes in pt) of one sheet."""
    labels: list[tuple[list[float], str]] = []
    ignore: list[list[float]] = []

    def take(box: list[float], item_type: Optional[str], reviewed: bool) -> None:
        cls = normalize(item_type)
        if cls is not None and (trusted or reviewed):
            labels.append((box, cls))
        else:
            ignore.append(box)

    for f in sheet.fixtures:
        b = list(f.bbox or [])
        if len(b) != 4 or b[2] <= b[0] or b[3] <= b[1]:
            continue
        take([float(v) for v in b], f.type, f.status in LABEL_STATUSES or f.source == "manual")
    h = component_box_pt / 2.0
    for ft in sheet.fittings:
        if normalize(ft.type) is None and ft.type != "valve":
            continue  # elbows, tees ... are not symbols the detector learns
        mb = (getattr(ft, "meta", None) or {}).get("bbox")  # symbol extent recorded by the detector
        if isinstance(mb, (list, tuple)) and len(mb) == 4 and mb[2] > mb[0] and mb[3] > mb[1]:
            box = [float(v) for v in mb]
        else:
            box = [float(ft.x) - h, float(ft.y) - h, float(ft.x) + h, float(ft.y) + h]
        take(box, ft.type, ft.status in LABEL_STATUSES or ft.source == "manual")
    return labels, ignore


def _approved_projects(session: Any) -> set[str]:
    try:
        from app.models_audit import TakeoffApproval
    except Exception:  # pragma: no cover - approvals not available
        return set()
    rows = session.query(TakeoffApproval.project_id).filter(TakeoffApproval.withdrawn_at.is_(None)).all()
    return {r[0] for r in rows}


def export_reviewed(out_dir: str | Path, project_ids: Optional[Iterable[str]] = None, *,
                    px_per_pt: float = DEFAULT_PX_PER_PT, tile: int = 640, overlap: int = 160,
                    component_box_pt: float = COMPONENT_BOX_PT, negatives_per_sheet: int = 6,
                    session: Any = None) -> dict[str, Any]:
    """Write a tile dataset of every reviewed sheet; returns a summary with label counts."""
    from app import storage
    from app.db import new_session
    from app.models import Project, Sheet

    own = session is None
    s = session or new_session()
    summary: dict[str, Any] = {"projects": 0, "sheets": 0, "sheets_trusted": 0, "sheets_partial": 0,
                               "sheets_skipped": 0, "tiles": 0, "symbols": {}, "labels": {}, "ignored": 0,
                               "missing_images": 0}
    try:
        approved = _approved_projects(s)
        q = s.query(Project)
        if project_ids:
            q = q.filter(Project.id.in_(list(project_ids)))
        projects = q.order_by(Project.created_at).all()
        writer = CocoWriter(out_dir, ALL_CLASSES, {
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "px_per_pt": px_per_pt,
            "tile": tile, "overlap": overlap, "component_box_pt": component_box_pt,
            "projects": [p.id for p in projects]})
        for p in projects:
            summary["projects"] += 1
            sheets = s.query(Sheet).filter(Sheet.project_id == p.id).order_by(Sheet.document_id, Sheet.page_index).all()
            for sh in sheets:
                trusted = bool(sh.reviewed) or (p.id in approved and bool(sh.included))
                labels, ignore = _sheet_items(sh, trusted, component_box_pt)
                if not labels:
                    summary["sheets_skipped"] += 1
                    continue
                try:
                    path = storage.resolve_inside(storage.document_dir(p.id, sh.document_id), sh.image_path)
                except Exception:
                    path = None
                gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) if path and path.is_file() else None
                if gray is None:
                    summary["missing_images"] += 1
                    continue
                k = gray.shape[1] / max(float(sh.width), 1e-6)  # image px per pt
                img = LabeledImage(gray, np.asarray([b for b, _ in labels]).reshape(-1, 4) * k,
                                   [c for _, c in labels], np.asarray(ignore).reshape(-1, 4) * k,
                                   "reviewed", {"project_id": p.id, "sheet_id": sh.id,
                                                "sheet_number": sh.sheet_number, "is_raster": bool(sh.is_raster),
                                                "trusted": trusted})
                img = rescale(img, px_per_pt / k)
                summary["sheets"] += 1
                summary["sheets_trusted" if trusted else "sheets_partial"] += 1
                for _, c in labels:  # distinct symbols ("labels" counts them per tile)
                    summary["symbols"][c] = summary["symbols"].get(c, 0) + 1
                negatives = []
                for t, sub in tiles(img, tile, overlap):
                    if not len(sub.boxes):
                        if trusted and not len(sub.ignore) and float((255 - sub.image).mean()) > 1.0:
                            negatives.append((t, sub))
                        continue
                    _write(writer, sh.id, t, sub, summary, px_per_pt)
                # the inkiest empty tiles first (title blocks, stamps, logos, equipment: where
                # false symbols come from), ties broken deterministically
                negatives.sort(key=lambda ts: (-round(float((255 - ts[1].image).mean()), 1),
                                               hashlib.sha1(f"{sh.id}:{ts[0].x0}:{ts[0].y0}".encode()).hexdigest()))
                for t, sub in negatives[:negatives_per_sheet]:
                    _write(writer, sh.id, t, sub, summary, px_per_pt)
        writer.info["sheets"] = summary["sheets"]
        writer.close()
    finally:
        if own:
            s.close()
    return summary


def _write(writer: CocoWriter, sheet_id: str, t: Any, sub: LabeledImage, summary: dict[str, Any],
           px_per_pt: float) -> None:
    writer.add(f"{sheet_id}_{t.x0:05d}_{t.y0:05d}", sub, tile=[t.x0, t.y0], px_per_pt=px_per_pt)
    summary["tiles"] += 1
    summary["ignored"] += len(sub.ignore)
    for lab in sub.labels:
        summary["labels"][lab] = summary["labels"].get(lab, 0) + 1
