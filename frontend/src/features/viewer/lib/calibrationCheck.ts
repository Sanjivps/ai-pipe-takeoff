/**
 * Calibration sanity check: the new scale against the one in use where the line was drawn.
 */
import { formatNumber } from '@/lib/format';

import { describeScale } from './measure';

/** "6", "2.5", "12": a ratio for "That's 6× the current scale". */
const fmtRatio = (r: number) =>
  r < 10
    ? formatNumber(Math.round(r * 10) / 10, { digits: 1 }).replace(/\.0$/, '')
    : String(Math.round(r));

/**
 * How the new scale compares with the one in use where the line was drawn: a warning when
 * it is more than 15% off (a wrong dimension, or the line drawn to the wrong marks), a calm
 * note when it is half or twice (a half-size print), nothing otherwise.
 */
export function calibrationCheck(
  newPtsPerFt: number | null,
  currentPtsPerFt: number | null,
): { kind: 'far' | 'half-size'; text: string } | null {
  if (!newPtsPerFt || !currentPtsPerFt) return null;
  const ratio = newPtsPerFt / currentPtsPerFt;
  if (Math.abs(Math.log(ratio)) <= Math.log(1.15)) return null;
  const current = describeScale(currentPtsPerFt) ?? 'the current scale';
  if (Math.abs(ratio - 0.5) <= 0.015)
    return {
      kind: 'half-size',
      text: `Half the current scale (${current}). This is expected on a half-size print.`,
    };
  if (Math.abs(ratio - 2) <= 0.06)
    return {
      kind: 'half-size',
      text: `Twice the current scale (${current}). This is expected when the current scale was halved for a half-size print.`,
    };
  return {
    kind: 'far',
    text:
      ratio >= 1
        ? `That’s ${fmtRatio(ratio)}× the current scale (${current}).`
        : `That’s ${fmtRatio(1 / ratio)}× smaller than the current scale (${current}).`,
  };
}
