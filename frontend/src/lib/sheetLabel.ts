/**
 * The one label for a sheet (DESIGN_SYSTEM.md §7, glossary: "sheet", never "page"): its sheet
 * number, or "Sheet 3 (unnumbered)" when the drawing has none, counting pages of the set from 1.
 */
export function sheetLabel(sheet: { sheet_number?: string | null; page_index: number }): string {
  return sheet.sheet_number?.trim() || unnumberedSheetLabel(sheet.page_index);
}

/** "Sheet 3 (unnumbered)" for the sheet at 0-based `pageIndex` in its set. */
export function unnumberedSheetLabel(pageIndex: number): string {
  return `Sheet ${pageIndex + 1} (unnumbered)`;
}
