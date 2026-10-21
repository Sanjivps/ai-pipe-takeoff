"""Per-sheet and per-view drawing contexts.

:class:`SheetContext` owns the canvas, the page truth and the random sources of one
sheet. :class:`ViewContext` wraps one viewport: it converts model coordinates to sheet
space, tracks the view extent, registers obstacles for annotation layout, holds the
view's pipe :class:`~.network.Network` and, on :meth:`ViewContext.finish`, lays out
tags and labels, renders the network and records everything as ground truth.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from .canvas import Canvas, text_geometry
from .geom import BBox, Pt, bbox_of, bbox_union, inflate
from .layout import HARD, SOFT, Obstacles
from .model import FixtureRec, View, ViewKind
from .network import LABEL_SIZE, Network
from .styles import Pen, RenderOptions
from .truth import PageTruth


class SheetContext:
    def __init__(self, cv: Canvas, truth: PageTruth, width: float, height: float, seed: int) -> None:
        self.cv = cv
        self.opts: RenderOptions = cv.opts
        self.truth = truth
        self.width = width  # sheet space (before half-size scale)
        self.height = height
        # Layout randomness depends only on the sheet, never on the variant.
        self.rng = random.Random(seed)
        self.views: list[ViewContext] = []

    def pen(self, role: str) -> Pen:
        return self.opts.pen(role)

    def view(self, title: str, kind: ViewKind, origin: Pt, *, number: Optional[str] = None,
             scale_text: Optional[str] = None, pts_per_ft: Optional[float] = None, iso_unit: float = 0.0,
             label_size: float = LABEL_SIZE) -> "ViewContext":
        v = View(index=len(self.truth.views), title=title, kind=kind, origin=origin, number=number,
                 scale_text=scale_text, pts_per_ft=pts_per_ft, iso_unit=iso_unit)
        self.truth.views.append(v)
        vc = ViewContext(self, v, label_size)
        self.views.append(vc)
        return vc

    def text(self, pos: Pt, s: str, size: float, **kw) -> BBox:
        return self.cv.text(pos, s, size, **kw)


@dataclass
class _TagRequest:
    text: str
    target: BBox  # sheet bbox the tag refers to
    fixture: Optional[FixtureRec]
    shape: str = "oval"  # oval | hexagon | circle
    second: Optional[str] = None  # second line (hexagon tags like HU / 1)
    prefer: Optional[str] = None  # preferred side: N S E W NE NW SE SW
    max_dist: float = 34.0
    bbox_from_tag: bool = False  # riser views: the fixture IS its tag (no plan symbol)


class ViewContext:
    def __init__(self, sheet: SheetContext, view: View, label_size: float) -> None:
        self.sheet = sheet
        self.cv = sheet.cv
        self.opts = sheet.opts
        self.view = view
        self.obs = Obstacles()
        self.net = Network(view, random.Random(sheet.rng.random()), label_size)
        self._tags: list[_TagRequest] = []
        self._boxes: list[BBox] = []
        self._post: list[Callable[[], None]] = []
        self.fixtures: list[FixtureRec] = []

    # ------------------------------------------------------------------ helpers
    def P(self, m: Sequence[float]) -> Pt:
        return self.view.P(m)

    def L(self, feet: float) -> float:
        return self.view.L(feet)

    def pen(self, role: str) -> Pen:
        return self.opts.pen(role)

    def track(self, b: BBox) -> None:
        self._boxes.append(b)

    def track_pts(self, pts: Sequence[Pt]) -> None:
        if pts:
            self._boxes.append(bbox_of(pts))

    # ------------------------------------------------------------------ drawing (sheet space)
    def poly(self, pts: Sequence[Pt], role: str, *, closed: bool = False, obstacle: float = 0.0,
             fill: Optional[Sequence[float]] = None) -> None:
        self.cv.polyline(pts, self.pen(role), closed=closed, fill=fill)
        self.track_pts(pts)
        if obstacle:
            self.obs.add_polyline(list(pts) + ([pts[0]] if closed else []), obstacle)

    def segs(self, segs: Sequence[tuple[Pt, Pt]], role: str, obstacle: float = 0.0) -> None:
        self.cv.lines(segs, self.pen(role))
        for a, b in segs:
            self.track_pts([a, b])
            if obstacle:
                self.obs.add_polyline([a, b], obstacle)

    def circle(self, c: Pt, r: float, role: str, *, obstacle: float = 0.0,
               fill: Optional[Sequence[float]] = None) -> None:
        self.cv.circle(c, r, self.pen(role), fill=fill)
        b = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
        self.track(b)
        if obstacle:
            self.obs.add_box(b, obstacle)

    def oval(self, b: BBox, role: str, *, obstacle: float = 0.0) -> None:
        self.cv.oval(b, self.pen(role))
        self.track(b)
        if obstacle:
            self.obs.add_box(b, obstacle)

    def arc(self, c: Pt, r: float, a0: float, a1: float, role: str, obstacle: float = 0.0) -> None:
        self.cv.arc(c, r, a0, a1, self.pen(role))
        self.track((c[0] - r, c[1] - r, c[0] + r, c[1] + r))
        if obstacle:
            from .geom import arc_points
            self.obs.add_polyline(arc_points(c, r, a0, a1), obstacle)

    def text(self, pos: Pt, s: str, size: float, *, obstacle: float = HARD, **kw) -> BBox:
        b = self.cv.text(pos, s, size, **kw)
        self.track(b)
        if obstacle:
            self.obs.add_box(inflate(b, 1.0), obstacle)
        return b

    # ------------------------------------------------------------------ model space
    def mpoly(self, pts: Sequence[Sequence[float]], role: str, **kw) -> None:
        self.poly([self.P(p) for p in pts], role, **kw)

    def mline(self, a: Sequence[float], b: Sequence[float], role: str, **kw) -> None:
        self.poly([self.P(a), self.P(b)], role, **kw)

    def mrect(self, x0: float, y0: float, x1: float, y1: float, role: str, **kw) -> None:
        self.poly([self.P((x0, y0)), self.P((x1, y0)), self.P((x1, y1)), self.P((x0, y1))], role, closed=True, **kw)

    # ------------------------------------------------------------------ fixtures / tags
    def add_fixture(self, rec: FixtureRec, tag: Optional[str], *, prefer: Optional[str] = None,
                    shape: str = "oval", second: Optional[str] = None, max_dist: float = 34.0) -> FixtureRec:
        self.fixtures.append(rec)
        self.obs.add_box(rec.bbox, HARD)
        if tag:
            self._tags.append(_TagRequest(tag, rec.bbox, rec, shape, second, prefer, max_dist))
        return rec

    def tag_fixture(self, ftype: str, tag: str, at: Pt, *, prefer: Optional[str] = None,
                    max_dist: float = 34.0) -> FixtureRec:
        """A fixture shown only by its tag next to a pipe end (isometric riser diagrams).
        Its truth bbox becomes the tag bbox."""
        anchor = (at[0] - 2.0, at[1] - 2.0, at[0] + 2.0, at[1] + 2.0)
        rec = FixtureRec(type=ftype, tag=tag, bbox=anchor, view_index=self.view.index)
        self.fixtures.append(rec)
        self._tags.append(_TagRequest(tag, anchor, rec, "oval", None, prefer, max_dist, bbox_from_tag=True))
        return rec

    def tag(self, text: str, target: BBox, *, prefer: Optional[str] = None, shape: str = "oval",
            second: Optional[str] = None, max_dist: float = 34.0) -> None:
        """A tag that is not a counted fixture (equipment such as RTU, notes...)."""
        self._tags.append(_TagRequest(text, target, None, shape, second, prefer, max_dist))

    def after_layout(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` after labels/tags are placed (e.g. keyed notes that must avoid them)."""
        self._post.append(fn)

    # ------------------------------------------------------------------ finish
    def finish(self) -> None:
        from .symbols import place_and_draw_tag  # local import: symbols depends on this module

        self.net.register_obstacles(self.obs)
        for req in self._tags:
            tb = place_and_draw_tag(self, req.text, req.target, shape=req.shape, second=req.second,
                                    prefer=req.prefer, max_dist=req.max_dist)
            if req.fixture is not None:
                req.fixture.tag_bbox = tb
                if req.bbox_from_tag:
                    req.fixture.bbox = tb
        self.sheet.truth.warnings.extend(self.net.place_labels(self.obs))
        self.net.draw(self.cv)
        for r in self.net.runs:
            self.track_pts(self.net.sheet_pts(r))
            for lab in r.labels:
                if lab.bbox:
                    self.track(lab.bbox)
        for fn in self._post:
            fn()
        if self.view.extent is None:
            self.view.extent = bbox_union(self._boxes)
        self.sheet.truth.networks.append(self.net)
        self.sheet.truth.fixtures.extend(self.fixtures)
