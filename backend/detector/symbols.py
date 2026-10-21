"""Symbol library for synthetic training data, as vector primitives.

Three sources:

* the synthetic drawing generator's plan fixtures (``tests/fixtures/synth/symbols.py``,
  imported unchanged and drawn through a recording stand-in for its view context), so the
  detector learns exactly the blocks the synthetic test sets use;
* extra legend-style variants of common fixtures (round-bowl water closet, counter
  lavatory, square floor drain, shower, bathtub, floor sink, pump ...), so it does not
  learn one drafter's blocks only;
* inline pipe components (gate / ball / check / balancing valves, unions, P/T ports,
  Y-strainers) in the usual ASHRAE / AIA plumbing legend conventions. A component sits ON
  a pipe that runs along its local x axis (the pipe itself is not part of the box).

Every symbol is a list of polylines in its own units (feet in plan model space for
fixtures, sheet points for components), centred on its bounding box. :func:`draw` puts a
symbol on an OpenCV canvas through any affine transform (scale, rotation, mirror) and
returns its exact pixel box.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace
from typing import Literal, Optional, Sequence

import cv2
import numpy as np

Pt = tuple[float, float]
Unit = Literal["ft", "pt"]


@dataclass
class Prim:
    pts: np.ndarray  # [n, 2]
    closed: bool = False
    filled: bool = False


@dataclass
class Symbol:
    cls: str
    name: str
    unit: Unit
    prims: list[Prim] = field(default_factory=list)
    on_pipe: bool = False  # inline component: a pipe runs along local x through (0, 0)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        pts = np.concatenate([p.pts for p in self.prims])
        return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())

    def centered(self) -> "Symbol":
        x0, y0, x1, y1 = self.bbox
        c = np.array([(x0 + x1) / 2, (y0 + y1) / 2]) if not self.on_pipe else np.array([0.0, 0.0])
        return Symbol(self.cls, self.name, self.unit, [Prim(p.pts - c, p.closed, p.filled) for p in self.prims],
                      self.on_pipe)


def _ellipse_pts(x0: float, y0: float, x1: float, y1: float, n: int = 36) -> np.ndarray:
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) / 2, abs(y1 - y0) / 2
    return np.stack([cx + rx * np.cos(t), cy + ry * np.sin(t)], axis=1)


def _circle(c: Pt, r: float, filled: bool = False) -> Prim:
    return Prim(_ellipse_pts(c[0] - r, c[1] - r, c[0] + r, c[1] + r), True, filled)


def _poly(pts: Sequence[Pt], closed: bool = False, filled: bool = False) -> Prim:
    return Prim(np.asarray(pts, dtype=np.float64), closed, filled)


def _rect(x0: float, y0: float, x1: float, y1: float) -> Prim:
    return _poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True)


# ============================================================================ generator library
class _Recorder:
    """Stands in for the generator's ``ViewContext``: model feet == output units, and every
    drawing call is recorded as a primitive instead of going to a PDF."""

    def __init__(self) -> None:
        self.view = SimpleNamespace(index=0)
        self.prims: list[Prim] = []

    def P(self, m: Sequence[float]) -> Pt:
        return (float(m[0]), float(m[1]))

    def L(self, feet: float) -> float:
        return float(feet)

    def pen(self, role: str) -> SimpleNamespace:
        return SimpleNamespace(color=(0.2, 0.2, 0.2), width=0.45, dashes=())

    def poly(self, pts, role, *, closed=False, obstacle=0.0, fill=None) -> None:
        self.prims.append(_poly(pts, closed, fill is not None))

    def oval(self, b, role, *, obstacle=0.0) -> None:
        self.prims.append(Prim(_ellipse_pts(*b), True))

    def circle(self, c, r, role, *, obstacle=0.0, fill=None) -> None:
        self.prims.append(_circle(c, r, fill is not None))

    def add_fixture(self, rec, tag, **kw):  # tags are drawn by the tile generator
        return rec


def generator_symbols() -> list[Symbol]:
    """The synthetic generator's plan fixture blocks (one per kind), or [] if the test
    generator is not importable (e.g. a deployment without ``tests/``)."""
    try:
        from tests.fixtures.synth import symbols as synth_symbols
    except Exception:  # pragma: no cover - generator absent
        return []
    out = []
    for kind, (ftype, _tag) in synth_symbols.FIXTURE_KINDS.items():
        rec = _Recorder()
        synth_symbols.fixture(rec, kind, (0.0, 0.0), "S", tag=False)
        if rec.prims:
            out.append(Symbol(ftype, f"synth:{kind}", "ft", rec.prims).centered())
    return out


# ============================================================================ extra fixtures (feet)
def _extra_fixtures() -> list[Symbol]:
    S: list[Symbol] = []

    def add(cls: str, name: str, prims: list[Prim]) -> None:
        S.append(Symbol(cls, name, "ft", prims).centered())

    # water closet with a round bowl and a rounded tank
    add("water_closet", "wc_round", [_rect(-0.9, 0.0, 0.9, 0.65), Prim(_ellipse_pts(-0.7, 0.55, 0.7, 2.05), True),
                                     Prim(_ellipse_pts(-0.45, 0.8, 0.45, 1.85), True)])
    # wall-hung water closet: elongated bowl, no tank
    add("water_closet", "wc_wallhung", [_poly([(-0.55, 0.0), (0.55, 0.0)]),
                                        Prim(_ellipse_pts(-0.62, 0.05, 0.62, 2.1), True),
                                        Prim(_ellipse_pts(-0.4, 0.4, 0.4, 1.85), True)])
    # urinal: rounded U
    t = np.linspace(0, math.pi, 18)
    u = [(-0.65, 0.0)] + [(0.65 * math.cos(math.pi - a), 0.4 + 0.8 * math.sin(a)) for a in t] + [(0.65, 0.0)]
    add("urinal", "ur_round", [_poly(u, closed=True), Prim(_ellipse_pts(-0.35, 0.3, 0.35, 0.95), True)])
    # counter lavatory: counter rectangle with a round basin; oval wall lav
    add("lavatory", "lav_counter", [_rect(-1.25, 0.0, 1.25, 1.8), _circle((0.0, 0.95), 0.6), _circle((0.0, 0.95), 0.08)])
    add("lavatory", "lav_oval", [Prim(_ellipse_pts(-0.95, 0.0, 0.95, 1.5), True),
                                 Prim(_ellipse_pts(-0.65, 0.3, 0.65, 1.25), True), _circle((0.0, 0.2), 0.08)])
    # floor drain: square grate with a grid; round grate with slots
    add("floor_drain", "fd_square", [_rect(-0.4, -0.4, 0.4, 0.4), _rect(-0.3, -0.3, 0.3, 0.3),
                                     _poly([(-0.3, -0.1), (0.3, -0.1)]), _poly([(-0.3, 0.1), (0.3, 0.1)]),
                                     _poly([(-0.1, -0.3), (-0.1, 0.3)]), _poly([(0.1, -0.3), (0.1, 0.3)])])
    add("floor_drain", "fd_round", [_circle((0, 0), 0.42), _circle((0, 0), 0.3)]
        + [_poly([(-0.22, y), (0.22, y)]) for y in (-0.15, 0.0, 0.15)])
    # cleanout: open circle with a cross (wall cleanout), circle with a filled half
    add("cleanout", "co_cross", [_circle((0, 0), 0.3), _poly([(-0.3, 0.0), (0.3, 0.0)]), _poly([(0.0, -0.3), (0.0, 0.3)])])
    add("cleanout", "co_ring", [_circle((0, 0), 0.32), _circle((0, 0), 0.2), _circle((0, 0), 0.07, True)])
    # floor sink: square with an inner square and a half grate
    add("floor_sink", "fs_square", [_rect(-0.6, -0.6, 0.6, 0.6), _rect(-0.45, -0.45, 0.45, 0.45),
                                    _poly([(-0.45, -0.45), (0.45, 0.45)]), _circle((0, 0), 0.12)])
    # shower: receptor square with diagonals to the drain
    add("shower", "shower", [_rect(-1.5, 0.0, 1.5, 3.0), _poly([(-1.5, 0.0), (1.5, 3.0)]),
                             _poly([(1.5, 0.0), (-1.5, 3.0)]), _circle((0.0, 1.5), 0.15)])
    # bathtub: outer rectangle, rounded inner basin, drain at one end
    inner = np.concatenate([_ellipse_pts(-2.15, 0.25, -1.15, 2.25)[9:28], _ellipse_pts(1.65, 0.25, 2.25, 2.25)[27:],
                            _ellipse_pts(1.65, 0.25, 2.25, 2.25)[:10]])
    add("bathtub", "tub", [_rect(-2.5, 0.0, 2.5, 2.5), Prim(inner, True), _circle((-1.75, 1.25), 0.1)])
    # mop sink: corner (triangular) basin
    add("mop_sink", "ms_corner", [_poly([(0, 0), (2.4, 0), (0, 2.4)], closed=True),
                                  _poly([(0.25, 0.25), (1.8, 0.25), (0.25, 1.8)], closed=True), _circle((0.7, 0.7), 0.1)])
    # single-bowl sink
    add("sink", "sink_single", [_rect(-1.1, 0.0, 1.1, 1.8), _rect(-0.85, 0.3, 0.85, 1.6), _circle((0.0, 0.95), 0.1)])
    # drinking fountain (bi-level): two rounded units
    add("drinking_fountain", "ewc_bilevel", [_rect(-1.5, 0.0, 0.0, 1.2), _rect(0.0, 0.0, 1.5, 1.2),
                                             _circle((-0.75, 0.6), 0.12), _circle((0.75, 0.6), 0.12)])
    # water heater: circle with "flue" circle offset
    add("water_heater", "wh_flue", [_circle((0, 0), 1.0), _circle((0, 0), 0.25)])
    # hose bibb: wall box with a spout circle
    add("hose_bibb", "hb_valve", [_poly([(-0.25, 0.0), (0.25, 0.0)]), _poly([(0.0, 0.0), (0.0, 0.45)]),
                                  _circle((0.0, 0.6), 0.15), _poly([(-0.2, 0.6), (0.2, 0.6)])])
    return S


# ============================================================================ components (pt)
_A, _H = 7.0, 4.5  # bowtie half length / half height (sheet pt, full-size print)


def _bowtie() -> Prim:
    return _poly([(-_A, -_H), (_A, _H), (_A, -_H), (-_A, _H)], closed=True)


def _components() -> list[Symbol]:
    S: list[Symbol] = []

    def add(cls: str, name: str, prims: list[Prim]) -> None:
        S.append(Symbol(cls, name, "pt", prims, on_pipe=True))

    add("gate_valve", "gate", [_bowtie()])
    add("gate_valve", "gate_stem", [_bowtie(), _poly([(0.0, 0.0), (0.0, -7.0)]), _poly([(-3.0, -7.0), (3.0, -7.0)])])
    add("ball_valve", "ball_dot", [_bowtie(), _circle((0.0, 0.0), 2.0, True)])
    add("ball_valve", "ball_ring", [_bowtie(), _circle((0.0, 0.0), 2.3)])
    add("check_valve", "check_slash", [_bowtie(), _poly([(-_A - 1.5, _H + 2.5), (_A + 1.5, -_H - 2.5)])])
    add("check_valve", "check_half", [_bowtie(), _poly([(-_A, -_H), (0.0, 0.0), (-_A, _H)], closed=True, filled=True)])
    tip, tail = (_A + 3.0, -_H - 4.0), (-_A - 2.0, _H + 3.0)
    L = math.dist(tip, tail)
    w = ((tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L)
    base = (tip[0] - w[0] * 3.6, tip[1] - w[1] * 3.6)
    head = [tip, (base[0] - w[1] * 1.4, base[1] + w[0] * 1.4), (base[0] + w[1] * 1.4, base[1] - w[0] * 1.4)]
    add("balancing_valve", "balancing", [_bowtie(), _poly([tail, tip]), _poly(head, True, True), _circle((0, 0), 1.8)])
    add("union", "union", [_poly([(-1.4, -4.5), (-1.4, 4.5)]), _poly([(1.4, -4.5), (1.4, 4.5)])])
    add("union", "union_box", [_poly([(-2.5, -3.5), (-2.5, 3.5)]), _poly([(2.5, -3.5), (2.5, 3.5)]),
                               _poly([(0.0, -4.5), (0.0, 4.5)])])
    add("pt_port", "pt_port", [_poly([(0.0, 0.0), (0.0, -8.0)]), _circle((0.0, -10.2), 2.2),
                               _poly([(-2.2, -10.2), (2.2, -10.2)]), _poly([(0.0, -8.0), (0.0, -12.4)])])
    s1 = (5.0, 7.0)
    add("strainer", "y_strainer", [_poly([(-2.0, 0.0), s1]), _poly([(s1[0] - 2.3, s1[1] + 2.3), (s1[0] + 2.3, s1[1] - 2.3)]),
                                   _poly([(-5.0, -3.5), (-5.0, 3.5)]), _poly([(5.0, -3.5), (5.0, 3.5)])])
    add("cleanout", "co_inline", [_circle((0.0, 0.0), 3.2), _circle((0.0, 0.0), 1.3, True)])
    return S


@lru_cache(maxsize=1)
def library() -> tuple[Symbol, ...]:
    """All symbols: generator fixtures, extra fixture variants, inline components."""
    return tuple(generator_symbols() + _extra_fixtures() + _components())


def by_class() -> dict[str, list[Symbol]]:
    out: dict[str, list[Symbol]] = {}
    for s in library():
        out.setdefault(s.cls, []).append(s)
    return out


# ============================================================================ rendering
SHIFT = 4  # fixed-point bits for sub-pixel OpenCV drawing


def affine(scale: float, angle_deg: float, mirror: bool, center: Pt) -> np.ndarray:
    """2x3 matrix: symbol units -> canvas px (mirror about local y, rotate, scale, move)."""
    a = math.radians(angle_deg)
    c, s = math.cos(a) * scale, math.sin(a) * scale
    m = -1.0 if mirror else 1.0
    return np.array([[c * m, -s, center[0]], [s * m, c, center[1]]], dtype=np.float64)


def transform(pts: np.ndarray, M: np.ndarray) -> np.ndarray:
    return pts @ M[:, :2].T + M[:, 2]


def draw_polyline(canvas: np.ndarray, pts: np.ndarray, value: int, thickness: int, *, closed: bool = False,
                  filled: bool = False) -> None:
    ip = np.round(pts * (1 << SHIFT)).astype(np.int32).reshape(-1, 1, 2)
    if filled:
        cv2.fillPoly(canvas, [ip], int(value), lineType=cv2.LINE_AA, shift=SHIFT)
    cv2.polylines(canvas, [ip], closed, int(value), max(1, int(thickness)), lineType=cv2.LINE_AA, shift=SHIFT)


def draw(canvas: np.ndarray, sym: Symbol, M: np.ndarray, *, value: int = 255, thickness: int = 1
         ) -> tuple[float, float, float, float]:
    """Draw ``sym`` (ink ``value`` on a uint8 ink canvas) and return its pixel bbox."""
    boxes = []
    for p in sym.prims:
        q = transform(p.pts, M)
        draw_polyline(canvas, q, value, thickness, closed=p.closed, filled=p.filled)
        boxes.append(q)
    allp = np.concatenate(boxes)
    half = thickness / 2.0
    return (float(allp[:, 0].min() - half), float(allp[:, 1].min() - half),
            float(allp[:, 0].max() + half), float(allp[:, 1].max() + half))


def size_units(sym: Symbol) -> float:
    x0, y0, x1, y1 = sym.bbox
    return max(x1 - x0, y1 - y0)


def classes_with_symbols() -> list[str]:
    return sorted(by_class())


def find(cls: str, name: Optional[str] = None) -> Symbol:
    for s in library():
        if s.cls == cls and (name is None or s.name == name):
            return s
    raise KeyError(cls if name is None else f"{cls}/{name}")
