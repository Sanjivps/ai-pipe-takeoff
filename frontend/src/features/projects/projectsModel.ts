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

const normalize = (text: string) =>
  text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase();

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
  reviewed: number;
  total: number;
  /**
   * What "reviewed" is measured against: the analyzed sheets, or every sheet when nothing
   * could be analyzed (e.g. an image-only set reviewed by hand).
   */
  base: number;
  /** reviewed / base (0..1). */
  fraction: number;
}

export function reviewProgress(stats: ProjectStats): ReviewProgress {
  const analyzed = Math.max(0, stats.sheets_analyzed);
  const reviewed = Math.max(0, stats.sheets_reviewed);
  const total = Math.max(0, stats.sheets);
  const base = analyzed > 0 ? Math.max(analyzed, reviewed) : total;
  return {
    analyzed,
    reviewed,
    total,
    base,
    fraction: base > 0 ? Math.min(1, reviewed / base) : 0,
  };
}
