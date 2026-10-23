/**
 * Undo for scale changes (a preset or a calibration rescales every pipe on the sheet): the
 * sheet's scale state before the change, put back exactly by `POST /sheets/{id}/scale/restore`.
 *
 * The restore brings back the sheet's and its views' scales as they were (a detected scale
 * reads as detected again, not "Set by you"), the scale warnings the change cleared, and
 * "no scale" when the change was the sheet's first scale.
 */
import type { ScaleOut, ScaleRestore, SheetOut } from '@/api/types';

export interface ScaleSnapshot {
  sheet: ScaleOut;
  views: ReadonlyMap<number, ScaleOut>;
  warnings: readonly string[];
}

export function scaleSnapshot(
  sheet: Pick<SheetOut, 'scale' | 'views' | 'warnings'>,
): ScaleSnapshot {
  return {
    sheet: { ...sheet.scale },
    views: new Map(sheet.views.map((v) => [v.id, { ...v.scale }])),
    warnings: [...sheet.warnings],
  };
}

/** The request that puts the sheet's scales back as they were in `before`. */
export function scaleRestoreRequest(before: ScaleSnapshot): ScaleRestore {
  return {
    scale: { ...before.sheet },
    views: [...before.views].map(([id, scale]) => ({ id, scale: { ...scale } })),
    warnings: [...before.warnings],
  };
}
