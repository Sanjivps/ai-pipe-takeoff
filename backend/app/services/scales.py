"""Sheet / view scales and pipe-length (re)computation.

Rule (docs/ARCHITECTURE.md): ``length_ft = polyline_length_pt / pts_per_ft`` where
``pts_per_ft`` is the scale of the pipe's view (``view_id``) — or, when the pipe has no
view or its view carries no numeric scale, the sheet's primary scale. Pipes in an NTS view
(isometric riser, detail) get ``None``; so do pipes on a sheet with no scale at all.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from fractions import Fraction
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Pipe, Sheet
from app.pipeline import scale_views
from app.pipeline.scale_views import scanned_half_size_warning
from app.schemas import ScaleOut, ScaleRestore, ScaleSet
from app.services.errors import Conflict, InvalidInput
from app.services.geometry import bbox_area, polyline_length

# ------------------------------------------------------------------ scale descriptions

#: Common architectural scales, inches on paper per foot.
_ARCH_SCALES: tuple[tuple[float, str], ...] = tuple(
    (float(Fraction(f)), f'{f}" = 1\'-0"')
    for f in ("1/16", "3/32", "1/8", "3/16", "1/4", "3/8", "1/2", "3/4", "1", "3/2", "3")
)
#: Engineering scales (1" = N').
_ENG_SCALES: tuple[tuple[float, str], ...] = tuple((1.0 / n, f"1\" = {n}'") for n in (10, 20, 30, 40, 50, 60, 100))


def describe_scale(pts_per_ft: float) -> str:
    """Human label for a numeric scale, naming the standard scale it matches if any."""
    in_per_ft = pts_per_ft / 72.0
    for value, label in (*_ARCH_SCALES, *_ENG_SCALES):
        if abs(in_per_ft - value) / value <= 0.015:
            return label.replace('3/2"', '1-1/2"')
    return f"{pts_per_ft:.2f} pt/ft"


def scale_dict(
    *,
    pts_per_ft: Optional[float] = None,
    text: Optional[str] = None,
    source: str = "none",
    nts: bool = False,
    confidence: float = 0.0,
    warning: Optional[str] = None,
) -> dict[str, Any]:
    return ScaleOut(
        pts_per_ft=pts_per_ft, text=text, source=source, nts=nts, confidence=confidence, warning=warning  # type: ignore[arg-type]
    ).model_dump()


def coerce_scale(raw: Any) -> dict[str, Any]:
    """Normalize a stored / detector scale to the ``ScaleOut`` dict shape."""
    if not isinstance(raw, dict):
        raw = {}
    try:
        return ScaleOut.model_validate(raw).model_dump()
    except Exception:
        return ScaleOut().model_dump()


# ------------------------------------------------------------------------- presets

def parse_preset(text: str) -> dict[str, Any]:
    """Parse a scale preset such as ``1/4" = 1'-0"`` or ``NTS`` into a ScaleOut dict."""
    if not text or not text.strip():
        raise InvalidInput("Enter a scale, such as 1/4\" = 1'-0\".")
    info = scale_views.parse_scale_text(text)
    parsed = None if info is None else coerce_scale(vars(info))
    if parsed is None or (not parsed.get("nts") and not parsed.get("pts_per_ft")):
        raise InvalidInput(f"Couldn’t read the scale “{text.strip()}”. Enter it like 1/4\" = 1'-0\".")
    return parsed


# -------------------------------------------------------------------------- lengths

class ScaleResolver:
    """Resolves ``pts_per_ft`` for a pipe on one sheet (built once per sheet)."""

    def __init__(self, sheet_scale: Any, views: Iterable[Any]) -> None:
        s = coerce_scale(sheet_scale)
        self.sheet_ppf: Optional[float] = None if s["nts"] else _positive(s["pts_per_ft"])
        self.views: dict[int, dict[str, Any]] = {}
        for v in views or []:
            if isinstance(v, dict) and isinstance(v.get("id"), int):
                self.views[v["id"]] = coerce_scale(v.get("scale"))

    @classmethod
    def for_sheet(cls, sheet: Sheet) -> ScaleResolver:
        return cls(sheet.scale, sheet.views)

    def has_scale(self) -> bool:
        """True when any pipe on the sheet can be measured (sheet or some view scaled)."""
        return self.sheet_ppf is not None or any(
            not v["nts"] and _positive(v["pts_per_ft"]) for v in self.views.values()
        )

    def pts_per_ft(self, view_id: Optional[int]) -> Optional[float]:
        if view_id is not None and view_id in self.views:
            vs = self.views[view_id]
            if vs["nts"]:
                return None
            ppf = _positive(vs["pts_per_ft"])
            if ppf is not None:
                return ppf
        return self.sheet_ppf

    def length_ft(self, points: list, view_id: Optional[int]) -> Optional[float]:
        ppf = self.pts_per_ft(view_id)
        if ppf is None or not points or len(points) < 2:
            return None
        return round(polyline_length(points) / ppf, 3)


def _positive(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) and v > 0 else None


def recompute_sheet_lengths(session: Session, sheet: Sheet) -> int:
    """Recompute ``length_ft`` of every pipe on ``sheet``. Returns the number changed."""
    resolver = ScaleResolver.for_sheet(sheet)
    changed = 0
    for pipe in session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id)):
        new = resolver.length_ft(pipe.points, pipe.view_id)
        if new != pipe.length_ft:
            pipe.length_ft = new
            changed += 1
    return changed


# ---------------------------------------------------------------------- set scale

def _primary_view_scale(views: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Scale of the largest view that has a numeric scale."""
    scaled = [v for v in views if not v["scale"]["nts"] and _positive(v["scale"]["pts_per_ft"])]
    if not scaled:
        return None
    return max(scaled, key=lambda v: bbox_area(v["bbox"]))["scale"]


#: Accepted scale range in points per foot; anything outside is a typo (1" = 600' is 0.12, full size is 864).
MIN_PTS_PER_FT = 0.01
MAX_PTS_PER_FT = 10_000.0


def _sane_ppf(ppf: float) -> float:
    if not MIN_PTS_PER_FT <= ppf <= MAX_PTS_PER_FT:
        raise InvalidInput("That scale is out of range. Check the distance you entered.")
    return ppf


def _modes(req: ScaleSet) -> list[bool]:
    return [req.pts_per_ft is not None, req.preset is not None,
            any(v is not None for v in (req.p1, req.p2, req.distance_ft)), req.print_factor is not None]


def resolve_scale_request(req: ScaleSet) -> dict[str, Any]:
    """Turn a ``ScaleSet`` body into a ScaleOut dict (source 'calibrated'). A print size
    (``print_factor``) is resolved per view by :func:`apply_scale`."""
    if sum(_modes(req)) != 1 or req.print_factor is not None:
        raise InvalidInput("Provide exactly one of: pts_per_ft, preset, p1 + p2 + distance_ft, or print_factor")
    if req.pts_per_ft is not None:
        ppf = _positive(req.pts_per_ft)
        if ppf is None:
            raise InvalidInput("pts_per_ft must be a positive number")
        ppf = _sane_ppf(ppf)
        return scale_dict(pts_per_ft=ppf, text=describe_scale(ppf), source="calibrated", confidence=1.0)
    if req.preset is not None:
        parsed = parse_preset(req.preset)
        if not parsed["nts"]:
            parsed["pts_per_ft"] = _sane_ppf(parsed["pts_per_ft"])
        return {**parsed, "source": "calibrated", "confidence": 1.0, "warning": None}
    if req.p1 is None or req.p2 is None or req.distance_ft is None:
        raise InvalidInput("Calibration needs p1, p2 and distance_ft")
    dist_ft = _positive(req.distance_ft)
    if dist_ft is None:
        raise InvalidInput("Enter a distance greater than zero.")
    if not all(math.isfinite(c) for c in (*req.p1, *req.p2)):
        raise InvalidInput("Calibration points must be finite")
    dist_pt = math.dist(req.p1, req.p2)
    if dist_pt < 1.0:
        raise InvalidInput("Pick two points farther apart.")
    ppf = _sane_ppf(dist_pt / dist_ft)
    return scale_dict(pts_per_ft=ppf, text=describe_scale(ppf), source="calibrated", confidence=1.0)


def _sheet_wide_targets(
    views: list[dict[str, Any]], new: dict[str, Any], old_sheet_scale: dict[str, Any]
) -> list[dict[str, Any]]:
    """Views a whole-sheet scale change applies to.

    * Setting the sheet to NTS makes every view NTS.
    * Views marked NTS (risers, details) stay NTS while another view takes the scale. When
      every view is NTS the estimator is overriding the note: the scale goes to the
      plan-type views (or to all views when there are only risers/details).
    * A view with its own scale that differs from the old sheet scale (e.g. a 1/4"
      enlarged plan on a 1/8" sheet) keeps it; the estimator changes it with ``view_id``.
      A sheet with a single measurable view always updates that view.
    """
    if new["nts"]:
        return views
    measurable = [v for v in views if not v["scale"]["nts"]]
    if not measurable:
        return [v for v in views if v.get("kind") not in ("riser", "detail")] or views
    if len(measurable) == 1:
        return measurable
    old_ppf = None if old_sheet_scale["nts"] else _positive(old_sheet_scale["pts_per_ft"])
    if old_ppf is None:
        return measurable
    out = []
    for v in measurable:
        own = _positive(v["scale"]["pts_per_ft"])
        if own is not None and not math.isclose(own, old_ppf, rel_tol=0.005):
            continue  # this view has its own scale
        out.append(v)
    return out


#: A picked print size, as a share of full size: from a tenth (a large sheet on letter paper)
#: up to full size.
MIN_PRINT_FACTOR = 0.1
MAX_PRINT_FACTOR = 1.0
#: A print-size label is a short name ("Half size (22 × 34)"); a restored one is cut to this.
MAX_PRINT_SIZE_LABEL = 120


def _printed_ppf(scale: dict[str, Any]) -> Optional[float]:
    return None if scale.get("nts") else _positive(scale.get("printed_pts_per_ft"))


def _at_print_size(scale: dict[str, Any], factor: float) -> dict[str, Any]:
    """``scale`` (one whose value depends on the print size) at the picked print size: the
    printed scale × ``factor``, set by the estimator; the printed scale and the choices stay,
    so another print size can be picked later."""
    printed = _printed_ppf(scale)
    assert printed is not None
    ppf = _sane_ppf(printed * factor)
    return {
        **scale_dict(pts_per_ft=ppf, text=describe_scale(ppf), source="calibrated", confidence=1.0),
        "printed_pts_per_ft": printed,
        "print_sizes": list(scale.get("print_sizes") or []),
    }


def _print_size_label(scales: Iterable[dict[str, Any]], factor: float) -> str:
    """'Half size (22 × 34)' for a factor one of the scales offered, else '0.420 of full size'."""
    for sc in scales:
        for opt in sc.get("print_sizes") or []:
            f = _positive(opt.get("factor")) if isinstance(opt, dict) else None
            if f is not None and math.isclose(f, factor, rel_tol=0.005):
                return str(opt.get("label") or "").strip() or f"{factor:.3f} of full size"
    return "full size" if math.isclose(factor, 1.0) else f"{factor:.3f} of full size"


def _apply_print_factor(session: Session, sheet: Sheet, req: ScaleSet) -> None:
    """The estimator picked the print size: every view whose scale depends on it (or only
    ``req.view_id``) takes its printed scale × the factor, and the doubts about it go."""
    if sum(_modes(req)) != 1:
        raise InvalidInput("Provide exactly one of: pts_per_ft, preset, p1 + p2 + distance_ft, or print_factor")
    factor = _positive(req.print_factor)
    if factor is None or not MIN_PRINT_FACTOR <= factor <= MAX_PRINT_FACTOR:
        raise InvalidInput("Pick a print size between a tenth of full size and full size.")
    views = [{**v, "scale": coerce_scale(v.get("scale"))} for v in (sheet.views or []) if isinstance(v, dict)]
    old_sheet_scale = coerce_scale(sheet.scale)
    if req.view_id is not None:
        targets = [v for v in views if v.get("id") == req.view_id]
        if not targets:
            raise InvalidInput(f"Sheet has no view {req.view_id}")
        targets = [v for v in targets if _printed_ppf(v["scale"]) is not None]
        sheet_too = False
    else:
        targets = [v for v in views if _printed_ppf(v["scale"]) is not None]
        sheet_too = _printed_ppf(old_sheet_scale) is not None
    if not targets and not sheet_too:
        raise InvalidInput("This scale doesn’t depend on the print size. Calibrate it from a known dimension instead.")

    label = _print_size_label([old_sheet_scale, *(v["scale"] for v in targets)], factor)
    settled = {old_sheet_scale.get("warning")}
    old_target = dict(targets[0]["scale"]) if targets else dict(old_sheet_scale)
    for v in targets:
        settled.add(v["scale"].get("warning"))
        v["scale"] = _at_print_size(v["scale"], factor)
    primary = _primary_view_scale(views)
    if primary is not None:
        sheet.scale = dict(primary)
    elif sheet_too:
        sheet.scale = _at_print_size(old_sheet_scale, factor)
    if sheet.is_raster:
        settled.add(scanned_half_size_warning(float(sheet.width or 0), float(sheet.height or 0)))
    # a doubt another view (or the sheet) still has stays on the sheet
    new_sheet_scale = coerce_scale(sheet.scale)
    remaining = {v["scale"].get("warning") for v in views if v["scale"].get("source") != "calibrated"}
    if new_sheet_scale["source"] != "calibrated":
        remaining.add(new_sheet_scale.get("warning"))
    settled -= remaining
    settled.discard(None)
    if settled:
        sheet.warnings = [w for w in (sheet.warnings or []) if w not in settled]
    sheet.views = views
    recompute_sheet_lengths(session, sheet)

    from app.services import audit  # local import keeps this module free of the history tables

    sheet_label = audit.sheet_label(sheet)
    if req.view_id is not None:
        title = (targets[0].get("title") or "").strip() if targets else ""
        target = f'view "{title}" on {sheet_label}' if title else f"a view on {sheet_label}"
        new = targets[0]["scale"] if targets else new_sheet_scale
    else:
        target, new = sheet_label, (targets[0]["scale"] if targets else new_sheet_scale)
    view = {"view_id": req.view_id} if req.view_id is not None else {}
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type="scale", entity_id=sheet.id, action="scale",
        summary=f"Set the print size of {target} to {label}: lengths use {_scale_words(new)}",
        before={**_scale_fields(old_target), **view}, after={**_scale_fields(new), **view, "print_factor": factor},
    )


def apply_scale(session: Session, sheet: Sheet, req: ScaleSet) -> None:
    """Apply a ``ScaleSet`` to the sheet (or one view) and recompute pipe lengths."""
    if req.print_factor is not None:
        _apply_print_factor(session, sheet, req)
        return
    new = resolve_scale_request(req)
    views = [{**v, "scale": coerce_scale(v.get("scale"))} for v in (sheet.views or []) if isinstance(v, dict)]
    old_sheet_scale = coerce_scale(sheet.scale)
    old_scale, view_title = old_sheet_scale, None

    # The estimator just verified the scale: the detector's doubts about it no longer apply
    # (the sheet's, and the scanned-print warning of a traced half-size scan).
    settled = {old_sheet_scale.get("warning")}
    if sheet.is_raster:
        settled.add(scanned_half_size_warning(float(sheet.width or 0), float(sheet.height or 0)))
    if req.view_id is not None:
        target = next((v for v in views if v.get("id") == req.view_id), None)
        if target is None:
            raise InvalidInput(f"Sheet has no view {req.view_id}")
        old_scale, view_title = dict(target["scale"]), (target.get("title") or "").strip()
        target["scale"] = dict(new)
        primary = _primary_view_scale(views)
        if primary is not None:
            sheet.scale = dict(primary)
        elif not _positive(old_sheet_scale["pts_per_ft"]) and not new["nts"]:
            sheet.scale = dict(new)
        # Only once no measured view is left on a guessed scale (another view of a half-size
        # print still has the doubt the sheet warning describes).
        measured = [v for v in views if not v["scale"]["nts"] and _positive(v["scale"]["pts_per_ft"])]
        if not all(v["scale"].get("source") == "calibrated" for v in measured):
            settled = set()
        else:
            settled.add(old_scale.get("warning"))
    else:
        for v in _sheet_wide_targets(views, new, old_sheet_scale):
            v["scale"] = dict(new)
        sheet.scale = dict(new)
    settled.discard(None)
    if settled:
        sheet.warnings = [w for w in (sheet.warnings or []) if w not in settled]
    sheet.views = views
    recompute_sheet_lengths(session, sheet)
    _record_scale(session, sheet, req, new, old_scale, view_title)


def _restored(scale: ScaleOut) -> dict[str, Any]:
    out = coerce_scale(scale.model_dump())
    if not out["nts"] and out["pts_per_ft"] is not None:
        ppf = _positive(out["pts_per_ft"])
        if ppf is None:
            raise InvalidInput("pts_per_ft must be a positive number")
        out["pts_per_ft"] = _sane_ppf(ppf)
    for field in ("text", "warning"):
        if out[field] is not None:
            out[field] = str(out[field])[:1000]
    out["confidence"] = min(1.0, max(0.0, float(out["confidence"] or 0.0)))
    printed = _positive(out.get("printed_pts_per_ft"))
    out["printed_pts_per_ft"] = None if printed is None else _sane_ppf(printed)
    sizes: list[dict[str, Any]] = []
    for opt in out.get("print_sizes") or []:
        factor = _positive(opt.get("factor")) if isinstance(opt, dict) else None
        if factor is None or not MIN_PRINT_FACTOR <= factor <= MAX_PRINT_FACTOR:
            continue
        sizes.append({"label": str(opt.get("label") or "").strip()[:MAX_PRINT_SIZE_LABEL], "factor": factor})
    out["print_sizes"] = sizes
    return out


def restore_scale(session: Session, sheet: Sheet, req: ScaleRestore) -> None:
    """Put back the sheet's earlier scale state (undo of :func:`apply_scale`): the sheet's
    and the given views' scales exactly as they were (source, text, confidence, warning, so
    a detected scale reads as detected again), and the sheet warnings the change cleared.

    Only scale warnings come back: those of a restored scale and, on a scan, the half-size
    print warning. Views not listed keep their scale; a listed view the sheet no longer has
    (it was re-analyzed meanwhile) is a conflict."""
    views = [{**v, "scale": coerce_scale(v.get("scale"))} for v in (sheet.views or []) if isinstance(v, dict)]
    by_id = {v.get("id"): v for v in views}
    if any(v.id not in by_id for v in req.views):
        raise Conflict("This sheet was re-analyzed since the scale change, so it can't be undone. Set the scale again.")
    old_sheet_scale = coerce_scale(sheet.scale)
    new_sheet_scale = _restored(req.scale)
    restored = [new_sheet_scale]
    for v in req.views:
        by_id[v.id]["scale"] = _restored(v.scale)
        restored.append(by_id[v.id]["scale"])

    allowed = {s.get("warning") for s in restored}
    if sheet.is_raster:
        allowed.add(scanned_half_size_warning(float(sheet.width or 0), float(sheet.height or 0)))
    allowed.discard(None)
    current = [str(w) for w in (sheet.warnings or [])]
    warnings: list[str] = []
    for w in req.warnings:
        if (w in current or w in allowed) and w not in warnings:
            warnings.append(w)
    warnings += [w for w in current if w not in warnings]

    old_views = {v.get("id"): coerce_scale(v.get("scale")) for v in (sheet.views or []) if isinstance(v, dict)}
    changed = [v for v in views if v["scale"] != old_views.get(v.get("id"))]
    if new_sheet_scale == old_sheet_scale and warnings == current and not changed:
        return  # already as it was
    sheet.scale = new_sheet_scale
    sheet.views = views
    sheet.warnings = warnings
    recompute_sheet_lengths(session, sheet)
    _record_restore(session, sheet, old_sheet_scale, new_sheet_scale, changed, old_views)


def _record_restore(
    session: Session,
    sheet: Sheet,
    old_sheet_scale: dict[str, Any],
    new_sheet_scale: dict[str, Any],
    changed: list[dict[str, Any]],
    old_views: dict[Any, dict[str, Any]],
) -> None:
    """History entry of an undo, worded after what it put back (as :func:`_record_scale`
    words the change): the sheet scale when that changed, else the one view whose scale
    changed ('Set the scale of view "WATER RISER" on P1.0 back to not to scale (undo)')."""
    from app.services import audit

    label = audit.sheet_label(sheet)
    if new_sheet_scale == old_sheet_scale and len(changed) == 1:
        view = changed[0]
        title = (view.get("title") or "").strip()
        target = f'view "{title}" on {label}' if title else f"a view on {label}"
        ids = {"view_id": view.get("id")}
        before, after = old_views.get(view.get("id")) or coerce_scale(None), view["scale"]
    elif new_sheet_scale == old_sheet_scale and changed:
        target, ids = f"{len(changed)} views on {label}", {"view_ids": [v.get("id") for v in changed]}
        before = after = None
    else:
        target, ids = label, {}
        before, after = old_sheet_scale, new_sheet_scale

    if before is None:  # several views, each back to its own scale
        summary = f"Set the scales of {target} back to what they were"
        fields_before = {**ids, "views": [_scale_fields(old_views.get(v.get("id")) or {}) for v in changed]}
        fields_after = {**ids, "views": [_scale_fields(v["scale"]) for v in changed]}
    else:
        if after == before:  # only the scale warnings came back
            summary = f"Put back the scale warning of {target}"
        elif after.get("nts"):
            summary = f"Set {target} back to not to scale"
        else:  # "… back to 1/8\" = 1'-0\"", or "… back to no scale" (a first scale undone)
            summary = f"Set the scale of {target} back to {_scale_words(after)}"
        fields_before, fields_after = {**_scale_fields(before), **ids}, {**_scale_fields(after), **ids}
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type="scale", entity_id=sheet.id, action="scale",
        summary=summary + " (undo)", before=fields_before, after=fields_after,
    )


def _scale_words(scale: dict[str, Any]) -> str:
    if scale.get("nts"):
        return "not to scale"
    ppf = _positive(scale.get("pts_per_ft"))
    if ppf is None:
        return "no scale"
    return (scale.get("text") or "").strip() or describe_scale(ppf)


def _scale_fields(scale: dict[str, Any]) -> dict[str, Any]:
    ppf = _positive(scale.get("pts_per_ft"))
    return {
        "scale": _scale_words(scale),
        "pts_per_ft": None if ppf is None else round(ppf, 4),
        "source": scale.get("source"),
    }


def _record_scale(
    session: Session,
    sheet: Sheet,
    req: ScaleSet,
    new: dict[str, Any],
    old: dict[str, Any],
    view_title: Optional[str],
) -> None:
    """History entry: 'Set the scale of P1.0A to 1/4" = 1'-0"'."""
    from app.services import audit  # local import keeps this module free of the history tables

    label = audit.sheet_label(sheet)
    if req.view_id is None:
        target = label
    else:
        target = f'view "{view_title}" on {label}' if view_title else f"a view on {label}"
    words = _scale_words(new)
    if new.get("nts"):
        summary = f"Set {target} to not to scale"
    elif req.p1 is not None and req.p2 is not None and req.distance_ft:
        summary = f"Calibrated the scale of {target} to {words} (two points {req.distance_ft:g} ft apart)"
    else:
        summary = f"Set the scale of {target} to {words}"
    view = {"view_id": req.view_id} if req.view_id is not None else {}
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type="scale", entity_id=sheet.id, action="scale",
        summary=summary, before={**_scale_fields(old), **view}, after={**_scale_fields(new), **view},
    )
