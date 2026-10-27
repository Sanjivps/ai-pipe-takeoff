/** Pure helpers for the projects list: search, sorting and review progress. */
import type { ProjectOut, ProjectStats } from '@/api/types';
import type { Status } from '@/components/ui/status';
import { formatInteger, parseApiDate } from '@/lib/format';
import { measuredPipeFt } from '@/lib/projectStats';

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
      return measuredPipeFt(a.stats) - measuredPipeFt(b.stats);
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

// ------------------------------------------------------------------ pipe notes

/**
 * "+120 LF existing · +154 LF reference": pipe beside the counted figure, in words. The one
 * wording for the projects list and the project header (DESIGN_SYSTEM.md §7.2).
 */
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
 * The project's status badge, in the projects list's Status column and next to the project's
 * name alike: `projectStatus`, plus the states before any sheet exists: a drawing set still
 * being read, one whose analysis stopped, or no drawings yet. `stats.analyzing` (any analysis
 * queued or running) says when the project is being analyzed, or `analyzingNow` (the project
 * page's live jobs); an older server doesn't send it, so a drawing set without sheets yet is
 * taken to be still being read.
 */
export function listStatus(
  project: Pick<ProjectOut, 'stats' | 'approval'>,
  analyzingNow = false,
): {
  status: Status;
  label: string;
} {
  const { stats } = project;
  const approved = Boolean(project.approval?.approved);
  const analyzing = analyzingNow
    ? true
    : typeof stats.analyzing === 'boolean'
      ? stats.analyzing
      : undefined;
  if (!approved && count(stats.sheets) === 0) {
    if (count(stats.documents) === 0) return { status: 'not_started', label: 'No drawings yet' };
    // Drawings uploaded but no sheets: still being read, or (when the server says nothing is
    // running) the analysis stopped before any sheet came out.
    if (analyzing !== false) return { status: 'analyzing', label: 'Analyzing' };
    // Stopped by someone on purpose (and nothing else failed): neutral, not an error.
    return count(stats.documents_stopped) > 0 && count(stats.documents_failed) === 0
      ? { status: 'stopped', label: 'Analysis stopped' }
      : { status: 'failed', label: 'Analysis failed' };
  }
  // Sheets, none in the takeoff yet: still to review (the Review column says why).
  return projectStatus(project, analyzing ?? false) ?? { status: 'to_review', label: 'To review' };
}

/**
 * The list's filter: everything, open (not approved, or changed since approval: from "No
 * drawings yet" to "Ready to approve"), or approved and unchanged ("Approved, review open"
 * included: it is approved).
 */
export type ProjectFilter = 'all' | 'active' | 'approved';

export function matchesProjectFilter(
  project: Pick<ProjectOut, 'stats' | 'approval'>,
  filter: ProjectFilter,
): boolean {
  if (filter === 'all') return true;
  const approved = Boolean(project.approval?.approved && !project.approval.stale);
  return filter === 'approved' ? approved : !approved;
}

/**
 * The projects list's tooltip on its Measured pipe figure: plan and vertical pipe when the
 * server reports vertical pipe, then pipe beside the counted figure ("+120 LF existing").
 */
export function pipeBreakdown(stats: ProjectStats): string | undefined {
  const parts: string[] = [];
  const vertical = stats.vertical_pipe_ft;
  if (typeof vertical === 'number' && vertical >= 0.5) {
    const plan = Math.max(0, measuredPipeFt(stats) - vertical);
    // The Sheets tab's group lines say it the same way: "1,057 LF on the plans" "+112 LF vertical".
    parts.push(`${formatInteger(plan)} LF on the plans + ${formatInteger(vertical)} LF vertical`);
  }
  const note = planPipeNote(stats);
  if (note) parts.push(note);
  return parts.length > 0 ? parts.join(' · ') : undefined;
}

// ------------------------------------------------------------------ measured pipe

/**
 * How "Measured pipe" is counted, in the projects list and the project header alike: the same
 * figure as the Takeoff tab.
 */
export const MEASURED_PIPE_INFO =
  'New pipe measured on the plans of the sheets in the takeoff, plus vertical pipe between ' +
  'floors. Existing pipe and pipe shown for reference (counted on another sheet) are left out. ' +
  'Waste is added on the Takeoff tab.';

/** The projects list's column info: the same definition as the project header's. */
export const LIST_PIPE_INFO = MEASURED_PIPE_INFO;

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
  status:
    'changed' | 'approved' | 'needs_review' | 'analyzing' | 'ready' | 'in_review' | 'to_review';
  label: string;
}

/**
 * The one rule for "Approved, review open", read by the project header, its Takeoff tab mark
 * and the projects list (the Takeoff tab's approval card reads the same takeoff's warnings):
 * the takeoff is approved and unchanged, and review work is open now, either a sheet in the
 * takeoff not reviewed or counted items still flagged for review (`stats.items_to_review`,
 * the default takeoff's live count). An older server without that count falls back to the
 * open work recorded at approval.
 */
export function approvalReviewOpen(project: Pick<ProjectOut, 'stats' | 'approval'>): boolean {
  const { stats, approval } = project;
  if (!approval?.approved || approval.stale) return false;
  const progress = reviewProgress(stats);
  if (progress.base > 0 && !progress.complete) return true;
  const items = stats.items_to_review ?? approval.open_items;
  return count(items) > 0;
}

/**
 * Where the project stands, for the badge next to its name: the takeoff's approval first,
 * then analysis in progress, then how far the review has got: "To review" once the analysis
 * is done and no sheet is reviewed yet. Null when no sheet is in the takeoff (`listStatus`
 * adds the states before that).
 */
export function projectStatus(
  project: Pick<ProjectOut, 'stats' | 'approval'>,
  analyzing = false,
): ProjectStatusInfo | null {
  const approval = project.approval;
  if (approval?.approved && approval.stale)
    return { status: 'changed', label: 'Changed since approval' };
  const progress = reviewProgress(project.stats);
  if (approval?.approved) {
    // Approved with sheets or flagged items still to review: amber, so it doesn't read as a
    // finished review.
    return approvalReviewOpen(project)
      ? { status: 'needs_review', label: 'Approved, review open' }
      : { status: 'approved', label: 'Approved' };
  }
  if (analyzing) return { status: 'analyzing', label: 'Analyzing' };
  if (progress.base === 0) return null;
  if (progress.complete) return { status: 'ready', label: 'Ready to approve' };
  // Ordinary progress, not a problem: neutral. Warning is kept for a changed approval.
  if (progress.reviewed > 0) return { status: 'in_review', label: 'In review' };
  return { status: 'to_review', label: 'To review' };
}

/** "Reading the text, 3 of 7 sheets done" → "Reading the text": the step, not its count. */
export function stepName(message: string | null): string | null {
  const name = message
    ?.replace(/[,:;–—-]?\s*\(?\d[\d,]*\s+of\s+[\d,]+.*$/i, '')
    .replace(/[.…\s]+$/, '')
    .trim();
  return name ? name : null;
}

/** "2 sheets couldn’t be read" while sheets of the project failed to read (re-analyze them). */
export function failedSheetsText(stats: Pick<ProjectOut['stats'], 'sheets_failed'>): string | null {
  const n = count(stats.sheets_failed);
  return n > 0 ? `${n} ${n === 1 ? 'sheet' : 'sheets'} couldn’t be read` : null;
}
