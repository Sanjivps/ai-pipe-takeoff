"""Sheet / view scales and pipe-length (re)computation.

Rule (docs/ARCHITECTURE.md): ``length_ft = polyline_length_pt / pts_per_ft`` where
``pts_per_ft`` is the scale of the pipe's view (``view_id``) — or, when the pipe has no
view or its view carries no numeric scale, the sheet's primary scale. Pipes in an NTS view
(isometric riser, detail) get ``None``; so do pipes on a sheet with no scale at all.
"""
from __future__ import annotations

import importlib
import math
import re
from collections.abc import Iterable
from fractions import Fraction
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Pipe, Sheet
from app.schemas import ScaleOut, ScaleSet
from app.services.errors import InvalidInput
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

_FRACTION_RE = re.compile(r"^\s*(\d+(?:\s*-?\s*\d+/\d+)?|\d+/\d+|\d*\.\d+)\s*(?:\"|”|''|IN(?:CH(?:ES)?)?)?\s*=\s*1\s*(?:'|’|FT|FOOT|FEET)\s*(?:-?\s*0\s*(?:\"|”|'')?)?\s*$", re.I)
_ENG_RE = re.compile(r"^\s*1\s*(?:\"|”|IN)\s*=\s*(\d+(?:\.\d+)?)\s*(?:'|’|FT|FEET)\s*(?:-?\s*0\s*\"?)?\s*$", re.I)
_RATIO_RE = re.compile(r"^\s*1\s*:\s*(\d+(?:\.\d+)?)\s*$")
_NTS_RE = re.compile(r"^\s*(?:N\.?T\.?S\.?|NOT\s+TO\s+SCALE|(?:SCALE\s*:?\s*)?NONE)\s*$", re.I)


def _parse_mixed_number(s: str) -> float:
    s = s.strip().replace(" - ", " ").replace("-", " ")
    total = 0.0
    for part in s.split():
        total += float(Fraction(part))
    return total


def _fallback_parse(text: str) -> Optional[dict[str, Any]]:
    """Minimal parser used only if ``app.pipeline.scale_views`` is unavailable."""
    t = text.strip().upper().removeprefix("SCALE").strip().lstrip(":").strip()
    if _NTS_RE.match(t):
        return scale_dict(text=text, source="text", nts=True, confidence=1.0)
    if m := _ENG_RE.match(t):
        ft = float(m.group(1))
        return scale_dict(pts_per_ft=72.0 / ft, text=text, source="text", confidence=1.0) if ft > 0 else None
    if m := _FRACTION_RE.match(t):
        inches = _parse_mixed_number(m.group(1))
        return scale_dict(pts_per_ft=inches * 72.0, text=text, source="text", confidence=1.0) if inches > 0 else None
    if m := _RATIO_RE.match(t):
        n = float(m.group(1))
        # 1:n metric ratio -> paper ft per real ft = 1/n -> pts per real ft = 864 / n
        return scale_dict(pts_per_ft=864.0 / n, text=text, source="text", confidence=1.0) if n > 0 else None
    return None


def parse_preset(text: str) -> dict[str, Any]:
    """Parse a scale preset such as ``1/4" = 1'-0"`` or ``NTS`` into a ScaleOut dict."""
    if not text or not text.strip():
        raise InvalidInput("Empty scale preset")
    parsed: Optional[dict[str, Any]]
    try:
        scale_views = importlib.import_module("app.pipeline.scale_views")
    except ImportError:
        parsed = _fallback_parse(text)
    else:
        info = scale_views.parse_scale_text(text)
        parsed = None if info is None else coerce_scale(vars(info) if not isinstance(info, dict) else info)
    if parsed is None or (not parsed.get("nts") and not parsed.get("pts_per_ft")):
        raise InvalidInput(f"Could not understand scale '{text}'")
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


def resolve_scale_request(req: ScaleSet) -> dict[str, Any]:
    """Turn a ``ScaleSet`` body into a ScaleOut dict (source 'calibrated')."""
    modes = [req.pts_per_ft is not None, req.preset is not None, any(v is not None for v in (req.p1, req.p2, req.distance_ft))]
    if sum(modes) != 1:
        raise InvalidInput("Provide exactly one of: pts_per_ft, preset, or p1 + p2 + distance_ft")
    if req.pts_per_ft is not None:
        ppf = _positive(req.pts_per_ft)
        if ppf is None or ppf > 10_000:
            raise InvalidInput("pts_per_ft must be a positive number")
        return scale_dict(pts_per_ft=ppf, text=describe_scale(ppf), source="calibrated", confidence=1.0)
    if req.preset is not None:
        parsed = parse_preset(req.preset)
        return {**parsed, "source": "calibrated", "confidence": 1.0, "warning": None}
    if req.p1 is None or req.p2 is None or req.distance_ft is None:
        raise InvalidInput("Calibration needs p1, p2 and distance_ft")
    dist_ft = _positive(req.distance_ft)
    if dist_ft is None:
        raise InvalidInput("distance_ft must be positive")
    if not all(math.isfinite(c) for c in (*req.p1, *req.p2)):
        raise InvalidInput("Calibration points must be finite")
    dist_pt = math.dist(req.p1, req.p2)
    if dist_pt < 1.0:
        raise InvalidInput("Calibration points are too close together")
    ppf = dist_pt / dist_ft
    return scale_dict(pts_per_ft=ppf, text=describe_scale(ppf), source="calibrated", confidence=1.0)


def apply_scale(session: Session, sheet: Sheet, req: ScaleSet) -> None:
    """Apply a ``ScaleSet`` to the sheet (or one view) and recompute pipe lengths."""
    new = resolve_scale_request(req)
    views = [{**v, "scale": coerce_scale(v.get("scale"))} for v in (sheet.views or []) if isinstance(v, dict)]
    old_sheet_scale = coerce_scale(sheet.scale)

    if req.view_id is not None:
        target = next((v for v in views if v.get("id") == req.view_id), None)
        if target is None:
            raise InvalidInput(f"Sheet has no view {req.view_id}")
        target["scale"] = dict(new)
        primary = _primary_view_scale(views)
        if primary is not None:
            sheet.scale = dict(primary)
        elif not _positive(old_sheet_scale["pts_per_ft"]) and not new["nts"]:
            sheet.scale = dict(new)
    else:
        for v in views:
            if new["nts"] or not v["scale"]["nts"]:
                v["scale"] = dict(new)
        sheet.scale = dict(new)
        # The estimator just verified the scale: drop the detector's scale warning.
        old_warning = old_sheet_scale.get("warning")
        if old_warning:
            sheet.warnings = [w for w in (sheet.warnings or []) if w != old_warning]
    sheet.views = views
    recompute_sheet_lengths(session, sheet)
