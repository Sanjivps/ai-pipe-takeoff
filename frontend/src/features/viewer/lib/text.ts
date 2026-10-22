/**
 * Display helpers for text that comes from the drawing or the analysis.
 *
 * - `displayTitle` (lives in `@/lib/sheetLabel`, re-exported here): drawing titles shown
 *   title-cased.
 * - `plainWarning`: analysis warnings rewritten for estimators (no point sizes, hex colors
 *   or old panel names).
 */
import { describeLineStyle } from './lineStyles';

export { displayTitle } from '@/lib/sheetLabel';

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
