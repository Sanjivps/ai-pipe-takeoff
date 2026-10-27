"""Render part of a sheet at a chosen resolution (the viewer's sharp close-ups), or a sheet's
image and thumbnail again (a page whose first reading failed, re-analyzed).

Runs in a reader process (``app.services.sheet_region``, ``app.pipeline.orchestrator``): the
uploaded file is opened with PDFium there, never in the server process.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from app.pipeline import pdf_engine as eng


def render_region_png(pdf_path: str, index: int, clip: tuple[float, float, float, float], dpi: float) -> bytes:
    """PNG of the ``clip`` rectangle (display-space pt: x0, y0, x1, y1) of page ``index`` at ``dpi``.

    Raises ValueError (not a readable PDF) or IndexError (no such page).
    """
    with eng.PDF_LOCK:
        try:
            doc = eng.PdfFile(Path(pdf_path))
        except Exception as exc:  # PdfOpenError, OSError
            raise ValueError(f"the drawing could not be opened: {exc}") from exc
        try:
            if not 0 <= index < doc.page_count:
                raise IndexError(f"page index {index} out of range (document has {doc.page_count} pages)")
            page = doc.load_page(index)
            try:
                img: np.ndarray = page.render(float(dpi), clip=clip)
            finally:
                page.close()
        finally:
            doc.close()
    ok, buf = cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError("PNG encoding failed")
    return buf.tobytes()


def render_sheet_images(pdf_path: str, index: int, image_path: str, thumb_path: str, dpi: int,
                        thumb_width: int = 480) -> int:
    """Render page ``index`` to ``image_path`` (PNG at ``dpi``, lower for huge sheets, as the
    first analysis does) and its thumbnail. Returns the dpi used."""
    from app.pipeline import pdf_extract

    with eng.PDF_LOCK:
        doc = eng.PdfFile(Path(pdf_path))
        try:
            if not 0 <= index < doc.page_count:
                raise IndexError(f"page index {index} out of range (document has {doc.page_count} pages)")
            page = doc.load_page(index)
            try:
                img, used = pdf_extract._render_image(page, int(dpi))  # noqa: SLF001 - the same render
            finally:
                page.close()
        finally:
            doc.close()
    for path in (image_path, thumb_path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    pdf_extract._write_atomic(Path(image_path), pdf_extract._png_bytes(img))  # noqa: SLF001
    pdf_extract._save_thumbnail(img, Path(thumb_path), thumb_width)  # noqa: SLF001
    return int(used)
