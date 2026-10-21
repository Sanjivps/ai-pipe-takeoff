"""Run the analysis of one synthetic set page by page, with its project legend (cached)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.pipeline import fixtures, orchestrator, sheet_meta
from app.pipeline import legend as legend_parser
from app.pipeline.pdf_extract import extract_page, open_pdf
from app.pipeline.types import Legend, PageData, PipelineSettings

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"


@lru_cache(maxsize=4)
def pages_of(name: str) -> tuple[list[PageData], dict[str, Any]]:
    truth = json.loads((GENERATED / f"{name}.truth.json").read_text(encoding="utf-8"))
    with open_pdf(str(GENERATED / f"{name}.pdf")) as doc:
        pages = [extract_page(doc.load_page(i), i) for i in range(doc.page_count)]
    return pages, truth


@lru_cache(maxsize=4)
def analyze_set(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(truth, {sheet number: SheetAnalysis}) for the analyzable pages, like the orchestrator."""
    pages, truth = pages_of(name)
    metas = [sheet_meta.analyze_sheet_meta(p) for p in pages]
    legend = Legend()
    for p, m in zip(pages, metas):
        legend = legend_parser.merge_legends(legend, legend_parser.build_legend([p], [m]))
    library = list(fixtures.build_symbol_library(legend, pages)) if legend.symbols else []
    out = {}
    for p, m, tp in zip(pages, metas, truth["pages"]):
        if m.analyze and p.has_vector:
            out[tp["sheet_number"]] = orchestrator.analyze_page(p, m, legend, PipelineSettings(), symbol_library=library)
    return truth, out
