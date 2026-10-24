/**
 * How a riser's vertical pipe reads in the viewer, on the drawing and in the inspector:
 * feet-inches like every other length (14'-0"), an em dash while it can't be measured yet.
 */
import type { FittingOut, RiserReport, RiserRunOut } from '@/api/types';
import { runForMark } from '@/features/risers/api';

import { formatLengthFtIn } from '../lib/measure';

/** "14'-0"" / "13'-6"" / "—" when it is not known yet. */
export function verticalText(run: RiserRunOut | null): string {
  if (!run || run.vertical_ft == null) return '—';
  return formatLengthFtIn(run.vertical_ft);
}

/** Label next to a riser marker: tag, direction and vertical pipe ("WS-1 ↑ 14'-0""). */
export function riserLabel(
  f: FittingOut,
  report: RiserReport | undefined,
): { text: string; ok: boolean } {
  const run = runForMark(report, f.id);
  const dir = f.riser?.direction;
  const arrow =
    f.riser?.roof || dir === 'up' ? '↑' : dir === 'down' ? '↓' : dir === 'both' ? '↕' : '';
  const parts = [f.tag ?? '', arrow, verticalText(run)].filter(Boolean);
  return { text: parts.join(' '), ok: run?.vertical_ft != null };
}

const ROLE: Record<string, string> = {
  supply: 'water connection',
  drain: 'drain',
  receptor: 'rim',
};

function feet(ft: number): string {
  const total = Math.round(Math.abs(ft) * 12);
  return `${ft < 0 ? '-' : ''}${Math.floor(total / 12)}'-${total % 12}"`;
}

/** 'fixture:lavatory:supply:LV' -> 'LV water connection'. */
export function anchorText(anchor?: string | null): string {
  const [kind, a, b, c] = (anchor ?? '').split(':');
  switch (kind) {
    case 'overhead':
      return 'Overhead piping';
    case 'roof':
      return 'Through the roof';
    case 'floor':
      return 'Floor';
    case 'below_slab':
      return 'Below the slab';
    case 'aff': {
      const v = Number(a);
      return `${b ? `${b} at ` : ''}${Number.isFinite(v) ? feet(v) : a} AFF (on the drawing)`;
    }
    case 'fixture':
      return `${c || (a ?? '').replace(/_/g, ' ')} ${(b && ROLE[b]) ?? b ?? ''}`.trim();
    case 'end':
      return 'End of the drop';
    default:
      return '—';
  }
}
