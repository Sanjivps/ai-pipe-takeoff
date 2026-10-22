"""Riser marks, floor levels and in-line component tags: storage and the project riser report.

* Floor levels read on a sheet are kept in ``sheets.meta["levels"]`` (:func:`store_levels`)
  and shown as ``SheetOut.levels`` (:func:`levels_out`).
* A fitting's component tag and riser facts live in ``fittings.meta`` (``{"tag", "riser",
  "detector", "bbox"}``); :func:`fitting_tag` / :func:`fitting_riser` read them for
  ``FittingOut``, :func:`apply_fitting_meta` writes the estimator's edits.
* :func:`project_report` measures every riser of a project (``GET /projects/{pid}/risers``),
  with the same rules as the takeoff (:mod:`app.takeoff.vertical`).
"""
from __future__ import annotations

import logging
import math
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Fitting, Project, Sheet
from app.schemas_risers import LevelOut, RiserInfo, RiserReport
from app.services import validation
from app.sheet_labels import sheet_label

log = logging.getLogger(__name__)

__all__ = ["apply_fitting_meta", "fitting_meta", "fitting_riser", "fitting_tag", "levels_out", "project_report",
           "store_levels"]

_MAX_LEVELS = 60


def store_levels(sheet: Sheet, levels: Optional[Sequence[Mapping[str, Any]]],
                 riser_labels: Optional[Mapping[str, str]] = None) -> None:
    """Keep the floor levels read on ``sheet`` (replaces earlier ones; never raises) and, when
    given, the riser diagram's labels by riser tag (``{"WS-1": '4"S CI'}``)."""
    try:
        if riser_labels is not None:
            meta = dict(sheet.meta or {})
            clean_labels = {str(k)[:50]: str(v)[:60] for k, v in list(dict(riser_labels).items())[:200] if k and v}
            if clean_labels:
                meta["riser_labels"] = clean_labels
            else:
                meta.pop("riser_labels", None)
            sheet.meta = meta
        clean: list[dict[str, Any]] = []
        for d in list(levels or [])[:_MAX_LEVELS]:
            name = str(d.get("name") or "").strip().upper()[:40]
            el = float(d.get("elevation_ft"))  # type: ignore[arg-type]
            if not name or not math.isfinite(el):
                continue
            bbox = d.get("bbox")
            clean.append({"name": name, "elevation_ft": round(el, 4), "text": str(d.get("text") or "")[:120] or None,
                          **({"bbox": [round(float(v), 2) for v in bbox]} if bbox and len(bbox) == 4 else {})})
        meta = dict(sheet.meta or {})
        if clean:
            meta["levels"] = clean
        else:
            meta.pop("levels", None)
        sheet.meta = meta
    except Exception:  # noqa: BLE001 - optional facts must never fail the analysis
        log.warning("Could not store the floor levels of sheet %s", getattr(sheet, "id", "?"), exc_info=True)


def riser_labels_out(sheet: Sheet) -> dict[str, str]:
    raw = (sheet.meta or {}).get("riser_labels") if isinstance(sheet.meta, dict) else None
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def levels_out(sheet: Sheet) -> list[LevelOut]:
    out = []
    for d in (sheet.meta or {}).get("levels") or [] if isinstance(sheet.meta, dict) else []:
        try:
            out.append(LevelOut(name=str(d["name"]), elevation_ft=float(d["elevation_ft"]), text=d.get("text"),
                                sheet=sheet_label(sheet.sheet_number, sheet.page_index)))
        except (KeyError, TypeError, ValueError):
            continue
    return out


# ----------------------------------------------------------------------- fittings

def fitting_meta(f: Fitting) -> dict[str, Any]:
    meta = getattr(f, "meta", None)
    return meta if isinstance(meta, dict) else {}


def fitting_tag(f: Fitting) -> Optional[str]:
    tag = fitting_meta(f).get("tag")
    return str(tag) if tag else None


def fitting_riser(f: Fitting) -> Optional[RiserInfo]:
    if (f.type or "") != "riser":
        return None
    raw = fitting_meta(f).get("riser")
    try:
        return RiserInfo(**raw) if isinstance(raw, dict) else RiserInfo()
    except Exception:  # noqa: BLE001 - an odd stored value shows as an empty riser, never a 500
        return RiserInfo()


def clean_tag(tag: Any) -> Optional[str]:
    text = None if tag is None else validation.clean_text(str(tag)).strip().upper()
    return text[:50] if text else None


def apply_fitting_meta(f: Fitting, data: Mapping[str, Any]) -> None:
    """Write ``tag`` / ``riser`` from a FittingCreate / FittingUpdate body (only keys present)."""
    meta = dict(fitting_meta(f))
    if "tag" in data:
        tag = clean_tag(data.get("tag"))
        if tag:
            meta["tag"] = tag
        else:
            meta.pop("tag", None)
    if "riser" in data:
        raw = data.get("riser")
        if raw is None:
            meta.pop("riser", None)
        else:
            info = raw if isinstance(raw, RiserInfo) else RiserInfo(**dict(raw))
            meta["riser"] = info.model_dump(exclude_none=True)
    f.meta = meta


# ----------------------------------------------------------------------- report

def project_report(session: Session, project: Project, include_existing: Optional[bool] = None) -> RiserReport:
    """Every riser of the project measured floor to floor (same rules as the takeoff)."""
    from app.services import project_settings, serializers
    from app.takeoff import vertical

    settings = project_settings.load_effective(project)
    sheets = list(session.scalars(select(Sheet).where(Sheet.project_id == project.id)
                                  .order_by(Sheet.document_id, Sheet.page_index)))
    ids = [s.id for s in sheets]
    fittings = list(session.scalars(select(Fitting).where(Fitting.sheet_id.in_(ids), Fitting.type == "riser"))) if ids else []
    return vertical.riser_report(
        [serializers.sheet_out(s) for s in sheets], [serializers.fitting_out(f) for f in fittings], settings,
        include_existing=include_existing,
    )
