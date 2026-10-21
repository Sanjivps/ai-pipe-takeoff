"""Hand-built PageData / TextSpan factories for label tests (no PDF needed).

Spans are laid out like the PDF engine reports them: an axis-aligned bbox (display space,
y down) around the rotated text box, line height 1.2 x font size with the baseline at
75% of it, an average glyph advance of 0.6 x font size.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

from app.pipeline.types import PageData, TextSpan

CHAR_W = 0.6  # average advance width, in font sizes
ASC = 0.9  # ascent above the baseline, in font sizes
DESC = 0.3  # descent below the baseline, in font sizes


def text_len(text: str, size: float) -> float:
    return len(text) * CHAR_W * size


def frame(angle: float) -> tuple[float, float, float, float]:
    """(dx, dy, nx, ny): reading direction and downward normal on screen for a text angle."""
    a = math.radians(angle)
    return math.cos(a), -math.sin(a), math.sin(a), math.cos(a)


def make_span(sid: int, text: str, x: float, y: float, size: float = 6.0, angle: float = 0.0) -> TextSpan:
    """A span whose baseline starts at display point (x, y)."""
    dx, dy, nx, ny = frame(angle)
    L = text_len(text, size)
    xs, ys = [], []
    for u in (0.0, L):
        for v in (-ASC * size, DESC * size):
            xs.append(x + u * dx + v * nx)
            ys.append(y + u * dy + v * ny)
    return TextSpan(id=sid, text=text, bbox=(min(xs), min(ys), max(xs), max(ys)), size=size, angle=angle)


class SpanFactory:
    """Allocates span ids and lays pieces out along a baseline."""

    def __init__(self) -> None:
        self.spans: list[TextSpan] = []

    def add(self, text: str, x: float, y: float, size: float = 6.0, angle: float = 0.0) -> TextSpan:
        sp = make_span(len(self.spans), text, x, y, size, angle)
        self.spans.append(sp)
        return sp

    def line(
        self,
        pieces: Sequence[str],
        x: float,
        y: float,
        size: float = 6.0,
        angle: float = 0.0,
        gaps_em: float | Sequence[float] = 0.3,
    ) -> list[TextSpan]:
        """Lay ``pieces`` out one after another with ``gaps_em`` (font sizes) between them."""
        dx, dy, _, _ = frame(angle)
        gaps = [gaps_em] * len(pieces) if isinstance(gaps_em, (int, float)) else list(gaps_em)
        out: list[TextSpan] = []
        u = 0.0
        for i, p in enumerate(pieces):
            out.append(self.add(p, x + u * dx, y + u * dy, size, angle))
            u += text_len(p, size) + (gaps[i] if i < len(gaps) else 0.3) * size
        return out

    def page(self, width: float = 1224.0, height: float = 792.0) -> PageData:
        return make_page(self.spans, width, height)


def make_page(spans: Iterable[TextSpan], width: float = 1224.0, height: float = 792.0) -> PageData:
    return PageData(
        index=0,
        width=width,
        height=height,
        rotation=0,
        has_vector=True,
        is_raster=False,
        image="pages/page_000.png",
        image_dpi=150,
        thumb="pages/thumb_000.png",
        texts=list(spans),
    )
