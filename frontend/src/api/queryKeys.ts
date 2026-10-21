/**
 * TanStack Query keys. Every project-scoped key starts with `['project', projectId]`, so
 * `queryClient.invalidateQueries({ queryKey: queryKeys.project(pid) })` refreshes everything
 * for a project. Sheet details are keyed by sheet id alone (`['sheet', sheetId]`) because
 * the viewer only knows the sheet.
 */
import type { TakeoffQuery } from './types';

/** Canonical (order-independent) form of takeoff options, so equal options share a cache. */
export function normalizeTakeoffQuery(opts: TakeoffQuery = {}): {
  includeExisting: boolean | null;
  sheetIds: string[] | null;
} {
  return {
    includeExisting: opts.includeExisting ?? null,
    sheetIds: opts.sheetIds && opts.sheetIds.length > 0 ? [...opts.sheetIds].sort() : null,
  };
}

export const queryKeys = {
  meta: () => ['meta'] as const,
  health: () => ['health'] as const,

  /** Projects list (with stats). */
  projects: () => ['projects'] as const,

  /** Prefix for everything belonging to one project. */
  project: (projectId: string) => ['project', projectId] as const,
  projectDetail: (projectId: string) => ['project', projectId, 'detail'] as const,
  projectSettings: (projectId: string) => ['project', projectId, 'settings'] as const,
  documents: (projectId: string) => ['project', projectId, 'documents'] as const,
  sheets: (projectId: string) => ['project', projectId, 'sheets'] as const,
  activeJobs: (projectId: string) => ['project', projectId, 'jobs', 'active'] as const,
  /** Prefix for all takeoff variants of a project. */
  takeoffAll: (projectId: string) => ['project', projectId, 'takeoff'] as const,
  takeoff: (projectId: string, opts?: TakeoffQuery) =>
    ['project', projectId, 'takeoff', normalizeTakeoffQuery(opts)] as const,

  /** Full sheet with its items. */
  sheetDetail: (sheetId: string) => ['sheet', sheetId] as const,
  /** Prefix for every sheet detail in the cache. */
  sheetDetails: () => ['sheet'] as const,

  job: (jobId: string) => ['job', jobId] as const,
};
