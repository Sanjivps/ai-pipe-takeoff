"""Upload-time handling of CAD drawings (DXF, DWG) next to PDF sets.

``source_format(head, filename)`` tells a PDF from a DXF / DWG by the file's first bytes
(the extension only breaks ties) and refuses what cannot be analyzed with a sentence the
estimator can act on (415). ``accept(part, doc_dir, fmt, max_pages)`` moves an accepted
CAD upload to ``source.dxf`` / ``source.dwg`` and returns the sheet count (0 when it is
only known after the analysis: DWG, or a DXF too large to read during the request).

The analysis job (``orchestrator`` -> ``dxf_extract.extract_document``) converts a DWG,
extracts the sheets and writes the same artifacts as for a PDF, plus ``source.pdf``.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from app import sandbox
from app.config import get_settings
from app.pipeline import dwg_convert, dxf_extract, upload_check
from app.services.errors import InvalidInput, ServiceError

log = logging.getLogger(__name__)

#: DXFs up to this size are read during the upload request (early 422 + sheet count);
#: bigger ones are checked by the analysis job.
INSPECT_MAX_BYTES = 40 * 1024 * 1024

NOT_A_DRAWING = "This file isn’t a PDF, DXF or DWG drawing. Check that it opens on your computer, then upload it again."
NOT_A_DXF = "This file isn’t a valid DXF. Save it again as DXF from your CAD program, or upload a PDF."
IFC_UNSUPPORTED = "IFC models can’t be taken off yet. Export the sheets as PDF or DXF and upload those."


class UnsupportedDrawing(ServiceError):
    status_code = 415


class TooManySheets(ServiceError):
    status_code = 413


def check_head(head: bytes, filename: Optional[str]) -> None:
    """Fail fast while the upload streams (first KB): refuse what is clearly not supported."""
    source_format(head, filename)


def source_format(head: bytes, filename: Optional[str]) -> str:
    """'pdf' | 'dxf' | 'dwg' from the file's first bytes, else a 415 with a plain message."""
    fmt = dxf_extract.sniff_format(head, filename)
    ext = Path(filename or "").suffix.lower()
    if fmt == "ifc":
        raise UnsupportedDrawing(IFC_UNSUPPORTED)
    if fmt == "dwg":
        if dxf_extract.dwg_converter() is None:
            raise UnsupportedDrawing(dxf_extract.NO_DWG_CONVERTER)
        if not dwg_convert.readable(head):
            raise UnsupportedDrawing(dxf_extract.OLD_DWG)
        return "dwg"
    if fmt in ("pdf", "dxf"):
        return fmt
    if ext == ".dwg":
        raise UnsupportedDrawing(dxf_extract.NO_DWG_CONVERTER if dxf_extract.dwg_converter() is None
                                 else "This file isn’t a valid DWG. Save it again from your CAD program, or upload a PDF.")
    if ext == ".dxf":
        raise UnsupportedDrawing(NOT_A_DXF)
    raise UnsupportedDrawing(NOT_A_DRAWING)


def accept(part: Path, doc_dir: Path, fmt: str, max_pages: int) -> int:
    """Store an accepted CAD upload as ``source.<fmt>``; returns its sheet count (0 = not known yet)."""
    sheets = 0
    if fmt == "dxf" and part.stat().st_size <= INSPECT_MAX_BYTES:
        settings = get_settings()
        try:  # parsed in a short-lived child process with a time and memory limit (app.sandbox)
            sheets = sandbox.run_isolated(
                upload_check.count_dxf_sheets, str(part), timeout=float(settings.UPLOAD_CHECK_TIMEOUT_S),
                limits=sandbox.Limits(memory_mb=int(settings.UPLOAD_CHECK_MEMORY_MB),
                                  address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)), name="upload-check")
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        except sandbox.SandboxError as exc:
            log.warning("DXF upload check failed: %s (%s)", exc.reason, exc.detail)
            raise InvalidInput(f"Couldn’t read this DXF ({exc.reason}). Save it again as DXF from your CAD "
                               "program, or upload a PDF.") from exc
        if sheets < 1:
            raise InvalidInput(dxf_extract.EMPTY_DXF)
        if sheets > max_pages:
            raise TooManySheets(
                f"This drawing has {sheets:,} sheets, more than the {max_pages:,} allowed in one upload. "
                "Split it into smaller files and upload them separately."
            )
    os.replace(part, dxf_extract.cad_source_path(doc_dir, fmt))
    return sheets


def source_file(doc_dir: Path, fmt: Optional[str]) -> Path:
    """The uploaded file analysis starts from (``source.pdf`` for PDFs)."""
    if fmt in ("dxf", "dwg"):
        return dxf_extract.cad_source_path(doc_dir, fmt)
    return doc_dir / "source.pdf"


__all__ = ["source_format", "check_head", "accept", "source_file", "UnsupportedDrawing", "IFC_UNSUPPORTED"]
