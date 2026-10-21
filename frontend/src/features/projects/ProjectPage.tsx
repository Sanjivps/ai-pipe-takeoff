/**
 * Route `/projects/:projectId`: project header (name and client edit in place), the
 * Sheets | Takeoff | Settings tabs, and a strip showing analysis jobs in progress.
 * Renders the active tab through `<Outlet />`.
 *
 * Owns the upload queue (shared with the Sheets tab through `UploadsContext`) so an upload
 * keeps going when the estimator switches tabs, and raises a toast when analysis finishes.
 */
import { Outlet, useLocation, useParams } from 'react-router-dom';

import { isApiError } from '@/api/client';
import { useActiveJobs, useDocuments, useProject, useSheets, useUpdateProject } from '@/api/hooks';
import type { JobOut, ProjectOut } from '@/api/types';
import {
  ErrorPanel,
  NavTabs,
  NotFoundPage,
  PageContainer,
  useBreadcrumbs,
} from '@/components/layout';
import { ProgressBar, Skeleton, Spinner } from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { formatDateTime, formatFraction, formatInteger, formatRelativeDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { jobTitle, UploadsContext, useJobNotifications, useUploadQueue } from './api';
import { InlineEdit } from './InlineEdit';
import { reviewProgress } from './projectsModel';

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const project = useProject(projectId);
  const activeJobs = useActiveJobs(projectId);
  const uploads = useUploadQueue(projectId);
  useJobNotifications(projectId, activeJobs.data);
  useBreadcrumbs([{ label: 'Projects', to: '/' }, { label: project.data?.name ?? 'Project' }]);
  const { pathname } = useLocation();
  const section = pathname.endsWith('/takeoff')
    ? 'Takeoff'
    : pathname.endsWith('/settings')
      ? 'Settings'
      : pathname.endsWith('/activity')
        ? 'Activity'
        : pathname.endsWith('/compare')
          ? 'Compare'
          : 'Sheets';
  useDocumentTitle(project.data ? `${section} – ${project.data.name}` : null);

  if (project.error && !project.data) {
    if (isApiError(project.error) && project.error.isNotFound) return <NotFoundPage />;
    return (
      <ErrorPanel
        title="Couldn’t load the project"
        error={project.error}
        onRetry={() => void project.refetch()}
      />
    );
  }

  return (
    <UploadsContext.Provider value={uploads}>
      <div className="border-b border-line bg-surface">
        <PageContainer className="pb-0">
          <ProjectHeader project={project.data} />
          <NavTabs
            className="mt-4 border-b-0 print:hidden"
            aria-label="Project sections"
            items={[
              { to: 'sheets', label: 'Sheets' },
              { to: 'takeoff', label: 'Takeoff' },
              { to: 'compare', label: 'Compare' },
              { to: 'activity', label: 'Activity' },
              { to: 'settings', label: 'Settings' },
            ]}
          />
        </PageContainer>
      </div>
      <ActiveJobsStrip projectId={projectId} jobs={activeJobs.data} />
      <PageContainer>
        <Outlet />
      </PageContainer>
    </UploadsContext.Provider>
  );
}

// ------------------------------------------------------------------ header

function ProjectHeader({ project }: { project: ProjectOut | undefined }) {
  if (!project) {
    return (
      <div className="flex flex-col gap-2" aria-busy="true">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-4 w-48" />
      </div>
    );
  }
  return <LoadedProjectHeader project={project} />;
}

function LoadedProjectHeader({ project }: { project: ProjectOut }) {
  const update = useUpdateProject(project.id);
  const canEdit = useCanEdit();
  const progress = reviewProgress(project.stats);

  return (
    <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-4">
      <div className="min-w-0 flex-1">
        <InlineEdit
          value={project.name}
          label="Project name"
          editLabel="Rename project"
          required
          readOnly={!canEdit}
          onSave={(name) => update.mutateAsync({ name })}
          inputClassName="h-9 max-w-xl text-2xl font-semibold"
          renderValue={(name) => (
            <h1 className="truncate text-3xl font-semibold text-ink">{name}</h1>
          )}
        />
        <div className="mt-1 flex min-h-7 flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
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
          <span className="text-ink-subtle">
            Updated{' '}
            <time dateTime={project.updated_at} title={formatDateTime(project.updated_at)}>
              {formatRelativeDate(project.updated_at)}
            </time>
          </span>
        </div>
      </div>

      {project.stats.sheets > 0 ? (
        <dl className="flex max-w-full shrink-0 items-stretch divide-x divide-line rounded-md border border-line">
          <HeaderStat label="Sheets" value={formatInteger(project.stats.sheets)} />
          <HeaderStat
            label="Reviewed"
            value={
              progress.base > 0
                ? `${formatInteger(progress.reviewed)} of ${formatInteger(progress.base)}`
                : 'No sheet included'
            }
            title={progress.base > 0 ? formatFraction(progress.fraction) : undefined}
          />
          <HeaderStat
            label="New pipe"
            value={`${formatInteger(project.stats.total_pipe_ft)} LF`}
            note={
              project.stats.existing_pipe_ft > 0
                ? `+${formatInteger(project.stats.existing_pipe_ft)} LF existing`
                : undefined
            }
          />
        </dl>
      ) : null}
    </div>
  );
}

function HeaderStat({
  label,
  value,
  title,
  note,
}: {
  label: string;
  value: string;
  title?: string;
  /** Small secondary figure next to the value. */
  note?: string;
}) {
  return (
    <div className="flex flex-col px-4 py-2" title={title}>
      <dt className="text-xs text-ink-subtle">{label}</dt>
      <dd className="num flex flex-wrap items-baseline gap-x-2 text-lg font-semibold text-ink">
        {value}
        {note ? <span className="text-xs font-normal text-ink-subtle">{note}</span> : null}
      </dd>
    </div>
  );
}

// ------------------------------------------------------------------ jobs

/** One line per running analysis: what is being analyzed, the current step, progress. */
function ActiveJobsStrip({ projectId, jobs }: { projectId: string; jobs: JobOut[] | undefined }) {
  const documents = useDocuments(projectId);
  const sheets = useSheets(projectId);
  if (!jobs || jobs.length === 0) return null;

  return (
    <div className="border-b border-accent-muted bg-accent-subtle print:hidden">
      <PageContainer className="flex flex-col gap-3 py-3">
        {jobs.map((job) => {
          const title = jobTitle(job, documents.data, sheets.data);
          const queued = job.status === 'queued';
          return (
            <div key={job.id} className="flex flex-col gap-1.5">
              <div className="flex items-center gap-3 text-sm">
                <Spinner size="sm" className="shrink-0 text-accent" />
                <p className="min-w-0 flex-1 truncate">
                  <span className="font-medium text-ink">{title}</span>
                  <span className="ml-3 text-ink-muted">
                    {queued ? 'Waiting to start' : (job.message ?? 'Working')}
                  </span>
                </p>
                {!queued ? (
                  <span className="num shrink-0 text-xs font-medium text-accent-fg">
                    {formatFraction(job.progress)}
                  </span>
                ) : null}
              </div>
              <ProgressBar value={queued ? null : job.progress} label={title} />
            </div>
          );
        })}
      </PageContainer>
    </div>
  );
}
