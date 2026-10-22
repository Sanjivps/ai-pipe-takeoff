"""The one label for a sheet (docs/design/DESIGN_SYSTEM.md §7: "sheet", never "page").

A sheet is called by its sheet number; one the drawing does not number is
"Sheet 3 (unnumbered)", counting the pages of its drawing set from 1. The frontend
mirrors this in ``frontend/src/lib/sheetLabel.ts``.
"""
from __future__ import annotations

from typing import Any, Optional


def unnumbered_sheet_label(page_index: int) -> str:
    """"Sheet 3 (unnumbered)" for the sheet at 0-based ``page_index`` in its set."""
    try:
        n = int(page_index or 0) + 1
    except (TypeError, ValueError):
        n = 1
    return f"Sheet {n} (unnumbered)"


def sheet_label(sheet_number: Optional[str], page_index: Any) -> str:
    """The sheet number, or :func:`unnumbered_sheet_label` when there is none."""
    return (sheet_number or "").strip() or unnumbered_sheet_label(page_index)
