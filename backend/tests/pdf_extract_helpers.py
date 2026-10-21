"""Builders and pixel probes for ``test_pdf_extract.py``.

Every builder produces a small in-memory PDF; ``reopen`` round-trips it through bytes so
tests see exactly what an uploaded file looks like.
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Iterable, Optional, Sequence

import numpy as np
import pikepdf

try:
    import pdf_testkit as kit
except ImportError:  # tests/ became a package
    from tests import pdf_testkit as kit  # type: ignore[no-redef]

from app.pipeline import pdf_extract as pe
from app.pipeline.types import PageData

reopen = kit.reopen


def extract(page: "kit.Page", index: int = 0) -> PageData:
    """``pdf_extract.extract_page`` on a kit page (as the engine sees the saved file)."""
    with pe.PDF_LOCK:
        return pe.extract_page(page.engine(), index)


def save(doc: "kit.Document", path: Path) -> Path:
    doc.save(path)
    return Path(path)


def raw_page_doc(content: str | bytes, width: float = 600, height: float = 400, font: bool = False
                 ) -> "kit.Document":
    """A one-page document whose content stream is ``content``; returned reopened.

    With ``font=True`` the page resources define ``/F1`` as Helvetica.
    """
    doc = kit.Document()
    doc.new_page(width=width, height=height).set_contents(content, font=font)
    return reopen(doc)


def random_lines_content(n: int, width: float, height: float, seed: int = 0, length: float = 10.0) -> str:
    """Content stream with ``n`` separate stroked short lines (one path each)."""
    rng = random.Random(seed)
    ops = ["0 0 0 RG 0.5 w"]
    for _ in range(n):
        x, y = rng.uniform(5, width - length - 5), rng.uniform(5, height - 5)
        ops.append(f"{x:.2f} {y:.2f} m {x + length:.2f} {y:.2f} l S")
    return "\n".join(ops)


def draw_scene(page: "kit.Page") -> None:
    """Lines in several orientations, a rectangle, a bezier, a circle and text."""
    shape = page.new_shape()
    for p, q in [((40, 40), (240, 40)), ((40, 80), (40, 300)), ((80, 120), (220, 260)), ((300, 300), (460, 140))]:
        shape.draw_line(p, q)
        shape.finish(color=(0, 0, 0), width=1.5, close_path=False)
    shape.draw_rect((300, 40, 420, 100))
    shape.finish(color=(0, 0, 0), width=1.5)
    shape.draw_bezier((80, 340), (140, 280), (200, 390), (260, 330))
    shape.finish(color=(0, 0, 0), width=1.5, close_path=False)
    shape.draw_circle((500, 300), 30)
    shape.finish(color=(0, 0, 0), width=1.5)
    shape.commit()
    page.insert_text((300, 140), 'HWHW 2"V', fontsize=14)
    page.insert_text((560, 230), "UPWARD", fontsize=14, rotate=90)


def gray_render(page: "kit.Page", dpi: int) -> np.ndarray:
    """Render ``page`` (display space) as a 2-D uint8 grayscale array."""
    return page.get_pixmap(dpi=dpi, colorspace=kit.GRAY).array.copy()


def darkest_near(img: np.ndarray, x_pt: float, y_pt: float, dpi: int, radius_px: int = 1) -> int:
    """Darkest gray value in a small window around a display-space point."""
    s = dpi / 72.0
    cx, cy = int(round(x_pt * s)), int(round(y_pt * s))
    h, w = img.shape
    y0, y1 = max(0, cy - radius_px), min(h, cy + radius_px + 1)
    x0, x1 = max(0, cx - radius_px), min(w, cx + radius_px + 1)
    if y0 >= y1 or x0 >= x1:
        return 255
    return int(img[y0:y1, x0:x1].min())


def darkest_in_bbox(img: np.ndarray, bbox: Sequence[float], dpi: int, shrink: float = 0.0) -> int:
    """Darkest gray value inside a display-space bbox, optionally shrunk to its center part."""
    s = dpi / 72.0
    x0, y0, x1, y1 = bbox
    dx, dy = (x1 - x0) * shrink / 2, (y1 - y0) * shrink / 2
    xa, ya = int(np.floor((x0 + dx) * s)), int(np.floor((y0 + dy) * s))
    xb, yb = int(np.ceil((x1 - dx) * s)), int(np.ceil((y1 - dy) * s))
    region = img[max(0, ya) : max(0, yb), max(0, xa) : max(0, xb)]
    return int(region.min()) if region.size else 255


def scan_like_image(width_px: int, height_px: int, seed: int = 0) -> np.ndarray:
    """A grayscale 'scanned drawing': white paper with dark lines and speckle noise."""
    rng = np.random.default_rng(seed)
    img = np.full((height_px, width_px), 245, dtype=np.uint8)
    img += rng.integers(0, 8, size=img.shape, dtype=np.uint8)
    for _ in range(40):
        if rng.random() < 0.5:
            y = int(rng.integers(0, height_px))
            x0, x1 = sorted(rng.integers(0, width_px, size=2))
            img[max(0, y - 1) : y + 1, x0:x1] = 20
        else:
            x = int(rng.integers(0, width_px))
            y0, y1 = sorted(rng.integers(0, height_px, size=2))
            img[y0:y1, max(0, x - 1) : x + 1] = 20
    return img


def image_page_doc(
    width: float = 1224,
    height: float = 792,
    rects: Optional[Iterable[Sequence[float]]] = None,
    extra_content: Optional[str] = None,
) -> "kit.Document":
    """Image-only page(s) like a scanned set; ``rects`` are the image placements."""
    doc = kit.Document()
    page = doc.new_page(width=width, height=height)
    for i, rect in enumerate(rects or [page.rect]):
        page.insert_image(rect, scan_like_image(600, 400, seed=i))
    if extra_content:
        page.append_contents(extra_content)
    return reopen(doc)


def segments_polyline_distance(points: np.ndarray, segs: np.ndarray) -> np.ndarray:
    """Distance from each point (n, 2) to the nearest of the segments (m, 4)."""
    p = points[:, None, :]
    a, b = segs[None, :, :2], segs[None, :, 2:]
    ab = b - a
    denom = np.maximum((ab**2).sum(-1), 1e-12)
    t = np.clip(((p - a) * ab).sum(-1) / denom, 0, 1)
    closest = a + t[..., None] * ab
    return np.sqrt(((p - closest) ** 2).sum(-1)).min(axis=1)


def cubic(p0, p1, p2, p3, t: np.ndarray) -> np.ndarray:
    """Points of a cubic bezier at parameters ``t``."""
    P = np.asarray([p0, p1, p2, p3], dtype=float)
    t = np.asarray(t, dtype=float)[:, None]
    u = 1 - t
    return u**3 * P[0] + 3 * u**2 * t * P[1] + 3 * u * t**2 * P[2] + t**3 * P[3]


def add_raw_shx_annots(page: "kit.Page", specs: Sequence[tuple[str, Sequence[float]]]) -> None:
    """Attach AutoCAD-style "SHX Text" comments as raw annotation objects (fast).

    ``specs`` are ``(text, rect)`` with ``rect`` in PDF user space (y up).
    """
    pdf = page.doc.pdf
    refs = []
    for text, rect in specs:
        refs.append(pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Square, Rect=pikepdf.Array([float(v) for v in rect]),
            Contents=pikepdf.String(text), T=pikepdf.String("AutoCAD SHX Text"),
            Subj=pikepdf.String("AutoCAD SHX Text"), CA=0, F=4, BS=pikepdf.Dictionary(W=0), P=page.obj,
        )))
    page.obj.Annots = pikepdf.Array(refs)
    page.doc.changed()
