"""Synthetic training data for the symbol detector.

:func:`make_tile` draws one training tile at the model's working resolution: symbols from
:mod:`detector.symbols` at plan scales from 1/8" to 1/2" = 1'-0" (full-size or half-size
prints), rotated and mirrored, on drawing-like clutter — walls with door swings, solid and
dashed pipes (inline components sit on them), isometric lines, text, pipe labels, tag
ovals and hexagons, grid bubbles, dimension strings, equipment boxes, mechanical units with
fan rows, ductwork, diffusers, hatching and look-alike shapes (the hard negatives); plan
fixtures often sit against a wall — and then "scans" it: resampled as if scanned at
110-300 dpi, blur, uneven ink, noise, speckle, thresholding and JPEG. Boxes are exact
(transformed vector geometry).

:func:`truth_set_images` turns the synthetic raster sets with ground truth
(``set_raster``, and ``set_extended_raster`` when the generator has it) into labeled sheet
images at the model resolution, rendered through the app's own PDF engine.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

import cv2
import numpy as np

from app.pipeline.symbol_detector import DEFAULT_PX_PER_PT

from . import symbols as S
from .classes import normalize
from .dataset import LabeledImage

BACKEND = Path(__file__).resolve().parents[1]
GENERATED = BACKEND / "tests" / "fixtures" / "generated"

#: Plan scales (pt per ft on the full-size sheet) and how often they occur.
PLAN_SCALES = ((9.0, 3.0), (12.0, 1.0), (13.5, 3.0), (18.0, 4.0), (24.0, 1.0), (27.0, 1.0), (36.0, 1.0))
PRINT_FACTORS = ((0.5, 0.55), (1.0, 0.45))  # half-size 11x17 sets are common (the client's are)

PIPE_LABELS = ['2"CW', '3/4"HW', '1/2"HWR', '4"SAN', '3"W', '2"V', '(E)4"S', '1 1/2"G', '1"CD', '6"ST', '3/4"CW',
               '1 1/4"HW', '(E)2"V', '4"RL', '3"SD']
WORDS = ["TOILET", "MECH", "STOR", "CORRIDOR", "JAN", "OFFICE", "BREAK RM", "TYP.", "UP", "DN", "VTR", "SEE DETAIL",
         "3/P2.0", "RTU-1", "EF-2", "WH-1", "P-1", "L-2", "FD", "CO", "WC", "LV", "UR", "MEN", "WOMEN", "104", "112B",
         "CONNECT TO EXISTING", "ROUTE ABOVE CEILING", "1/4\" = 1'-0\"", "SCALE: NONE", "NOTES:", "ELEC", "A", "B", "3",
         "AFF", "INV EL", "12'-6\"", "4'-0\"", "MATCH LINE", "VENT THRU ROOF", "(E)", "TO SEWER"]
FONTS = (cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_PLAIN, cv2.FONT_HERSHEY_DUPLEX, cv2.FONT_HERSHEY_COMPLEX_SMALL)


@dataclass
class SynthConfig:
    size: int = 384  # output tile px (model resolution)
    px_per_pt: float = DEFAULT_PX_PER_PT
    ss: int = 2  # supersampling while drawing
    classes: Optional[Sequence[str]] = None  # None = every class with a symbol
    max_obj_px: float = 150.0  # largest symbol (keep below the inference tile overlap)
    min_obj_px: float = 7.0
    p_empty: float = 0.08
    p_legend: float = 0.07
    p_scan: float = 0.8
    clutter: float = 1.0  # clutter density multiplier
    extra: dict[str, Any] = field(default_factory=dict)


def _choice(rng: np.random.Generator, pairs: Sequence[tuple[float, float]]) -> float:
    vals, w = zip(*pairs)
    w = np.asarray(w, dtype=np.float64)
    return float(vals[int(rng.choice(len(vals), p=w / w.sum()))])


def _ink(rng: np.random.Generator, lo: int = 140) -> int:
    return int(rng.integers(lo, 256))


# ============================================================================ clutter
class _Painter:
    def __init__(self, cv: np.ndarray, rng: np.random.Generator, px_per_pt: float, print_f: float) -> None:
        self.cv = cv
        self.rng = rng
        self.k = px_per_pt  # canvas px per sheet pt (supersampled)
        self.pf = print_f
        self.H, self.W = cv.shape

    def th(self, pen_pt: Optional[float] = None) -> int:
        pen = pen_pt if pen_pt is not None else float(self.rng.uniform(0.25, 0.7))
        return max(1, int(round(pen * self.pf * self.k)))

    def line(self, a, b, value: int, th: int, dash: Optional[tuple[float, float]] = None) -> None:
        a, b = np.asarray(a, float), np.asarray(b, float)
        if dash is None:
            S.draw_polyline(self.cv, np.stack([a, b]), value, th)
            return
        L = float(np.linalg.norm(b - a))
        if L < 1:
            return
        u = (b - a) / L
        on, off = dash
        t = float(self.rng.uniform(0, on + off))
        while t < L:
            t1 = min(L, t + on)
            S.draw_polyline(self.cv, np.stack([a + u * t, a + u * t1]), value, th)
            t = t1 + off

    def text(self, s: str, org, cap_px: float, value: int, angle: int = 0, font: Optional[int] = None) -> tuple:
        font = FONTS[int(self.rng.integers(len(FONTS)))] if font is None else font
        scale = max(0.2, cap_px / 22.0) if font != cv2.FONT_HERSHEY_PLAIN else max(0.3, cap_px / 11.0)
        th = max(1, int(round(cap_px / 9)))
        (tw, tht), base = cv2.getTextSize(s, font, scale, th)
        patch = np.zeros((tht + base + 4, tw + 4), np.uint8)
        cv2.putText(patch, s, (2, tht + 2), font, scale, int(value), th, cv2.LINE_AA)
        if angle == 90:
            patch = np.rot90(patch)
        elif angle == 270:
            patch = np.rot90(patch, 3)
        x, y = int(org[0]), int(org[1])
        h, w = patch.shape
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.W, x + w), min(self.H, y + h)
        if x1 > x0 and y1 > y0:
            np.maximum(self.cv[y0:y1, x0:x1], patch[y0 - y:y1 - y, x0 - x:x1 - x], out=self.cv[y0:y1, x0:x1])
        return (x, y, x + w, y + h)

    def oval_tag(self, center, text: str, cap_px: float, value: int) -> tuple:
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = max(0.2, cap_px / 22.0)
        (tw, tht), _ = cv2.getTextSize(text, font, scale, 1)
        w, h = tw + cap_px * 1.4, cap_px * 1.9
        cx, cy = center
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        r = h / 2
        pts = []
        for a in np.linspace(-90, 90, 10):
            pts.append((cx + w / 2 - r + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))))
        for a in np.linspace(90, 270, 10):
            pts.append((cx - w / 2 + r + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))))
        S.draw_polyline(self.cv, np.asarray(pts), value, max(1, int(cap_px / 8)), closed=True)
        cv2.putText(self.cv, text, (int(cx - tw / 2), int(cy + tht / 2)), font, scale, int(value), 1, cv2.LINE_AA)
        return box


def _clutter(p: _Painter, n_scale: float, ft_px: float) -> None:
    rng, W, H = p.rng, p.W, p.H

    def n(lo: int, hi: int) -> int:
        return int(rng.integers(lo, max(lo, int(round(hi * n_scale))) + 1))

    # walls (double lines) with door openings and swings
    for _ in range(n(0, 4)):
        th = p.th(float(rng.uniform(0.35, 0.8)))
        gap = max(3.0, ft_px * float(rng.uniform(0.35, 0.8)))
        v = _ink(rng, 120)
        horiz = rng.random() < 0.5
        c = float(rng.uniform(0, H if horiz else W))
        a0, a1 = sorted(rng.uniform(-0.2, 1.2, 2) * (W if horiz else H))
        door = rng.random() < 0.35
        cuts = [(a0, a1)]
        if door and a1 - a0 > ft_px * 5:
            d0 = float(rng.uniform(a0, a1 - ft_px * 3))
            dw = ft_px * float(rng.uniform(2.5, 3.2))
            cuts = [(a0, d0), (d0 + dw, a1)]
            hinge = (d0, c) if horiz else (c, d0)
            r = dw
            sgn = 1 if rng.random() < 0.5 else -1
            angs = np.linspace(0, 90, 20)
            if horiz:
                pts = [(hinge[0] + r * math.cos(math.radians(t)), c + sgn * r * math.sin(math.radians(t))) for t in angs]
                leaf = [(d0, c), (d0, c + sgn * r)]
            else:
                pts = [(c + sgn * r * math.sin(math.radians(t)), hinge[1] + r * math.cos(math.radians(t))) for t in angs]
                leaf = [(c, d0), (c + sgn * r, d0)]
            S.draw_polyline(p.cv, np.asarray(pts), v, max(1, th - 1))
            S.draw_polyline(p.cv, np.asarray(leaf), v, th)
        for s0, s1 in cuts:
            for off in (0.0, gap):
                if horiz:
                    p.line((s0, c + off), (s1, c + off), v, th)
                else:
                    p.line((c + off, s0), (c + off, s1), v, th)
    # grid lines + bubbles
    if rng.random() < 0.25:
        v = _ink(rng, 100)
        x = float(rng.uniform(0, W))
        p.line((x, 0), (x, H), v, 1, dash=(p.k * 10, p.k * 3))
        r = p.k * p.pf * float(rng.uniform(7, 12))
        cy = float(rng.uniform(r, H - r))
        S.draw_polyline(p.cv, S._ellipse_pts(x - r, cy - r, x + r, cy + r), v, p.th(0.5), closed=True)
        p.text(str(rng.choice(list("ABCDEFG12345"))), (x - r / 2, cy - r / 2), r * 0.9, v)
    # pipes: orthogonal polylines, some dashed, some isometric
    for _ in range(n(1, 7)):
        v = _ink(rng, 150)
        th = p.th(float(rng.uniform(0.35, 1.2)))
        dash = None
        if rng.random() < 0.3:
            dash = (p.k * p.pf * float(rng.uniform(4, 10)), p.k * p.pf * float(rng.uniform(1.5, 4)))
        pt = np.array([rng.uniform(0, W), rng.uniform(0, H)])
        iso = rng.random() < 0.15
        for _seg in range(int(rng.integers(1, 5))):
            if iso:
                ang = math.radians(float(rng.choice([30, 150, 210, 330, 90, 270])))
            else:
                ang = math.radians(float(rng.choice([0, 90, 180, 270])))
            L = float(rng.uniform(0.15, 1.0)) * max(W, H)
            q = pt + L * np.array([math.cos(ang), math.sin(ang)])
            p.line(pt, q, v, th, dash)
            if rng.random() < 0.3:  # tee branch
                m = pt + (q - pt) * float(rng.uniform(0.2, 0.8))
                b = ang + math.pi / 2 * (1 if rng.random() < 0.5 else -1)
                p.line(m, m + float(rng.uniform(20, 120)) * np.array([math.cos(b), math.sin(b)]), v, th, dash)
            pt = q
    # text, pipe labels, notes
    for _ in range(n(2, 14)):
        v = _ink(rng, 130)
        s = str(rng.choice(PIPE_LABELS if rng.random() < 0.4 else WORDS))
        cap = p.k * p.pf * float(rng.uniform(3.5, 9.0))
        p.text(s, (rng.uniform(-20, W), rng.uniform(-10, H)), cap, v, angle=int(rng.choice([0, 0, 0, 90, 270])))
    # tag ovals / hexagons (fixture tags are NOT symbols)
    for _ in range(n(0, 3)):
        v = _ink(rng, 140)
        cap = p.k * p.pf * float(rng.uniform(4.0, 7.0))
        p.oval_tag((rng.uniform(0, W), rng.uniform(0, H)), str(rng.choice(["WC", "LV", "FD", "P-1", "WH-1", "UR",
                                                                          "CO", "1", "HU", "RTU"])), cap, v)
    # hexagon tags with a divider (equipment: RTU / 1, HU / 1, keyed notes)
    for _ in range(n(0, 2)):
        v = _ink(rng, 140)
        c = rng.uniform(0, [W, H])
        r = p.k * p.pf * float(rng.uniform(6.0, 11.0))
        hexa = np.array([[c[0] + r * math.cos(math.radians(a)), c[1] + r * 0.62 * math.sin(math.radians(a))]
                         for a in range(0, 360, 60)])
        S.draw_polyline(p.cv, hexa, v, p.th(0.5), closed=True)
        if rng.random() < 0.6:
            p.line((c[0] - r * 0.9, c[1]), (c[0] + r * 0.9, c[1]), v, 1)
            p.text(str(rng.choice(["RTU", "HU", "EF", "WH", "CU"])), (c[0] - r * 0.55, c[1] - r * 0.55), r * 0.4, v)
            p.text(str(rng.choice(["1", "2", "3"])), (c[0] - r * 0.15, c[1] + r * 0.05), r * 0.4, v)
        else:
            p.text(str(rng.choice(["1", "2", "3", "4", "5"])), (c[0] - r * 0.25, c[1] - r * 0.3), r * 0.6, v)
    # mechanical equipment: a unit outline with a row of fan circles (often with a line through:
    # NOT expansion tanks), ductwork (double lines with transitions) and square / round diffusers
    if rng.random() < 0.3 * n_scale:
        v = _ink(rng, 130)
        d = ft_px * float(rng.uniform(1.6, 3.2))
        nf = int(rng.integers(2, 5))
        x, y = rng.uniform(-d, W - d), rng.uniform(-d, H - d)
        S.draw_polyline(p.cv, np.array([[x, y], [x + d * (nf + 0.6), y], [x + d * (nf + 0.6), y + d * 1.4],
                                        [x, y + d * 1.4]]), v, p.th(), closed=True)
        line = rng.random() < 0.7
        for f in range(nf):
            cx, cy, r = x + d * (0.8 + f), y + d * 0.7, d * 0.42
            S.draw_polyline(p.cv, S._ellipse_pts(cx - r, cy - r, cx + r, cy + r), v, p.th(), closed=True)
            if line:
                p.line((cx - r, cy), (cx + r, cy), v, 1)
    for _ in range(n(0, 2) if rng.random() < 0.35 else 0):
        v = _ink(rng, 110)
        horiz = rng.random() < 0.5
        wd = ft_px * float(rng.uniform(0.8, 2.5))
        c = float(rng.uniform(0, H if horiz else W))
        a0, a1 = sorted(rng.uniform(-0.2, 1.2, 2) * (W if horiz else H))
        for off in (0.0, wd):
            if horiz:
                p.line((a0, c + off), (a1, c + off), v, p.th(0.5))
            else:
                p.line((c + off, a0), (c + off, a1), v, p.th(0.5))
    for _ in range(n(0, 2) if rng.random() < 0.3 else 0):
        v = _ink(rng, 120)
        c = rng.uniform(0, [W, H])
        r = ft_px * float(rng.uniform(0.6, 1.2))
        if rng.random() < 0.6:  # square diffuser: square, inner square, diagonals
            for q in (1.0, 0.55):
                S.draw_polyline(p.cv, np.array([[c[0] - r * q, c[1] - r * q], [c[0] + r * q, c[1] - r * q],
                                                [c[0] + r * q, c[1] + r * q], [c[0] - r * q, c[1] + r * q]]),
                                v, 1, closed=True)
            p.line((c[0] - r, c[1] - r), (c[0] + r, c[1] + r), v, 1)
            p.line((c[0] + r, c[1] - r), (c[0] - r, c[1] + r), v, 1)
        else:  # round diffuser: concentric circles
            for q in (1.0, 0.6, 0.25):
                S.draw_polyline(p.cv, S._ellipse_pts(c[0] - r * q, c[1] - r * q, c[0] + r * q, c[1] + r * q), v, 1,
                                closed=True)
    # dimension strings
    for _ in range(n(0, 2)):
        v = _ink(rng, 120)
        y = float(rng.uniform(0, H))
        x0, x1 = sorted(rng.uniform(0, W, 2))
        p.line((x0, y), (x1, y), v, 1)
        t = p.k * p.pf * 3
        for x in (x0, x1):
            p.line((x - t, y + t), (x + t, y - t), v, 1)
            p.line((x, y - 2 * t), (x, y + 2 * t), v, 1)
        p.text(str(rng.choice(["12'-6\"", "4'-0\"", "8'-2 1/2\"", "20'-0\""])), ((x0 + x1) / 2 - 20, y - 4 * t),
               p.k * p.pf * 5, v)
    # equipment boxes (RTU with an X), hatching, logos, look-alike primitives
    for _ in range(n(0, 2)):
        v = _ink(rng, 120)
        w, h = rng.uniform(25, 160, 2)
        x, y = rng.uniform(-20, W), rng.uniform(-20, H)
        S.draw_polyline(p.cv, np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]]), v, p.th(), closed=True)
        if rng.random() < 0.6:
            p.line((x, y), (x + w, y + h), v, 1)
            p.line((x + w, y), (x, y + h), v, 1)
        if rng.random() < 0.5:
            p.text(str(rng.choice(["RTU-1", "EF-2", "AHU", "CU-1", "ELEC", "LOGO"])), (x + 3, y + h / 2),
                   p.k * p.pf * 6, v)
    if rng.random() < 0.2:
        v = _ink(rng, 100)
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        w, h = rng.uniform(30, 150, 2)
        step = float(rng.uniform(4, 10))
        for t in np.arange(0, w + h, step):
            p.line((x + min(t, w), y + max(0, t - w)), (x + max(0, t - h), y + min(t, h)), v, 1)
    for _ in range(n(0, 3)):
        v = _ink(rng, 120)
        c = rng.uniform(0, [W, H])
        r = float(rng.uniform(3, 30))
        kind = int(rng.integers(4))
        if kind == 0:
            S.draw_polyline(p.cv, S._ellipse_pts(c[0] - r, c[1] - r, c[0] + r, c[1] + r), v, p.th(), closed=True)
        elif kind == 1:
            S.draw_polyline(p.cv, np.array([[c[0] - r, c[1] - r], [c[0] + r, c[1] - r], [c[0] + r, c[1] + r],
                                            [c[0] - r, c[1] + r]]), v, p.th(), closed=True)
        elif kind == 2:  # north arrow / triangle
            S.draw_polyline(p.cv, np.array([[c[0], c[1] - r], [c[0] + r * 0.6, c[1] + r], [c[0] - r * 0.6, c[1] + r]]),
                            v, p.th(), closed=True, filled=rng.random() < 0.5)
        else:  # leader with an arrowhead
            q = c + rng.uniform(-80, 80, 2)
            p.line(c, q, v, 1)
            S.draw_polyline(p.cv, np.array([c, c + [4, 2], c + [2, 4]]), v, 1, closed=True, filled=True)


# ============================================================================ scan simulation
def scan(ink: np.ndarray, rng: np.random.Generator, p_scan: float = 0.8) -> np.ndarray:
    """Ink image (float 0..1) -> gray uint8 page, optionally degraded like a scan."""
    h, w = ink.shape
    if rng.random() >= p_scan:
        return np.clip(255.0 * (1.0 - ink), 0, 255).astype(np.uint8)
    r = float(rng.uniform(110, 300)) / 150.0
    img = ink
    if abs(r - 1) > 0.05:
        img = cv2.resize(img, (max(8, round(w * r)), max(8, round(h * r))),
                         interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_LINEAR)
    bilevel = rng.random() < 0.25  # thresholded scan: keep the optical blur small or thin lines vanish
    sigma = float(rng.uniform(0.0, 0.5 if bilevel else 1.1)) * max(r, 1.0)
    if sigma > 0.25:
        img = cv2.GaussianBlur(img, (0, 0), sigma)
    img = img * float(rng.uniform(0.7, 1.0))
    if rng.random() < 0.5:  # uneven ink / toner
        low = cv2.resize(rng.uniform(0.75, 1.0, (4, 4)).astype(np.float32), (img.shape[1], img.shape[0]),
                         interpolation=cv2.INTER_CUBIC)
        img = img * low
    img = img + rng.normal(0, float(rng.uniform(0.0, 0.06)), img.shape).astype(np.float32)
    if rng.random() < 0.3:  # speckle
        m = rng.random(img.shape) < float(rng.uniform(0.0002, 0.002))
        img[m] = float(rng.uniform(0.5, 1.0))
    if bilevel:
        t = float(rng.uniform(0.12, 0.3))
        img = (img > t).astype(np.float32) * float(rng.uniform(0.85, 1.0))
    paper = float(rng.uniform(0.86, 1.0)) * 255.0
    gray = np.clip(paper * (1.0 - np.clip(img, 0, 1)), 0, 255).astype(np.uint8)
    if rng.random() < 0.85:
        q = int(rng.integers(20, 92))
        ok, buf = cv2.imencode(".jpg", gray, [cv2.IMWRITE_JPEG_QUALITY, q])
        if ok:
            gray = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    if gray.shape != (h, w):
        gray = cv2.resize(gray, (w, h), interpolation=cv2.INTER_AREA if r > 1 else cv2.INTER_LINEAR)
    return gray


# ============================================================================ tiles
def _place_ok(b: Sequence[float], placed: list[Sequence[float]], margin: float) -> bool:
    for q in placed:
        if b[0] < q[2] + margin and q[0] < b[2] + margin and b[1] < q[3] + margin and q[1] < b[3] + margin:
            return False
    return True


def make_tile(rng: np.random.Generator, cfg: SynthConfig = SynthConfig()) -> LabeledImage:
    """One synthetic training tile (gray uint8) with its symbol boxes."""
    ss, size = cfg.ss, cfg.size
    C = size * ss
    k = cfg.px_per_pt * ss  # canvas px per sheet pt
    cv = np.zeros((C, C), np.uint8)
    print_f = _choice(rng, PRINT_FACTORS)
    ppf = _choice(rng, PLAN_SCALES)
    ft_px = ppf * print_f * k * float(rng.uniform(0.85, 1.2))
    pt_px = print_f * k * float(rng.uniform(0.75, 1.35))
    painter = _Painter(cv, rng, k, print_f)
    lib = S.by_class()
    classes = [c for c in (cfg.classes or sorted(lib)) if c in lib]
    _clutter(painter, cfg.clutter, ft_px)

    boxes: list[tuple[float, float, float, float]] = []
    labels: list[str] = []
    ignore: list[tuple[float, float, float, float]] = []
    legend = rng.random() < cfg.p_legend
    n_sym = 0 if rng.random() < cfg.p_empty else int(rng.integers(1, 8))
    if legend:
        n_sym = int(rng.integers(3, 8))
    lx, ly = float(rng.uniform(4, C * 0.3)), float(rng.uniform(4, C * 0.2))
    for i in range(n_sym * 3):
        if len(labels) >= n_sym:
            break
        cls = classes[int(rng.integers(len(classes)))]
        variants = lib[cls]
        sym = variants[int(rng.integers(len(variants)))]
        unit = ft_px if sym.unit == "ft" else pt_px
        if legend:  # legend sheets draw every symbol at one size
            unit = (40.0 * ss * float(rng.uniform(0.6, 1.2))) / max(S.size_units(sym), 1e-6)
        ext = S.size_units(sym) * unit
        lo, hi = cfg.min_obj_px * ss, cfg.max_obj_px * ss
        if ext > hi:
            unit *= hi / ext * float(rng.uniform(0.7, 1.0))
        elif ext < lo:
            unit *= lo / max(ext, 1e-6) * float(rng.uniform(1.0, 1.3))
        if legend:
            angle, mirror = 0.0, False
            center = (lx + 30 * ss, ly)
        else:
            angle = float(rng.choice([0, 90, 180, 270])) + float(rng.normal(0, 1.0))
            if rng.random() < 0.15:
                angle = float(rng.uniform(0, 360))
            mirror = bool(rng.random() < 0.5)
            center = (float(rng.uniform(0, C)), float(rng.uniform(0, C)))
        M = S.affine(unit, angle, mirror, center)
        pts = np.concatenate([S.transform(pr.pts, M) for pr in sym.prims])
        b = (pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max())
        inside = b[0] >= 1 and b[1] >= 1 and b[2] <= C - 1 and b[3] <= C - 1
        partial = not inside and rng.random() < 0.15 and b[2] > 0 and b[3] > 0 and b[0] < C and b[1] < C
        if not inside and not partial:
            continue
        if not _place_ok(b, boxes + ignore, 3.0 * ss):
            continue
        if legend:  # wipe the spot and write the description next to it
            cv[max(0, int(b[1]) - 4):int(b[3]) + 4, max(0, int(b[0]) - 4):int(b[2]) + 4] = 0
            painter.text(cls.replace("_", " ").upper(), (b[2] + 12 * ss, (b[1] + b[3]) / 2 - 6 * ss),
                         painter.k * 5 * print_f, _ink(rng, 160))
            ly = b[3] + float(rng.uniform(10, 30)) * ss
        value = _ink(rng, 200)
        th = max(ss if rng.random() < 0.7 else 1, painter.th(float(rng.uniform(0.3, 0.6))))
        if sym.on_pipe and not legend:  # the pipe runs through the component
            a = math.radians(angle)
            u = np.array([math.cos(a), math.sin(a)])
            c = np.asarray(center)
            painter.line(c - u * float(rng.uniform(15, 200)) * ss, c + u * float(rng.uniform(15, 200)) * ss,
                         _ink(rng, 150), painter.th(float(rng.uniform(0.35, 1.0))))
        elif not legend and sym.unit == "ft" and rng.random() < 0.55:
            # against a wall: plan fixtures are drawn with their back (local min y) on the wall line
            y0w = float(sym.bbox[1])
            t_ft = float(rng.uniform(0.35, 0.7))
            span = float(rng.uniform(2.0, 12.0))
            wv, wth = _ink(rng, 150), painter.th(float(rng.uniform(0.35, 0.8)))
            for yy in (y0w, y0w - t_ft):
                a = S.transform(np.array([[-span, yy], [span, yy]]), M)
                painter.line(a[0], a[1], wv, wth)
            if rng.random() < 0.5:  # and a pipe from the fixture into the wall
                a = S.transform(np.array([[0.0, 0.0], [0.0, y0w - t_ft - float(rng.uniform(0.5, 4.0))]]), M)
                painter.line(a[0], a[1], _ink(rng, 150), painter.th(0.6))
        elif not legend and rng.random() < 0.5:  # a pipe stub to the fixture
            c = np.asarray(center)
            d = np.array([[1, 0], [0, 1], [-1, 0], [0, -1]][int(rng.integers(4))], dtype=float)
            painter.line(c, c + d * float(rng.uniform(30, 250)) * ss, _ink(rng, 150), painter.th(0.6))
        if not legend:
            cv[max(0, int(b[1])):int(b[3]) + 1, max(0, int(b[0])):int(b[2]) + 1] //= int(rng.choice([1, 1, 2, 4]))
        bb = S.draw(cv, sym, M, value=value, thickness=th)
        if partial:
            ignore.append(bb)
            continue
        boxes.append(bb)
        labels.append(cls)
        if not legend and rng.random() < 0.4:  # its tag next to it
            painter.oval_tag((bb[2] + rng.uniform(10, 40) * ss, bb[1] - rng.uniform(5, 30) * ss),
                             str(rng.choice(["WC", "LV", "FD", "CO", "UR", "1", "2", "P-1"])),
                             painter.k * print_f * float(rng.uniform(4.0, 6.5)), _ink(rng, 150))
    ink = cv2.resize(cv, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    gray = scan(ink, rng, cfg.p_scan)
    f = 1.0 / ss
    out_boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4) * f
    out_ignore = np.asarray(ignore, dtype=np.float64).reshape(-1, 4) * f
    out_boxes = out_boxes.clip(0, size)
    out_ignore = out_ignore.clip(0, size)
    return LabeledImage(gray, out_boxes, labels, out_ignore, "synthetic")


# ============================================================================ synthetic raster sets
def truth_paths(name: str, generated: Path = GENERATED) -> Optional[tuple[Path, Path]]:
    pdf, truth = generated / f"{name}.pdf", generated / f"{name}.truth.json"
    return (pdf, truth) if pdf.is_file() and truth.is_file() else None


def _page_items(page: dict[str, Any]) -> tuple[list[tuple[list[float], str]], list[list[float]]]:
    """(labels, ignore boxes) of one truth page, in display pt."""
    views = {v.get("index"): v.get("kind") for v in page.get("views", [])}
    labels, ignore = [], []
    for f in page.get("fixtures", []):
        b = f.get("bbox")
        if not b:
            continue
        cls = normalize(f.get("type"))
        # fixtures in riser views are only their tag (no symbol); detail views may differ
        if cls is None or not f.get("counted", True) or views.get(f.get("view_index")) in ("riser", "detail"):
            ignore.append(list(b))
        else:
            labels.append((list(b), cls))
    extra = page.get("extra") or {}
    for key in ("components", "inline_components"):
        for c in list(page.get(key) or []) + list(extra.get(key) or []):
            b = c.get("bbox")
            cls = normalize(c.get("type") or c.get("kind"))
            if not b:
                continue
            (labels.append((list(b), cls)) if cls else ignore.append(list(b)))
    return labels, ignore


def truth_set_images(name: str, sheets: Optional[Sequence[str]] = None, *, px_per_pt: float = DEFAULT_PX_PER_PT,
                     generated: Path = GENERATED) -> list[LabeledImage]:
    """Sheets of a generated set with ground truth as labeled images at ``px_per_pt``
    (``sheets``: sheet numbers to keep; None = all). [] if the set is not generated."""
    paths = truth_paths(name, generated)
    if paths is None:
        return []
    from app.pipeline import pdf_engine

    pdf_path, truth_path = paths
    truth = json.loads(truth_path.read_text())
    out = []
    with pdf_engine.PDF_LOCK:
        doc = pdf_engine.PdfFile(str(pdf_path))
        for page in truth.get("pages", []):
            num = page.get("sheet_number")
            if sheets is not None and num not in sheets:
                continue
            gray = doc.load_page(int(page["index"])).render(px_per_pt * 72.0, gray=True)
            labels, ignore = _page_items(page)
            boxes = np.asarray([b for b, _ in labels], dtype=np.float64).reshape(-1, 4) * px_per_pt
            out.append(LabeledImage(np.ascontiguousarray(gray), boxes, [c for _, c in labels],
                                    np.asarray(ignore, dtype=np.float64).reshape(-1, 4) * px_per_pt,
                                    f"{name}:{num}", {"set": name, "sheet": num, "sheet_type": page.get("sheet_type"),
                                                       "px_per_pt": px_per_pt}))
    return out
