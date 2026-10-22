/**
 * Undo for scale changes (a preset or a calibration rescales every pipe on the sheet): the
 * requests that put back the sheet's and its views' scales as they were.
 *
 * `ScaleSet` can set a scale (pts_per_ft or a preset, NTS included) but not clear one, so a
 * first-time set, where the target had no scale, cannot be undone (null). A restored scale
 * reads as "Set by you", since the API records every scale it is given as calibrated.
 */
import type { ScaleOut, ScaleSet, SheetOut } from '@/api/types';

export interface ScaleSnapshot {
  sheet: ScaleOut;
  views: ReadonlyMap<number, ScaleOut>;
}

export function scaleSnapshot(sheet: Pick<SheetOut, 'scale' | 'views'>): ScaleSnapshot {
  return {
    sheet: { ...sheet.scale },
    views: new Map(sheet.views.map((v) => [v.id, { ...v.scale }])),
  };
}

/** The request that sets `scale` on the sheet (view null) or one view; null when unset. */
function setRequest(viewId: number | null, scale: ScaleOut): ScaleSet | null {
  if (scale.nts) return { view_id: viewId, preset: 'NTS' };
  if (scale.pts_per_ft != null && scale.pts_per_ft > 0)
    return { view_id: viewId, pts_per_ft: scale.pts_per_ft };
  return null;
}

function sameScale(a: ScaleOut, b: ScaleOut): boolean {
  if (a.nts || b.nts) return a.nts === b.nts;
  if (a.pts_per_ft == null || b.pts_per_ft == null) return a.pts_per_ft === b.pts_per_ft;
  return Math.abs(a.pts_per_ft - b.pts_per_ft) <= 0.005 * b.pts_per_ft;
}

/**
 * Requests, in order, that undo the change from `before` to `after` made with a request for
 * `viewId` (null = the whole sheet); null when it cannot be undone.
 */
export function scaleUndoRequests(
  before: ScaleSnapshot,
  after: Pick<SheetOut, 'scale' | 'views'>,
  viewId: number | null,
): ScaleSet[] | null {
  if (viewId != null) {
    const prev = before.views.get(viewId);
    const req = prev ? setRequest(viewId, prev) : null;
    return req ? [req] : null;
  }
  const first = setRequest(null, before.sheet);
  if (!first) return null;
  const out: ScaleSet[] = [first];
  // Setting the sheet back puts its old scale on the views that now share the new one; a view
  // that had a scale of its own before (different from the sheet's) is set back on its own.
  for (const v of after.views) {
    const prev = before.views.get(v.id);
    if (!prev || sameScale(prev, v.scale) || sameScale(prev, before.sheet)) continue;
    const req = setRequest(v.id, prev);
    if (req) out.push(req);
  }
  return out;
}
