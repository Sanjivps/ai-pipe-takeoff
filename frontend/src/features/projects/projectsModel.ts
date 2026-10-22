/** Pure helpers for the projects list: search, sorting and review progress. */
import type { ProjectOut, ProjectStats } from '@/api/types';
import type { Status } from '@/components/ui/status';
import { formatInteger, parseApiDate } from '@/lib/format';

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

// ------------------------------------------------------------------ plan pipe

/** What the "Plan pipe" figure is, and why the takeoff's measured total can differ. */
export const PLAN_PIPE_TITLE =
  'New pipe measured on the plans of the included sheets, as the takeoff counts it. ' +
  'Pipe shown for reference (an enlarged area counted on another sheet, riser diagrams) is ' +
  'left out. The takeoff also adds the vertical riser pipe it works out from riser marks, ' +
  'so its measured total can be higher.';

/** "+120 LF existing · +154 LF reference" next to the plan pipe figure. */
export function planPipeNote(stats: {
  existing_pipe_ft?: number;
  reference_pipe_ft?: number;
}): string | undefined {
  const parts: string[] = [];
  if ((stats.existing_pipe_ft || 0) >= 0.5)
    parts.push(`+${formatInteger(stats.existing_pipe_ft || 0)} LF existing`);
  if ((stats.reference_pipe_ft || 0) >= 0.5)
    parts.push(`+${formatInteger(stats.reference_pipe_ft || 0)} LF reference`);
  return parts.length > 0 ? parts.join(' · ') : undefined;
}

// ------------------------------------------------------------------ list status

/**
 * The projects list's Status column: the project header's status (`projectStatus`), plus the
 * states before any sheet exists: a drawing set still being read, or no drawings yet.
 */
export function listStatus(project: Pick<ProjectOut, 'stats' | 'approval'>): {
  status: Status;
  label: string;
} {
  if (!project.approval?.approved && count(project.stats.sheets) === 0) {
    // A drawing set is uploaded but its sheets aren't split out yet: it's being read.
    return count(project.stats.documents) > 0
      ? { status: 'analyzing', label: 'Analyzing' }
      : { status: 'not_started', label: 'No drawings yet' };
  }
  return projectStatus(project) ?? { status: 'not_started', label: 'Not started' };
}

/** The list's filter: everything, still being worked on, or approved and unchanged. */
export type ProjectFilter = 'all' | 'active' | 'approved';

export function matchesProjectFilter(
  project: Pick<ProjectOut, 'stats' | 'approval'>,
  filter: ProjectFilter,
): boolean {
  if (filter === 'all') return true;
  const approved = listStatus(project).status === 'approved';
  return filter === 'approved' ? approved : !approved;
}

/** "+412 LF existing · +154 LF reference only": pipe beside the counted figure, in words. */
export function pipeBreakdown(stats: {
  existing_pipe_ft?: number;
  reference_pipe_ft?: number;
}): string | undefined {
  const parts: string[] = [];
  if ((stats.existing_pipe_ft || 0) >= 0.5)
    parts.push(`+${formatInteger(stats.existing_pipe_ft || 0)} LF existing`);
  if ((stats.reference_pipe_ft || 0) >= 0.5)
    parts.push(`+${formatInteger(stats.reference_pipe_ft || 0)} LF reference only`);
  return parts.length > 0 ? parts.join(' · ') : undefined;
}

/** What the list's pipe figure counts (the column's info tooltip). */
export const LIST_PIPE_INFO =
  'New pipe measured on the plans of the sheets in the takeoff. Existing and reference-only pipe ' +
  'aren’t counted. The Takeoff tab adds vertical pipe and waste.';

// ------------------------------------------------------------------ measured pipe

/** How the header's "Measured pipe" is counted: the same figure as the Takeoff tab. */
export const MEASURED_PIPE_INFO =
  'New pipe measured on the sheets in the takeoff, plus vertical pipe between floors, before ' +
  'waste. Existing pipe and pipe shown for reference (counted on another sheet) are left out.';

/**
 * "+120 LF existing · +154 LF reference" under the measured pipe figure. Existing pipe is
 * left out of the note when the project counts it in the takeoff (`existingCounted`).
 */
export function measuredPipeNote(
  stats: { existing_pipe_ft?: number; reference_pipe_ft?: number },
  { existingCounted = false }: { existingCounted?: boolean } = {},
): string | undefined {
  return planPipeNote({
    existing_pipe_ft: existingCounted ? 0 : stats.existing_pipe_ft,
    reference_pipe_ft: stats.reference_pipe_ft,
  });
}

// ------------------------------------------------------------------ status

export interface ProjectStatusInfo {
  status: 'changed' | 'approved' | 'analyzing' | 'ready' | 'needs_review' | 'not_started';
  label: string;
}

/**
 * Where the project stands, for the badge next to its name: the takeoff's approval first,
 * then analysis in progress, then how far the review has got. Null before any sheet exists.
 */
export function projectStatus(
  project: Pick<ProjectOut, 'stats' | 'approval'>,
  analyzing = false,
): ProjectStatusInfo | null {
  const approval = project.approval;
  if (approval?.approved && approval.stale)
    return { status: 'changed', label: 'Changed since approval' };
  if (approval?.approved) return { status: 'approved', label: 'Approved' };
  if (analyzing) return { status: 'analyzing', label: 'Analyzing' };
  const progress = reviewProgress(project.stats);
  if (progress.base === 0) return null;
  if (progress.complete) return { status: 'ready', label: 'Ready to approve' };
  if (progress.reviewed > 0) return { status: 'needs_review', label: 'In review' };
  return { status: 'not_started', label: 'Not started' };
}
