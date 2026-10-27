/**
 * Route `/projects/:projectId`: the project header (name and client edit in place, the
 * takeoff's status), the project's figures, the section tabs, and a strip showing analysis
 * in progress. Renders the active tab through `<Outlet />`.
 *
 * Owns the upload queue (shared with the Sheets tab through `UploadsContext`) so an upload
 * keeps going when the estimator switches tabs, and raises a toast when analysis finishes.
 */
import { useQueryClient } from '@tanstack/react-query';
import { Check, FolderX, TriangleAlert } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, Outlet, useLocation, useParams } from 'react-router-dom';

import { cancelJob, isApiError } from '@/api/client';
import {
  useActiveJobs,
  useDocuments,
  useProject,
  useSheets,
  useTakeoff,
  useUpdateProject,
} from '@/api/hooks';
import { queryKeys } from '@/api/queryKeys';
import type { JobOut, ProjectOut, SheetOut, Takeoff } from '@/api/types';
import {
  ErrorPanel,
  MetaDot,
  NavTabs,
  PageContainer,
  RouteTransition,
  useBreadcrumbs,
} from '@/components/layout';
import {
  Button,
  buttonClasses,
  ConfirmDialog,
  EmptyState,
  ProgressBar,
  Skeleton,
  StatGroup,
  StatTile,
  StatusBadge,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import { formatDateTime, formatFraction, formatInteger, formatRelativeDate } from '@/lib/format';
import { jobStepLabel, measuredPipeFt } from '@/lib/projectStats';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { jobTitle, UploadsContext, useJobNotifications, useUploadQueue } from './api';
import { InlineEdit } from './InlineEdit';
import {
  approvalReviewOpen,
  failedSheetsText,
  listStatus,
  MEASURED_PIPE_INFO,
  measuredPipeNote,
  reviewProgress,
  stepName,
} from './projectsModel';
import { needsReview } from './sheetModel';

const SECTIONS = ['sheets', 'takeoff', 'compare', 'activity', 'settings'] as const;
const SECTION_TITLE: Record<(typeof SECTIONS)[number], string> = {
  sheets: 'Sheets',
  takeoff: 'Takeoff',
  compare: 'Compare',
  activity: 'Activity',
  settings: 'Settings',
};

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const project = useProject(projectId);
  const activeJobs = useActiveJobs(projectId);
  const sheets = useSheets(projectId);
  const uploads = useUploadQueue(projectId);
  useJobNotifications(projectId, activeJobs.data);
  const notFound = Boolean(
    project.error && !project.data && isApiError(project.error) && project.error.isNotFound,
  );
  useBreadcrumbs([
    { label: 'Projects', to: '/' },
    { label: notFound ? 'Not found' : (project.data?.name ?? 'Project') },
  ]);
  const { pathname } = useLocation();
  const section = SECTIONS.find((s) => pathname.endsWith(`/${s}`)) ?? 'sheets';
  useDocumentTitle(project.data ? `${SECTION_TITLE[section]} – ${project.data.name}` : null);

  const toReview = useMemo(() => (sheets.data ?? []).filter(needsReview).length, [sheets.data]);
  // Until the sheets arrive, the project's own counts say whether the Sheets tab will carry a
  // "to review" count: its space is kept (invisible) so the tabs don't shift when it lands.
  // Before the project itself is known, a one-digit count is assumed (most projects have
  // sheets left to review).
  const expectedToReview = project.data
    ? Math.max(
        0,
        (project.data.stats.sheets_included ?? 0) -
          (project.data.stats.sheets_included_reviewed ?? 0),
      )
    : 1;
  // "5 to review", in words: a bare count next to "Sheets" would read as the number of sheets.
  const sheetsBadge = sheets.data ? (
    toReview > 0 ? (
      <ToReviewBadge count={toReview} />
    ) : undefined
  ) : expectedToReview > 0 ? (
    <ToReviewBadge count={expectedToReview} className="invisible" aria-hidden="true" />
  ) : undefined;

  if (notFound) {
    return (
      <PageContainer>
        <EmptyState
          icon={<FolderX />}
          title="Project not found"
          headingLevel={1}
          description="It may have been deleted, or the link is out of date."
          action={
            <Link to="/" className={buttonClasses({ variant: 'primary' })}>
              Go to projects
            </Link>
          }
        />
      </PageContainer>
    );
  }
  if (project.error && !project.data) {
    return (
      <PageContainer>
        <ErrorPanel
          title="Couldn’t load the project"
          headingLevel={1}
          error={project.error}
          onRetry={() => void project.refetch()}
        />
      </PageContainer>
    );
  }

  const approval = project.data?.approval ?? null;
  return (
    <UploadsContext.Provider value={uploads}>
      <div className="border-b border-line bg-surface">
        <PageContainer className="pb-0">
          <ProjectHeader
            project={project.data}
            analyzing={(activeJobs.data?.length ?? 0) > 0 || project.data?.stats.analyzing === true}
          />
          <NavTabs
            className="mt-4 border-b-0 print:hidden"
            aria-label="Project sections"
            items={[
              {
                to: 'sheets',
                label: 'Sheets',
                badge: sheetsBadge,
              },
              {
                to: 'takeoff',
                label: 'Takeoff',
                badge: approval?.approved ? (
                  <ApprovalMark
                    stale={approval.stale}
                    reviewOpen={project.data ? approvalReviewOpen(project.data) : false}
                  />
                ) : undefined,
              },
              { to: 'compare', label: 'Compare' },
              { to: 'activity', label: 'Activity' },
              { to: 'settings', label: 'Settings' },
            ]}
          />
        </PageContainer>
      </div>
      <ActiveJobsStrip projectId={projectId} jobs={activeJobs.data} />
      <PageContainer>
        <RouteTransition>
          <Outlet />
        </RouteTransition>
      </PageContainer>
    </UploadsContext.Provider>
  );
}

/** The Sheets tab's "5 to review": sheets in the takeoff not yet marked reviewed. */
function ToReviewBadge({
  count,
  className,
  'aria-hidden': ariaHidden,
}: {
  count: number;
  className?: string;
  'aria-hidden'?: 'true';
}) {
  return (
    <span
      aria-hidden={ariaHidden}
      title={`${formatInteger(count)} ${count === 1 ? 'sheet' : 'sheets'} in the takeoff not reviewed yet`}
      className={cn(
        'num inline-flex h-[18px] items-center whitespace-nowrap rounded-full bg-muted px-1.5 text-2xs font-medium text-ink-muted',
        className,
      )}
    >
      {formatInteger(count)} to review
    </span>
  );
}

/**
 * The takeoff's approval after the Takeoff tab label: a green check when approved, an amber
 * triangle and "Changed" when the takeoff moved on since. The full phrase is in the title and
 * for screen readers, so the mark never relies on colour alone.
 */
function ApprovalMark({ stale, reviewOpen }: { stale: boolean; reviewOpen: boolean }) {
  // Approved with sheets or flagged items still to review: amber like a changed approval, in
  // its own words.
  const open = !stale && reviewOpen;
  const phrase = stale ? 'Changed since approval' : open ? 'Approved, review open' : 'Approved';
  return (
    <span
      title={phrase}
      className={cn(
        'inline-flex items-center gap-1 text-2xs font-medium [&_svg]:size-3.5 [&_svg]:shrink-0',
        stale || open ? 'text-warning-fg' : 'text-success',
      )}
    >
      {stale || open ? (
        <>
          <TriangleAlert aria-hidden="true" className="text-warning" />
          <span aria-hidden="true">{stale ? 'Changed' : 'Review open'}</span>
        </>
      ) : (
        <Check aria-hidden="true" strokeWidth={2.5} />
      )}
      <span className="sr-only">({phrase})</span>
    </span>
  );
}

// ------------------------------------------------------------------ header

function ProjectHeader({
  project,
  analyzing,
}: {
  project: ProjectOut | undefined;
  analyzing: boolean;
}) {
  if (!project) {
    // The same boxes as the loaded header (title row, meta line, figures strip), so nothing
    // below moves when the project arrives.
    return (
      <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading project">
        <div className="min-w-0">
          <div className={TITLE_ROW}>
            <Skeleton className="h-8 w-80 max-w-full" />
          </div>
          <div className={META_ROW}>
            <Skeleton className="h-4 w-56" />
          </div>
        </div>
        <Skeleton className={FIGURES_HEIGHT} />
      </div>
    );
  }
  return <LoadedProjectHeader project={project} analyzing={analyzing} />;
}

/** Fixed heights for the header rows, shared by the skeleton (no layout shift on load). */
const TITLE_ROW = 'flex min-h-9 min-w-0 items-center gap-3';
const META_ROW = 'mt-1 flex min-h-7 flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-muted';
/** The figures strip's height (compact tiles with a note line). */
const FIGURES_HEIGHT = 'h-20 w-full';

function LoadedProjectHeader({ project, analyzing }: { project: ProjectOut; analyzing: boolean }) {
  const update = useUpdateProject(project.id);
  const canEdit = useCanEdit();
  // The same badge as the project's row in the projects list ("No drawings yet" included).
  const status = listStatus(project, analyzing);
  // Sheets whose reading failed (re-analyze them on the Sheets tab).
  const failedSheets = analyzing ? null : failedSheetsText(project.stats);

  return (
    <div className="flex flex-col gap-4">
      <div className="min-w-0">
        <div className={TITLE_ROW}>
          <InlineEdit
            value={project.name}
            label="Project name"
            editLabel="Rename project"
            required
            readOnly={!canEdit}
            onSave={(name) => update.mutateAsync({ name })}
            inputClassName="h-9 w-[min(36rem,80vw)] text-2xl font-semibold"
            renderValue={(name) => (
              <h1 className="truncate text-3xl font-semibold text-ink">{name}</h1>
            )}
          />
          {status ? (
            <StatusBadge status={status.status} className="shrink-0">
              {status.label}
            </StatusBadge>
          ) : null}
          {failedSheets ? (
            <StatusBadge status="failed" className="shrink-0">
              {failedSheets}
            </StatusBadge>
          ) : null}
        </div>
        <div className={META_ROW}>
          <InlineEdit
            value={project.client ?? ''}
            label="Client"
            editLabel="Edit client"
            emptyLabel="Add client"
            readOnly={!canEdit}
            onSave={(client) => update.mutateAsync({ client: client || null })}
            inputClassName="h-7 w-72 text-sm"
            renderValue={(client) => <span className="truncate text-ink-muted">{client}</span>}
          />
          {project.client || canEdit ? <MetaDot /> : null}
          <span className="text-ink-subtle">
            Updated{' '}
            <time dateTime={project.updated_at} title={formatDateTime(project.updated_at)}>
              {formatRelativeDate(project.updated_at)}
            </time>
          </span>
        </div>
      </div>

      {project.stats.sheets > 0 ? <ProjectFigures project={project} /> : null}
    </div>
  );
}

/**
 * The project's figures, defined as the Takeoff tab defines them. Measured pipe and the
 * counts come from the takeoff itself (new pipe on the included sheets plus vertical pipe,
 * before waste), so the header and the Takeoff tab always agree.
 */
function ProjectFigures({ project }: { project: ProjectOut }) {
  const takeoff = useTakeoff(project.id);
  const progress = reviewProgress(project.stats);
  const summary: Takeoff['summary'] | undefined = takeoff.data?.summary;
  const loading = takeoff.isPending;
  // Existing pipe counts in the takeoff when the project includes it: then it isn't extra.
  const existingCounted = takeoff.data?.lines.some((l) => l.existing) ?? false;
  const left = progress.base - progress.reviewed;

  return (
    <StatGroup aria-label="Project figures" className="[&>*]:py-2.5">
      <StatTile
        size="sm"
        label="Sheets"
        value={project.stats.sheets}
        format={formatInteger}
        note={
          progress.base === project.stats.sheets
            ? 'All in the takeoff'
            : `${formatInteger(progress.base)} in the takeoff`
        }
      />
      <StatTile
        size="sm"
        label="Sheets reviewed"
        value={progress.base > 0 ? progress.reviewed : '—'}
        format={formatInteger}
        unit={progress.base > 0 ? `of ${formatInteger(progress.base)}` : undefined}
        note={
          progress.base === 0 ? (
            'No sheets in the takeoff'
          ) : progress.complete ? (
            'All reviewed'
          ) : (
            <span className="flex items-center gap-2">
              <ProgressBar
                value={progress.fraction}
                label="Sheets reviewed"
                tone="success"
                className="w-16"
              />
              {formatInteger(left)} to go
            </span>
          )
        }
      />
      <StatTile
        size="sm"
        // A fresh tile once the takeoff arrives: the first figure shows as-is, no count-up.
        key={loading ? 'Measured pipe-loading' : 'Measured pipe'}
        label="Measured pipe"
        info={MEASURED_PIPE_INFO}
        loading={loading}
        value={summary ? summary.total_pipe_ft : measuredPipeFt(project.stats)}
        format={formatInteger}
        unit="LF"
        note={measuredPipeNote(project.stats, { existingCounted }) ?? 'Before waste'}
      />
      <StatTile
        size="sm"
        // A fresh tile once the takeoff arrives: the first figure shows as-is, no count-up.
        key={loading ? 'Fittings-loading' : 'Fittings'}
        label="Fittings"
        loading={loading}
        value={summary ? summary.fittings : project.stats.fittings}
        format={formatInteger}
        unit="EA"
      />
      <StatTile
        size="sm"
        // A fresh tile once the takeoff arrives: the first figure shows as-is, no count-up.
        key={loading ? 'Fixtures-loading' : 'Fixtures'}
        label="Fixtures"
        loading={loading}
        value={summary ? summary.fixtures : project.stats.fixtures}
        format={formatInteger}
        unit="EA"
      />
    </StatGroup>
  );
}

// ------------------------------------------------------------------ jobs

/**
 * One line per running analysis: what is being analyzed, the current step, progress. The
 * percentage is each line's progress bar (read on demand, not announced); a live region that
 * stays mounted says only when a step starts. The finished analysis is announced by its toast.
 */
function ActiveJobsStrip({ projectId, jobs }: { projectId: string; jobs: JobOut[] | undefined }) {
  const documents = useDocuments(projectId);
  const sheets = useSheets(projectId);
  const announcement = useStepAnnouncement(jobs, documents.data, sheets.data);

  return (
    <>
      <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {announcement}
      </p>
      {jobs && jobs.length > 0 ? (
        <div className="border-b border-line bg-surface duration-base animate-in fade-in-0 print:hidden">
          <PageContainer className="flex flex-col gap-3 py-3">
            {jobs.map((job) => (
              <JobLine key={job.id} job={job} documents={documents.data} sheets={sheets.data} />
            ))}
          </PageContainer>
        </div>
      ) : null}
    </>
  );
}

/**
 * What the live region says: "Analyzing set.pdf: step 2 of 3, finding pipe", once when a job
 * starts or moves to another step (each poll's new percentage or count is left out), and
 * nothing once no job is running.
 */
function useStepAnnouncement(
  jobs: JobOut[] | undefined,
  documents: Parameters<typeof jobTitle>[1],
  sheets: readonly SheetOut[] | undefined,
): string {
  const said = useRef(new Map<string, string>());
  const [text, setText] = useState('');
  useEffect(() => {
    const now = new Set<string>();
    for (const job of jobs ?? []) {
      now.add(job.id);
      const key = `${job.status}:${job.step ?? ''}`;
      if (said.current.get(job.id) === key) continue;
      said.current.set(job.id, key);
      const title = jobTitle(job, documents, sheets);
      if (job.status === 'queued') {
        setText(`${title}: waiting to start.`);
        continue;
      }
      const step = jobStepLabel(job);
      const name = stepName(job.message);
      const what = [step, name?.replace(/^\p{Lu}(?=\p{Ll})/u, (c) => c.toLowerCase())]
        .filter(Boolean)
        .join(', ');
      setText(`${title}${what ? `: ${what.replace(/^S/, 's')}` : ''}.`);
    }
    for (const id of [...said.current.keys()]) if (!now.has(id)) said.current.delete(id);
    // Nothing running: the last step must not stay in the page for screen readers to find
    // later ("Analyzing …" after the job finished). Clearing it announces nothing.
    if (jobs && jobs.length === 0) setText('');
  }, [jobs, documents, sheets]);
  return text;
}

function JobLine({
  job,
  documents,
  sheets,
}: {
  job: JobOut;
  documents: Parameters<typeof jobTitle>[1];
  sheets: readonly SheetOut[] | undefined;
}) {
  const title = jobTitle(job, documents, sheets);
  const queued = job.status === 'queued';
  const step = queued ? null : jobStepLabel(job);
  const canEdit = useCanEdit();
  const qc = useQueryClient();
  const [confirmStop, setConfirmStop] = useState(false);
  return (
    <div className="flex items-center gap-4">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <p className="flex min-w-0 items-baseline gap-2 text-sm">
          <span className="truncate font-medium text-ink">{title}</span>
          {step ? <span className="num shrink-0 text-ink-subtle">{step}</span> : null}
          <span className="truncate text-ink-muted">
            {queued ? 'Waiting to start' : (job.message ?? 'Analyzing…')}
          </span>
        </p>
        <ProgressBar value={queued ? null : job.progress} label={title} />
      </div>
      <span className="num w-10 shrink-0 text-right text-sm font-medium text-ink-muted">
        {queued ? '' : formatFraction(job.progress)}
      </span>
      {canEdit ? (
        <>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Stop: ${title}`}
            onClick={() => setConfirmStop(true)}
          >
            Stop
          </Button>
          <ConfirmDialog
            open={confirmStop}
            onOpenChange={setConfirmStop}
            title="Stop this analysis?"
            description="The work done so far is discarded. You can analyze the drawing set again later."
            confirmLabel="Stop analysis"
            tone="danger"
            onConfirm={async () => {
              try {
                await cancelJob(job.id);
              } catch (err) {
                if (!(isApiError(err) && err.isConflict)) throw err; // already finished
              }
              await qc.invalidateQueries({ queryKey: queryKeys.activeJobs(job.project_id) });
            }}
          />
        </>
      ) : null}
    </div>
  );
}
