"""Factories for takeoff / export tests: terse builders for the API schema objects."""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

try:
    import pdf_testkit as kit
except ImportError:  # tests/ became a package
    from tests import pdf_testkit as kit  # type: ignore[no-redef]
from app.schemas import (
    FittingOut,
    FixtureOut,
    PipeOut,
    ProjectSettings,
    ScaleOut,
    SheetOut,
    ViewOut,
)

_ids = itertools.count(1)


def _next_id(prefix: str) -> str:
    return f"{prefix}{next(_ids)}"


QUARTER_INCH = ScaleOut(pts_per_ft=18.0, text='1/4" = 1\'-0"', source="text", confidence=0.9)
NTS = ScaleOut(nts=True, text="SCALE: NONE", source="text", confidence=0.9)
NO_SCALE = ScaleOut()


def sheet(
    number: Optional[str] = "P1.0",
    *,
    id: Optional[str] = None,
    page_index: int = 0,
    included: bool = True,
    scale: ScaleOut = QUARTER_INCH,
    views: Sequence[ViewOut] = (),
    width: float = 1224.0,
    height: float = 792.0,
    rotation: int = 0,
    is_raster: bool = False,
    sheet_type: str = "plan",
    title: Optional[str] = "PLUMBING PLAN",
    reviewed: bool = True,
    document_id: str = "doc",
    **extra: Any,
) -> SheetOut:
    sid = id or _next_id("sheet")
    return SheetOut(
        id=sid,
        project_id="proj",
        document_id=document_id,
        page_index=page_index,
        sheet_number=number,
        title=title,
        discipline="plumbing",
        sheet_type=sheet_type,
        width=width,
        height=height,
        rotation=rotation,
        image_url=f"/api/sheets/{sid}/image",
        thumb_url=f"/api/sheets/{sid}/thumb",
        image_dpi=150,
        has_vector=not is_raster,
        is_raster=is_raster,
        status="ready",
        included=included,
        reviewed=reviewed,
        scale=scale,
        views=list(views),
        **extra,
    )


def view(id: int, kind: str = "plan", *, bbox=(0.0, 0.0, 600.0, 600.0), scale: ScaleOut = QUARTER_INCH) -> ViewOut:
    return ViewOut(id=id, bbox=bbox, kind=kind, scale=scale)


def pipe(
    sheet_id: str,
    length_ft: Optional[float],
    system: str = "SAN",
    size_in: Optional[float] = 2.0,
    *,
    existing: bool = False,
    points: Sequence[tuple[float, float]] = ((100.0, 100.0), (300.0, 100.0)),
    material: Optional[str] = None,
    view_id: Optional[int] = None,
    source: str = "auto",
) -> PipeOut:
    return PipeOut(
        id=_next_id("pipe"),
        sheet_id=sheet_id,
        points=list(points),
        system=system,
        size_in=size_in,
        existing=existing,
        material=material,
        length_ft=length_ft,
        view_id=view_id,
        source=source,
    )


def fitting(
    sheet_id: str,
    type: str = "elbow_90",
    system: str = "SAN",
    size_in: Optional[float] = 2.0,
    size2_in: Optional[float] = None,
    *,
    x: float = 100.0,
    y: float = 100.0,
    view_id: Optional[int] = None,
    source: str = "auto",
    existing: bool = False,
) -> FittingOut:
    return FittingOut(
        id=_next_id("fit"),
        sheet_id=sheet_id,
        x=x,
        y=y,
        type=type,
        system=system,
        size_in=size_in,
        size2_in=size2_in,
        view_id=view_id,
        source=source,
        existing=existing,
    )


def fixture(
    sheet_id: str,
    type: str = "water_closet",
    tag: Optional[str] = "WC",
    *,
    bbox=(400.0, 400.0, 430.0, 420.0),
    view_id: Optional[int] = None,
    source: str = "auto",
    system: Optional[str] = None,
) -> FixtureOut:
    return FixtureOut(
        id=_next_id("fix"),
        sheet_id=sheet_id,
        bbox=bbox,
        type=type,
        tag=tag,
        view_id=view_id,
        source=source,
        system=system,
    )


def settings(**kw: Any) -> ProjectSettings:
    """Project settings with waste/hangers/couplings off unless a test turns them on (hangers at
    one spacing for all pipe: no per-material rules unless a test passes ``hanger_rules``)."""
    base: dict[str, Any] = {"waste_factor_pct": 0.0, "hanger_spacing_ft": 0.0, "couplings": False,
                            "hanger_rules": []}
    base.update(kw)
    return ProjectSettings(**base)


def make_source_pdf(path: Path, pages: Sequence[tuple[float, float, int]]) -> Path:
    """Write a PDF with one page per (width, height, rotation); unrotated sizes.

    Every page gets a light grey frame and a few black 'pipes' so the marked-up
    output has some underlying linework to sit on.
    """
    doc = kit.Document()
    for w, h, rot in pages:
        page = doc.new_page(width=w, height=h)
        page.draw_rect(kit.Rect(18, 18, w - 18, h - 18), color=(0.6, 0.6, 0.6), width=1)
        page.draw_line((40, 40), (w / 2, 40), color=(0, 0, 0), width=0.7)
        page.insert_text((40, h - 40), "BACKGROUND TEXT", fontsize=9)
        if rot:
            page.set_rotation(rot)
    doc.save(path)
    doc.close()
    return path
