"""Model-space data structures: views, pipe runs, labels, fixtures.

A *view* owns a model coordinate system and a projector into sheet space:

* plan views: model units are FEET, ``(x, y)`` with y pointing south (down on the
  sheet); ``sheet = origin + model * pts_per_ft``;
* isometric riser views: model units are abstract, ``(x, y, z)`` with z up, projected
  with true 30-degree isometric axes (NTS, no length).

Pipe runs are polylines of constant system / size / existing-ness in model space.
Everything that ends up in the ground truth is derived from these objects.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal, Optional, Sequence

from .geom import BBox, Pt, Vec

ViewKind = Literal["plan", "riser", "detail", "other"]
LabelMode = Literal["break", "above", "below", "leader"]

_COS30 = math.cos(math.radians(30.0))
_SIN30 = 0.5


@dataclass
class View:
    """A viewport on a sheet. ``pts_per_ft`` is in SHEET points (before any half-size scale)."""

    index: int
    title: str
    kind: ViewKind
    origin: Pt
    number: Optional[str] = None
    scale_text: Optional[str] = None  # as printed, e.g. '1/4" = 1\'-0"' or 'NONE'
    pts_per_ft: Optional[float] = None
    iso_unit: float = 0.0  # sheet points per model unit for isometric views
    extent: Optional[BBox] = None  # sheet-space region occupied by the view (set by builder)
    #: On a sheet marked as not in this contract (a landlord / reference-only sheet): drawn,
    #: but nothing in it is in the takeoff (``counted`` False).
    reference_only: bool = False

    @property
    def nts(self) -> bool:
        return self.pts_per_ft is None

    @property
    def counted(self) -> bool:
        """Items in this view count toward the takeoff (only measurable plan views)."""
        return self.kind == "plan" and self.pts_per_ft is not None and not self.reference_only

    def P(self, m: Sequence[float]) -> Pt:
        """Model -> sheet point."""
        ox, oy = self.origin
        if self.kind == "riser" or len(m) == 3:
            x, y, z = (m[0], m[1], m[2] if len(m) > 2 else 0.0)
            k = self.iso_unit
            return (ox + (x - y) * _COS30 * k, oy - (x + y) * _SIN30 * k - z * k)
        k = self.pts_per_ft or 1.0
        return (ox + m[0] * k, oy + m[1] * k)

    def Ppts(self, pts: Sequence[Sequence[float]]) -> list[Pt]:
        return [self.P(p) for p in pts]

    def L(self, feet: float) -> float:
        """Model length -> sheet points (plan views only)."""
        return feet * (self.pts_per_ft or 1.0)


@dataclass
class Label:
    """A pipe label request. Placement (``center`` etc.) is filled in by layout."""

    mode: LabelMode = "break"
    pref: float = 0.5  # preferred position as a fraction of run length
    seg: Optional[int] = None  # restrict to this model segment index
    text: Optional[str] = None  # override; default derived from the run
    extra: Optional[str] = None  # second line on the other side, e.g. '(84.5 CFH)'
    # --- placement results (sheet space)
    center: Optional[Pt] = None
    angle: float = 0.0
    bbox: Optional[BBox] = None
    extra_center: Optional[Pt] = None
    extra_bbox: Optional[BBox] = None
    gap: Optional[tuple[float, float]] = None  # arc-length interval of the run left undrawn
    leader: Optional[list[Pt]] = None


@dataclass
class Run:
    """A pipe of one system, size and existing-ness: a polyline in model space."""

    system: str  # app.systems.SYSTEMS code
    size_in: float
    pts: list[Vec]
    existing: bool = False
    token: Optional[str] = None  # label system token: 'S', 'W', 'V', 'CW', 'T', 'G' ...
    labels: list[Label] = field(default_factory=list)
    riser_start: bool = False  # small circle at the start: the pipe turns vertical there
    riser_end: bool = False
    name: str = ""
    rank: int = 0  # crossing priority: the lower rank is drawn broken under the other
    #: flexible tubing drawn along a curve (``pts`` sample the curve): one run with no
    #: fittings at its vertices, drawn dashed (``RenderOptions.curved_tubing``)
    tubing: bool = False

    def label_text(self) -> str:
        return ("(E)" if self.existing else "") + size_text(self.size_in) + (self.token or "")


@dataclass
class FixtureRec:
    """A fixture / equipment instance as drawn (sheet space bbox)."""

    type: str  # app.systems.FIXTURE_TYPES code
    tag: str  # e.g. 'WC'
    bbox: BBox  # sheet-space bbox of the symbol (or of the tag in riser views)
    view_index: int
    tag_bbox: Optional[BBox] = None
    tag_number: Optional[str] = None


_FRAC = {0.25: "1/4", 0.375: "3/8", 0.5: "1/2", 0.75: "3/4"}


def size_text(size_in: float) -> str:
    """Nominal size as drafters write it on the client's set: 3/4\", 1 1/4\", 4\"."""
    whole = int(size_in)
    frac = round(size_in - whole, 3)
    if frac == 0:
        return f'{whole}"'
    f = _FRAC[frac]
    return f'{f}"' if whole == 0 else f'{whole} {f}"'


DEFAULT_TOKENS = {"SAN": "S", "VENT": "V", "CW": "CW", "HW": "HW", "HWR": "HWR", "GAS": "G", "CD": "CD",
                  "STORM": "ST"}
# Crossing priority: higher ranks pass OVER lower ones (drainage is lowest, below floor).
SYSTEM_RANK = {"SAN": 0, "STORM": 0, "CD": 1, "GAS": 2, "CW": 3, "HW": 3, "HWR": 3, "VENT": 4}
