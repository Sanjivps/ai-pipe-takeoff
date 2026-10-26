"""Helpers for tests/test_api.py: tiny in-test PDFs and a fully fake analysis pipeline.

The service is tested against fakes of every ``app.pipeline.*`` detector so the API tests
do not depend on (or break with) the real detection modules. ``FakePipeline.install``
replaces the pipeline module references held by the service modules that use them
(orchestrator, find-similar, scales, meta) and puts the fakes into ``sys.modules`` so
``sys.modules["app.pipeline.x"]`` patches reach the same objects. The real end-to-end
pipeline is exercised by tests/test_e2e.py.
"""
from __future__ import annotations

import contextlib
import io
import sys
import time
import types
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

import cv2

from app.pipeline import scale_views as real_scale_views
from app.pipeline.pdf_extract import PDF_LOCK, open_pdf
from app.pipeline.sheet_meta import set_scope_guard as _real_set_scope_guard  # pure: kept real in the fakes
from app.pipeline.types import (
    BBox,
    DetectedFitting,
    DetectedFixture,
    DetectedPipe,
    FixtureTagInfo,
    Legend,
    PageData,
    PipeDetectionResult,
    PipelineSettings,
    ScaleInfo,
    SheetMeta,
    StyleStat,
    View,
    page_from_json,
    to_json,
)

PAGE_W, PAGE_H = 1224.0, 792.0
QUARTER_INCH = 18.0  # pts per ft at 1/4" = 1'-0"


def make_pdf(n_pages: int = 2, *, width: float = PAGE_W, height: float = PAGE_H) -> bytes:
    """A small vector PDF: one line and a label per page."""
    try:
        import pdf_testkit as kit
    except ImportError:  # tests/ became a package
        from tests import pdf_testkit as kit  # type: ignore[no-redef]

    doc = kit.Document()
    for i in range(n_pages):
        page = doc.new_page(width=width, height=height)
        page.draw_line((100, 100), (460, 100), width=1.4)
        page.insert_text((100, 90), f'2"V  SHEET {i + 1}', fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


def wait_job(client, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        if time.monotonic() > deadline:
            raise AssertionError(f"job did not finish: {job}")
        time.sleep(0.02)


def upload(client, project_id: str, data: bytes, filename: str = "set.pdf"):
    return client.post(
        f"/api/projects/{project_id}/documents", files={"file": (filename, io.BytesIO(data), "application/pdf")}
    )


@dataclass
class FakePipeline:
    """Configurable stand-in for every pipeline module, keyed by page index."""

    raster_pages: set[int] = field(default_factory=set)
    metas: dict[int, SheetMeta] = field(default_factory=dict)
    views: dict[int, list[View]] = field(default_factory=dict)
    scales: dict[int, ScaleInfo] = field(default_factory=dict)
    pipes: dict[int, list[DetectedPipe]] = field(default_factory=dict)
    fittings: dict[int, list[DetectedFitting]] = field(default_factory=dict)
    fixtures: dict[int, list[DetectedFixture]] = field(default_factory=dict)
    style_stats: dict[int, list[StyleStat]] = field(default_factory=dict)
    #: (stage, page index) pairs that raise, e.g. ("detect_pipes", 1) or ("extract", -1)
    fail: set[tuple[str, int]] = field(default_factory=set)
    llm_available: bool = False
    #: What ``llm.unavailable_reason()`` reports while ``llm_available`` is False.
    llm_reason: Optional[str] = "no_key"
    llm_metas: dict[int, SheetMeta] = field(default_factory=dict)
    similar: Optional[Callable[[PageData, BBox, Optional[PageData]], list[BBox]]] = None
    detect_calls: list[tuple[int, PipelineSettings]] = field(default_factory=list)
    similar_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[str] = field(default_factory=list)
    budget_scopes: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ install
    def install(self, monkeypatch) -> None:
        from app.api import meta
        from app.pipeline import orchestrator
        from app.services import find_similar, scales

        fakes = self.modules()
        for name, mod in fakes.items():
            monkeypatch.setitem(sys.modules, f"app.pipeline.{name}", mod)
        for consumer in (orchestrator, find_similar, scales, meta):
            for attr, value in list(vars(consumer).items()):
                if isinstance(value, types.ModuleType) and value.__name__.startswith("app.pipeline."):
                    name = value.__name__.rsplit(".", 1)[1]
                    if name in fakes:
                        monkeypatch.setattr(consumer, attr, fakes[name])

    def modules(self) -> dict[str, types.ModuleType]:
        def module(name: str, **attrs: Any) -> types.ModuleType:
            m = types.ModuleType(f"app.pipeline.{name}")
            m.__dict__.update(attrs)
            return m

        return {
            "pdf_extract": module(
                "pdf_extract",
                extract_document=self.extract_document,
                load_page=self.load_page,
                extract_page=self.extract_page,
                open_pdf=open_pdf,
                PDF_LOCK=PDF_LOCK,
            ),
            "sheet_meta": module("sheet_meta", analyze_sheet_meta=self.analyze_sheet_meta,
                                 set_scope_guard=_real_set_scope_guard),
            "legend": module("legend", build_legend=self.build_legend, merge_legends=self.merge_legends),
            "scale_views": module(
                "scale_views",
                detect_views=self.detect_views,
                primary_scale=self.primary_scale,
                parse_scale_text=self.parse_scale_text,
                infer_scale_from_dimensions=lambda page, region=None: None,
                describe_scale=lambda ppf: f"{ppf:.2f} pt/ft",
            ),
            "labels": module("labels", find_pipe_labels=lambda page, legend=None: []),
            "fixtures": module(
                "fixtures",
                find_fixture_tags=lambda page, legend=None: [],
                detect_fixtures=self.detect_fixtures,
                find_similar=self.find_similar,
                build_symbol_library=lambda legend, pages: [],
            ),
            "pipe_network": module("pipe_network", detect_pipes=self.detect_pipes),
            "llm": module(
                "llm",
                is_available=lambda: self.llm_available,
                unavailable_reason=lambda: None if self.llm_available else self.llm_reason,
                document_budget=self.document_budget,
                classify_sheet=self.classify_sheet,
                read_legend=self.read_legend,
                read_schedule=lambda image_path: {"WC-1": FixtureTagInfo(tag="WC-1", fixture_type="water_closet")},
            ),
        }

    def _check(self, stage: str, index: int) -> None:
        if (stage, index) in self.fail:
            raise RuntimeError(f"fake {stage} failure on page {index}")

    # -------------------------------------------------------------- pdf_extract
    def extract_page(self, page: Any, index: int) -> PageData:
        raster = index in self.raster_pages
        return PageData(
            index=index,
            width=page.width,
            height=page.height,
            rotation=page.rotation,
            has_vector=not raster,
            is_raster=raster,
            image=f"pages/page_{index:03d}.png",
            image_dpi=10,
            thumb=f"pages/thumb_{index:03d}.png",
        )

    def extract_document(self, pdf_path, out_dir, render_dpi=150, thumb_width=480, progress=None, *,
                         keep_geometry=True, page_hook=None, page_work=None, limits=None):
        self._check("extract", -1)
        out = Path(out_dir)
        (out / "pages").mkdir(parents=True, exist_ok=True)
        (out / "cache").mkdir(parents=True, exist_ok=True)
        pages: list[PageData] = []
        with PDF_LOCK, open_pdf(pdf_path) as doc:
            for i, page in enumerate(doc):
                pd = self.extract_page(page, i)
                img = cv2.cvtColor(page.render(10), cv2.COLOR_RGB2BGR)
                cv2.imwrite(str(out / pd.image), img)
                cv2.imwrite(str(out / pd.thumb), img)
                if page_hook is not None:
                    page_hook(pd, doc.page_count)
                (out / "cache" / f"page_{i:03d}.json").write_text(to_json(pd))
                pages.append(pd if keep_geometry else replace(pd, styles={}, paths=[], segments=[], texts=[], layers=[]))
                if progress:
                    progress((i + 1) / doc.page_count, f"Rendering page {i + 1} of {doc.page_count}")
        return pages

    def load_page(self, out_dir, index: int) -> PageData:
        return page_from_json((Path(out_dir) / "cache" / f"page_{index:03d}.json").read_text())

    # --------------------------------------------------------------- detectors
    def analyze_sheet_meta(self, page: PageData) -> SheetMeta:
        self._check("meta", page.index)
        if page.is_raster and page.index not in self.metas:
            return SheetMeta()  # a scan has no text layer to read
        return self.metas.get(
            page.index,
            SheetMeta(
                sheet_number=f"P{page.index + 1}.0",
                title="PLUMBING PLAN",
                discipline="plumbing",
                sheet_type="plan",
                confidence=0.9,
            ),
        )

    @contextlib.contextmanager
    def document_budget(self, document_id: str, max_calls=None):
        self.budget_scopes.append(document_id)
        yield None

    def classify_sheet(self, image_path: str) -> Optional[SheetMeta]:
        self.llm_calls.append(image_path)
        index = int(Path(image_path).stem.split("_")[-1])
        return self.llm_metas.get(index)

    def read_legend(self, image_path: str, *, page_size=None, dpi=None) -> Legend:
        self.llm_calls.append(f"legend:{image_path}")
        return Legend(abbreviations={"HWR": "HOT WATER RETURN"})

    def build_legend(self, pages, metas) -> Legend:
        """Page 0 carries an abbreviation list; nothing else is readable as vectors."""
        if not any(p.index == 0 for p in pages):
            return Legend()
        return Legend(abbreviations={"CW": "DOMESTIC COLD WATER"}, source_pages=[0])

    def merge_legends(self, a: Legend, b: Legend) -> Legend:
        return Legend(abbreviations={**b.abbreviations, **a.abbreviations},
                      fixture_tags={**b.fixture_tags, **a.fixture_tags},
                      source_pages=sorted(set(a.source_pages) | set(b.source_pages)))

    def detect_views(self, page: PageData) -> list[View]:
        self._check("views", page.index)
        return list(self.views.get(page.index, []))

    def primary_scale(self, views, page: PageData) -> ScaleInfo:
        return self.scales.get(page.index, ScaleInfo(pts_per_ft=QUARTER_INCH, text='1/4" = 1\'-0"', source="text"))

    def parse_scale_text(self, text: str) -> Optional[ScaleInfo]:
        return real_scale_views.parse_scale_text(text)

    def detect_pipes(self, page, labels, views, legend=None, settings=None) -> PipeDetectionResult:
        self._check("detect_pipes", page.index)
        self.detect_calls.append((page.index, settings))
        return PipeDetectionResult(
            pipes=list(self.pipes.get(page.index, [])),
            fittings=list(self.fittings.get(page.index, [])),
            style_stats=list(self.style_stats.get(page.index, [])),
            warnings=[],
        )

    def detect_fixtures(self, page, tags, legend, views, *, symbol_library=None) -> list[DetectedFixture]:
        return list(self.fixtures.get(page.index, []))

    def find_similar(self, page, bbox, threshold=0.8, image_path=None, target_page=None, target_image_path=None):
        self.similar_calls.append(
            {"page": page.index, "target": None if target_page is None else target_page.index, "image": image_path,
             "target_image": target_image_path, "threshold": threshold}
        )
        if self.similar is None:
            return []
        return self.similar(page, bbox, target_page)


def standard_pipeline() -> FakePipeline:
    """Two-page set: page 0 a plan (1/4" scale) with a plan view + an NTS riser view,
    page 1 a raster scan."""
    plan_view = View(id=1, bbox=(0, 0, 800, 792), title="PLUMBING PLAN", kind="plan",
                     scale=ScaleInfo(pts_per_ft=QUARTER_INCH, text='1/4" = 1\'-0"', source="text", confidence=0.9))
    riser_view = View(id=2, bbox=(800, 0, 1224, 792), title="WATER RISER", kind="riser",
                      scale=ScaleInfo(nts=True, text="SCALE: NONE", source="text", confidence=0.9))
    fp = FakePipeline(raster_pages={1})
    fp.views[0] = [plan_view, riser_view]
    fp.pipes[0] = [
        # 180 pt in the plan view -> 10 ft
        DetectedPipe(points=[(100, 100), (280, 100)], system="SAN", size_in=4.0, view_id=1, style="w1.40|#000000||P-SAN"),
        # 90 pt in the plan view -> 5 ft, odd size snapped to 2"
        DetectedPipe(points=[(100, 200), (100, 290)], system="VENT", size_in=2.05, view_id=1, style="w1.00|#000000|6 3|"),
        # in the NTS riser -> no length
        DetectedPipe(points=[(900, 100), (900, 400)], system="CW", size_in=0.75, view_id=2),
        # bogus detections are dropped
        DetectedPipe(points=[(1, 1)], system="CW"),
        DetectedPipe(points=[(10, 10), (20, 20)], system="NOT_A_SYSTEM", size_in=1.0, view_id=1),
    ]
    fp.fittings[0] = [
        DetectedFitting(x=100, y=100, type="elbow_90", system="SAN", size_in=4.0, view_id=1),
        DetectedFitting(x=280, y=100, type="tee", system="SAN", size_in=4.0, size2_in=2.0, view_id=1),
        DetectedFitting(x=5, y=5, type="bogus", system="SAN"),
    ]
    fp.fixtures[0] = [DetectedFixture(bbox=(300, 300, 320, 320), type="water_closet", tag="WC", view_id=1)]
    fp.style_stats[0] = [
        StyleStat(style="w1.40|#000000||P-SAN", width=1.4, color="#000000", dashes="", layer="P-SAN", n_segments=4,
                  total_length=180.0, ortho_ratio=1.0, label_hits=2, classification="SAN", score=0.9)
    ]
    return fp
