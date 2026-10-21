"""Helpers for test_synth.py (and for anyone evaluating against the synthetic truth)."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable, Iterator, Sequence

import numpy as np
import pymupdf

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"
Point = tuple[float, float]


def load_truth(name: str, directory: Path = GENERATED) -> dict:
    return json.loads((directory / f"{name}.truth.json").read_text(encoding="utf-8"))


def polyline_length(pts: Sequence[Sequence[float]]) -> float:
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def sample_along(pts: Sequence[Sequence[float]], step: float, margin: float = 0.0) -> Iterator[Point]:
    """Points every ``step`` pt along a polyline, skipping ``margin`` pt at both ends."""
    total = polyline_length(pts)
    s = margin
    while s <= total - margin:
        acc = 0.0
        for i in range(len(pts) - 1):
            L = math.dist(pts[i], pts[i + 1])
            if acc + L >= s:
                t = 0.0 if L == 0 else (s - acc) / L
                yield (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t)
                break
            acc += L
        s += step


def point_segment_distance(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def distance_to_polyline(p: Sequence[float], pts: Sequence[Sequence[float]]) -> float:
    return min(point_segment_distance(p, pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def bbox_center(b: Sequence[float]) -> Point:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def render_gray(page: pymupdf.Page, dpi: int) -> np.ndarray:
    """Display-space grayscale render (rows = y, cols = x)."""
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def dark_hits(img: np.ndarray, dpi: int, points: Iterable[Point], radius_px: int = 2,
              threshold: int = 215) -> tuple[int, int]:
    """(hits, total): how many display-space points have a dark pixel within ``radius_px``."""
    k = dpi / 72.0
    hits = total = 0
    h, w = img.shape
    for x, y in points:
        cx, cy = int(round(x * k)), int(round(y * k))
        if not (0 <= cx < w and 0 <= cy < h):
            continue
        total += 1
        win = img[max(0, cy - radius_px):cy + radius_px + 1, max(0, cx - radius_px):cx + radius_px + 1]
        if win.size and int(win.min()) < threshold:
            hits += 1
    return hits, total


def text_spans(page: pymupdf.Page) -> list[tuple[str, pymupdf.Rect]]:
    """All text spans with their bboxes in DISPLAY space."""
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                out.append((span["text"], pymupdf.Rect(span["bbox"]) * page.rotation_matrix))
    return out


class StrokeIndex:
    """Stroked line items of a page in DISPLAY space, with vectorised proximity queries."""

    def __init__(self, page: pymupdf.Page) -> None:
        m = page.rotation_matrix
        a_pts, b_pts, self.attrs = [], [], []
        for d in page.get_drawings():
            if d.get("color") is None:
                continue
            attr = {"width": round(d.get("width") or 0.0, 2), "color": tuple(round(c, 3) for c in d["color"]),
                    "dashes": d.get("dashes") or "", "layer": d.get("layer") or ""}
            for it in d["items"]:
                if it[0] == "l":
                    a, b = it[1] * m, it[2] * m
                    a_pts.append((a.x, a.y))
                    b_pts.append((b.x, b.y))
                    self.attrs.append(attr)
        self.a = np.array(a_pts, dtype=float).reshape(-1, 2)
        self.b = np.array(b_pts, dtype=float).reshape(-1, 2)
        self.lengths = np.hypot(*(self.b - self.a).T) if len(self.a) else np.zeros(0)

    def __len__(self) -> int:
        return len(self.attrs)

    def near(self, p: Sequence[float], tol: float = 0.6) -> list[int]:
        """Indices of line items passing within ``tol`` pt of ``p``."""
        if not len(self.a):
            return []
        d = self.b - self.a
        L2 = np.maximum((d * d).sum(axis=1), 1e-12)
        t = np.clip(((p[0] - self.a[:, 0]) * d[:, 0] + (p[1] - self.a[:, 1]) * d[:, 1]) / L2, 0.0, 1.0)
        qx = self.a[:, 0] + t * d[:, 0]
        qy = self.a[:, 1] + t * d[:, 1]
        return list(np.nonzero(np.hypot(qx - p[0], qy - p[1]) <= tol)[0])
