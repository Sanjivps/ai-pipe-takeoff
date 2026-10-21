/**
 * Data access for the project's riser report (`GET /projects/{pid}/risers`): every riser
 * measured floor to floor, the floor levels in use and what still blocks a riser.
 *
 * The key lives under the takeoff prefix (`['project', id, 'takeoff', 'risers']`), so every
 * item edit, settings change and finished analysis that refreshes the takeoff refreshes it too.
 */
import { skipToken, useQuery } from '@tanstack/react-query';

import { apiFetch } from '@/api/client';
import { queryKeys } from '@/api/hooks';
import type { FittingOut, RiserReport, RiserRunOut } from '@/api/types';

const enc = encodeURIComponent;

export const riserKeys = {
  report: (projectId: string) => [...queryKeys.takeoffAll(projectId), 'risers'] as const,
};

export const getRiserReport = (projectId: string, signal?: AbortSignal) =>
  apiFetch<RiserReport>(`/projects/${enc(projectId)}/risers`, { signal });

export function useRiserReport(projectId: string | null | undefined) {
  return useQuery({
    queryKey: riserKeys.report(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => getRiserReport(projectId, signal) : skipToken,
    retry: false,
    staleTime: 30_000,
  });
}

/** The riser a riser-mark fitting belongs to, if the report has it. */
export function runForMark(report: RiserReport | undefined, fittingId: string): RiserRunOut | null {
  return report?.runs.find((r) => r.mark_ids.includes(fittingId)) ?? null;
}

/** "14 LF" / "14.5 LF" / "? LF". */
export function verticalText(run: RiserRunOut | null): string {
  if (!run || run.vertical_ft == null) return '? LF';
  const v = run.vertical_ft;
  return `${Number.isInteger(v) ? v : v.toFixed(1)} LF`;
}

/** Why a riser has no vertical length yet, for the estimator. */
export const PROBLEM_TEXT: Record<string, string> = {
  'no level': 'The plan’s level is not known. Set the level below.',
  'no elevation': 'A level has no elevation. Enter the floor elevations in Settings.',
  'no top':
    'No level above it has an elevation. Enter the floor elevations (and the roof) in Settings.',
  'no bottom': 'It goes down below the lowest level with an elevation. Set its levels below.',
  'one level': 'It is shown on one level only, with no UP / DN note. Set its levels below.',
};

/** Label next to a riser marker: tag, direction and vertical pipe ("WS-1 ↑ 14 LF"). */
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
