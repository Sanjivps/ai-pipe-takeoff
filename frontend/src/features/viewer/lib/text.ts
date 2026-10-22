/**
 * Display helpers for text that comes from the drawing or the analysis.
 *
 * - `displayTitle`: drawing titles arrive in capitals ("PLUMBING PLAN - LEVEL 1"). Shown
 *   title-cased so they sit quietly beside sentence-case UI; the original stays available
 *   for tooltips and exports.
 * - `plainWarning`: analysis warnings rewritten for estimators (no point sizes, hex colors
 *   or old panel names).
 */
import { describeLineStyle } from './lineStyles';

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
  // Codes with digits or punctuation inside (P1.1, WS-1, 2ND) are kept as written.
  if (/\d/.test(word) || !/^[A-Z][A-Z']*$/.test(word)) return word;
  if (KEEP_UPPER.has(word)) return word;
  const lower = word.toLowerCase();
  if (!first && SMALL.has(lower)) return lower;
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

/**
 * "PLUMBING PLAN - LEVEL 1" -> "Plumbing Plan – Level 1". Titles that already use lower case
 * are returned unchanged.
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

/** `(0.50 pt solid #7a7a7a)` inside an analysis warning. */
const PEN = /\s*\((\d+(?:\.\d+)?)\s*pt\s+(solid|dashed|dash(?:ed)?[^#)]*)\s+(#[0-9a-f]{6})\)/gi;

/**
 * Rewrite an analysis warning in the product's words (re-analysis is under the viewer's
 * "More actions" menu).
 */
export function plainWarning(text: string): string {
  return text
    .replace(PEN, (_m, width: string, dash: string, color: string) => {
      const line = describeLineStyle({
        width: Number(width),
        dashes: /solid/i.test(dash) ? '' : '4 2',
        color,
      }).toLowerCase();
      return ` (a ${line})`;
    })
    .replace(/\bset it in the Layers panel\b/gi, 'set its line style in Line styles')
    .replace(/\bin the Layers panel\b/gi, 'in Line styles')
    .replace(/\bLayers panel\b/gi, 'Line styles')
    .replace(/\bor try Re-analyze\./g, 'or re-analyze it from More actions.')
    .replace(
      /\bRe-analyze the sheet to try again\./g,
      'Re-analyze it from More actions to try again.',
    )
    .replace(/\(E\)/g, 'existing');
}
