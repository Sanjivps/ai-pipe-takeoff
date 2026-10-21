/** Pure helpers for the projects list: search, sorting and review progress. */
import type { ProjectOut, ProjectStats } from '@/api/types';
import { parseApiDate } from '@/lib/format';

export type ProjectSortKey = 'name' | 'sheets' | 'pipe' | 'updated';
export type SortDir = 'asc' | 'desc';

export interface ProjectSort {
  key: ProjectSortKey;
  dir: SortDir;
}

/** Newest first, the order the server returns. */
export const DEFAULT_PROJECT_SORT: ProjectSort = { key: 'updated', dir: 'desc' };

const normalize = (text: string) => text.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase();

/**
 * Projects whose name or client contains every word of `query` (case- and
 * accent-insensitive). An empty query returns the list unchanged.
 */
export function filterProjects(projects: readonly ProjectOut[], query: string): ProjectOut[] {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return [...projects];
  return projects.filter((p) => {
    const haystack = normalize(`${p.name} ${p.client ?? ''}`);
    return words.every((w) => haystack.includes(w));
  });
}

const collator = new Intl.Collator('en', { numeric: true, sensitivity: 'base' });

function compare(a: ProjectOut, b: ProjectOut, key: ProjectSortKey): number {
  switch (key) {
    case 'name':
      return collator.compare(a.name, b.name);
    case 'sheets':
      return a.stats.sheets - b.stats.sheets;
    case 'pipe':
      return a.stats.total_pipe_ft - b.stats.total_pipe_ft;
    case 'updated':
    default:
      return (
        (parseApiDate(a.updated_at)?.getTime() ?? 0) - (parseApiDate(b.updated_at)?.getTime() ?? 0)
      );
  }
}

/** Sorted copy; ties fall back to name so the order is stable. */
export function sortProjects(projects: readonly ProjectOut[], sort: ProjectSort): ProjectOut[] {
  const sign = sort.dir === 'asc' ? 1 : -1;
  return [...projects].sort(
    (a, b) => sign * compare(a, b, sort.key) || collator.compare(a.name, b.name),
  );
}

/** Clicking a column: same column flips direction, a new column starts at its natural order. */
export function nextSort(current: ProjectSort, key: ProjectSortKey): ProjectSort {
  if (current.key === key) return { key, dir: current.dir === 'asc' ? 'desc' : 'asc' };
  return { key, dir: key === 'name' ? 'asc' : 'desc' };
}

export interface ReviewProgress {
  /** Sheets with analysis results (status ready). */
  analyzed: number;
  /** Reviewed sheets among the included ones (never more than `base`). */
  reviewed: number;
  total: number;
  /**
   * What "reviewed" is measured against: the sheets that feed the takeoff (included sheets),
   * the same base the Takeoff tab uses. Reviews on excluded sheets don't count.
   */
  base: number;
  /** reviewed / base (0..1). */
  fraction: number;
  /** Every included sheet is reviewed (and there is at least one). */
  complete: boolean;
}

const count = (n: number | undefined): number =>
  n != null && Number.isFinite(n) ? Math.max(0, n) : 0;

export function reviewProgress(stats: ProjectStats): ReviewProgress {
  const analyzed = count(stats.sheets_analyzed);
  const total = count(stats.sheets);
  // A server without the included-sheet counts (older build): fall back to analyzed sheets.
  const legacy = (stats.sheets_included as number | undefined) === undefined;
  const base = legacy ? (analyzed > 0 ? analyzed : total) : count(stats.sheets_included);
  const reviewed = Math.min(
    base,
    count(legacy ? stats.sheets_reviewed : stats.sheets_included_reviewed),
  );
  return {
    analyzed,
    reviewed,
    total,
    base,
    fraction: base > 0 ? reviewed / base : 0,
    complete: base > 0 && reviewed === base,
  };
}
