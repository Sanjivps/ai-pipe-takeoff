/**
 * How sheets are named in the UI: `sheetLabel` (the sheet number) and `displayTitle` (the title
 * from the drawing, title-cased for display).
 */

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

/** Words kept in capitals: trade abbreviations and drawing codes. */
const KEEP_UPPER = new Set([
  'MEP',
  'HVAC',
  'NTS',
  'PVC',
  'CPVC',
  'DWV',
  'ABS',
  'PEX',
  'ADA',
  'WC',
  'CW',
  'HW',
  'HWR',
  'SAN',
  'RD',
  'OD',
  'ID',
  'FF',
  'EL',
  'II',
  'III',
  'IV',
]);

/** Short words left lower case inside a title. */
const SMALL = new Set([
  'a',
  'an',
  'and',
  'as',
  'at',
  'by',
  'for',
  'in',
  'of',
  'on',
  'or',
  'the',
  'to',
  'with',
]);

function caseWord(word: string, first: boolean): string {
  // Hyphenated words are cased part by part ("NATURAL-GAS" -> "Natural-Gas", "NON-POTABLE").
  if (!/\d/.test(word) && /^[A-Z][A-Z']*(-[A-Z][A-Z']*)+$/.test(word)) {
    return word
      .split('-')
      .map((part, i) => caseWord(part, first && i === 0))
      .join('-');
  }
  // Codes with digits or punctuation inside (P1.1, WS-1, 2ND) are kept as written.
  if (/\d/.test(word) || !/^[A-Z][A-Z']*$/.test(word)) return word;
  if (KEEP_UPPER.has(word)) return word;
  const lower = word.toLowerCase();
  if (!first && SMALL.has(lower)) return lower;
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

/**
 * A drawing title for display: titles arrive in capitals ("PLUMBING PLAN - LEVEL 1") and are
 * shown title-cased ("Plumbing Plan – Level 1") so they sit quietly beside sentence-case UI.
 * Titles that already use lower case (typed by a user) are returned unchanged. Use it for
 * displayed text only: tooltips (`title=`), search keywords and exports keep the original.
 */
export function displayTitle(raw: string | null | undefined): string {
  const text = (raw ?? '').trim();
  if (!text || /[a-z]/.test(text)) return text;
  let first = true;
  return text
    .replace(/\s+-\s+/g, ' – ')
    .split(/(\s+|\/|\(|\))/)
    .map((part) => {
      if (!/[A-Z0-9]/.test(part)) return part;
      const out = caseWord(part, first);
      first = false;
      return out;
    })
    .join('');
}
