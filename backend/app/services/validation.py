"""Input validation against the shared vocabularies in ``app.systems``."""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Optional, get_args

from app import systems
from app.pipeline.types import Discipline, SheetType
from app.services.errors import InvalidInput
from app.services.geometry import BBox, Point, all_finite, normalize_bbox

DISCIPLINES: frozenset[str] = frozenset(get_args(Discipline))
SHEET_TYPES: frozenset[str] = frozenset(get_args(SheetType))
MAX_SIZE_IN = 48.0
#: Values in a style-override map that mean "remove my override, let detection decide".
CLEAR_OVERRIDE_VALUES = frozenset({"", "AUTO"})


_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str) -> str:
    """Drop control characters (pasted text): spreadsheets and PDFs cannot show them."""
    return _CONTROL_CHARS.sub("", value)


def system_code(value: str) -> str:
    code = (value or "").strip().upper()
    if code not in systems.SYSTEMS:
        raise InvalidInput(f"Unknown system '{value}'. Valid: {', '.join(systems.SYSTEMS)}")
    return code


def optional_system_code(value: Optional[str]) -> Optional[str]:
    return None if value is None or value == "" else system_code(value)


def fitting_type(value: str) -> str:
    code = (value or "").strip().lower()
    if code not in systems.FITTING_TYPES:
        raise InvalidInput(f"Unknown fitting type '{value}'. Valid: {', '.join(systems.FITTING_TYPES)}")
    return code


def fixture_type(value: str) -> str:
    code = (value or "").strip().lower()
    if code not in systems.FIXTURE_TYPES:
        raise InvalidInput(f"Unknown fixture type '{value}'. Valid: {', '.join(systems.FIXTURE_TYPES)}")
    return code


def snap_size(size_in: Optional[float]) -> Optional[float]:
    """Snap a size to the nearest nominal pipe size (None passes through)."""
    if size_in is None:
        return None
    if not isinstance(size_in, (int, float)) or not math.isfinite(size_in) or size_in <= 0 or size_in > MAX_SIZE_IN:
        raise InvalidInput(f"Invalid pipe size {size_in!r} (inches, 0 < size <= {MAX_SIZE_IN:g})")
    return min(systems.NOMINAL_SIZES, key=lambda s: (abs(s - size_in), s))


def snap_size_lenient(size_in: Optional[float]) -> Optional[float]:
    """Like ``snap_size`` but returns None instead of raising (detector output)."""
    try:
        return snap_size(size_in)
    except InvalidInput:
        return None


#: Items may sit a little off the page edge (snapping, rotated sheets), never further.
_PAGE_MARGIN = 0.25


def _page_limits(page: Optional[tuple[float, float]]) -> Optional[tuple[float, float]]:
    """(low, high) coordinate limits for a page of ``(width, height)`` points (rotation-safe)."""
    if page is None or not all_finite(page) or max(page) <= 0:
        return None
    side = float(max(page))
    return -_PAGE_MARGIN * side, (1.0 + _PAGE_MARGIN) * side


def points(
    value: Sequence[Sequence[float]], *, min_points: int = 2, page: Optional[tuple[float, float]] = None
) -> list[Point]:
    """Finite ``[x, y]`` pairs; with ``page=(width, height)`` they must also lie on (or near) the sheet."""
    limits = _page_limits(page)
    pts: list[Point] = []
    for p in value:
        if len(p) != 2 or not all_finite(p):
            raise InvalidInput("Points must be finite [x, y] pairs")
        if limits is not None and not all(limits[0] <= c <= limits[1] for c in p):
            raise InvalidInput("Points must lie on the sheet")
        pts.append((float(p[0]), float(p[1])))
    if len(pts) < min_points:
        raise InvalidInput(f"At least {min_points} points are required")
    return pts


def bbox(value: Sequence[float], *, page: Optional[tuple[float, float]] = None) -> BBox:
    if len(value) != 4 or not all_finite(value):
        raise InvalidInput("bbox must be 4 finite numbers [x0, y0, x1, y1]")
    limits = _page_limits(page)
    if limits is not None and not all(limits[0] <= c <= limits[1] for c in value):
        raise InvalidInput("The box must lie on the sheet")
    b = normalize_bbox(value)
    if b[2] - b[0] <= 0 or b[3] - b[1] <= 0:
        raise InvalidInput("bbox must have a positive width and height")
    return b


def discipline(value: str) -> str:
    v = (value or "").strip().lower()
    if v not in DISCIPLINES:
        raise InvalidInput(f"Unknown discipline '{value}'. Valid: {', '.join(sorted(DISCIPLINES))}")
    return v


def sheet_type(value: str) -> str:
    v = (value or "").strip().lower()
    if v not in SHEET_TYPES:
        raise InvalidInput(f"Unknown sheet type '{value}'. Valid: {', '.join(sorted(SHEET_TYPES))}")
    return v


def style_override_value(value: Optional[str]) -> Optional[str]:
    """Normalize one style-override value: system code, None (= not a pipe), or "" (= clear)."""
    if value is None:
        return None
    if value.strip().upper() in CLEAR_OVERRIDE_VALUES:
        return ""
    return system_code(value)


def validate_style_overrides(changes: dict[str, Optional[str]]) -> dict[str, Optional[str]]:
    """Normalize an override change-set without applying it ("" values are kept = clear)."""
    out: dict[str, Optional[str]] = {}
    for key, raw in changes.items():
        if not isinstance(key, str) or not key.strip():
            raise InvalidInput("Style override keys must be non-empty style keys")
        out[key] = style_override_value(raw)
    return out


def merge_style_overrides(base: dict[str, Optional[str]], changes: dict[str, Optional[str]]) -> dict[str, Optional[str]]:
    """Apply ``changes`` onto ``base``; a "" value removes the key."""
    out = dict(base)
    for key, raw in changes.items():
        if not isinstance(key, str) or not key:
            raise InvalidInput("Style override keys must be non-empty style keys")
        v = style_override_value(raw)
        if v == "":
            out.pop(key, None)
        else:
            out[key] = v
    return out
