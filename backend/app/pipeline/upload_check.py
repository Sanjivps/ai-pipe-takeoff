"""What the upload request reads from a file, run in a short-lived child process.

``app.api.documents`` (PDF) and ``app.services.cad_intake`` (DXF) call these through
``app.sandbox.run_isolated`` with ``UPLOAD_CHECK_TIMEOUT_S`` / ``UPLOAD_CHECK_MEMORY_MB``,
so a file that crashes, hangs or floods the reader is refused and the server carries on.
Only plain data comes back.
"""
from __future__ import annotations

from pathlib import Path


def inspect_pdf(pdf_path: str) -> tuple[str, int]:
    """Open ``pdf_path`` and count its pages, reading only the page tree. Returns
    ``("ok", pages)``, ``("password", 0)`` or ``("unreadable", 0)``."""
    from . import pdf_engine as eng

    try:
        doc = eng.PdfFile(Path(pdf_path))
    except eng.PdfPasswordError:
        return "password", 0
    except Exception:  # noqa: BLE001 - PdfOpenError, OSError, ...
        return "unreadable", 0
    try:
        return "ok", int(doc.page_count)
    except Exception:  # noqa: BLE001
        return "unreadable", 0
    finally:
        doc.close()


def count_dxf_sheets(path: str) -> int:
    """Sheets a DXF will give (reads the whole file); ``ValueError`` with a sentence for
    the estimator when it is not a readable DXF."""
    from . import dxf_extract

    return dxf_extract.count_sheets(path)


__all__ = ["inspect_pdf", "count_dxf_sheets"]
