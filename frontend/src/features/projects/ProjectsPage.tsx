/**
 * Route `/`: the projects list. First run shows the three-step path into a takeoff;
 * afterwards a searchable, sortable table with sheet count, review progress and pipe LF.
 */
import { FolderOpen, MoreHorizontal, Plus, Search, Trash2, X } from 'lucide-react';
import { useMemo, useState, type MouseEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useDeleteProject, useProjects } from '@/api/hooks';
import type { ProjectOut } from '@/api/types';
import { ErrorPanel, PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';
import { useCanEdit } from '@/features/auth';
import {
  Button,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  IconButton,
  Input,
  ProgressBar,
  Skeleton,
  Table,
  TableContainer,
  TBody,
  TD,
  TH,
  THead,
  toast,
  TR,
} from '@/components/ui';
import { EMPTY, formatDateTime, formatInteger, formatRelativeDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { NewProjectDialog } from './NewProjectDialog';
import {
  DEFAULT_PROJECT_SORT,
  filterProjects,
  nextSort,
  PLAN_PIPE_TITLE,
  planPipeNote,
  reviewProgress,
  sortProjects,
  type ProjectSort,
  type ProjectSortKey,
} from './projectsModel';

export function ProjectsPage() {
  useDocumentTitle('Projects');
  useBreadcrumbs([{ label: 'Projects' }]);
  const projects = useProjects();
  const [creating, setCreating] = useState(false);
  const [toDelete, setToDelete] = useState<ProjectOut | null>(null);
  const remove = useDeleteProject();
  // View-only accounts see every project but can't create or delete one.
  const canEdit = useCanEdit();

  const list = projects.data ?? [];
  const firstRun = projects.isSuccess && list.length === 0;

  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader
        title="Projects"
        description={
          firstRun ? undefined : 'Each project holds one job’s drawings, sheets and takeoff.'
        }
        actions={
          firstRun || !canEdit ? undefined : (
            <Button variant="primary" leftIcon={<Plus />} onClick={() => setCreating(true)}>
              New project
            </Button>
          )
        }
      />

      {projects.isPending ? (
        <ProjectsTableSkeleton />
      ) : !projects.data ? (
        <ErrorPanel
          title="Couldn’t load projects"
          error={projects.error}
          onRetry={() => void projects.refetch()}
          showHomeLink={false}
        />
      ) : firstRun ? (
        <FirstRun onCreate={canEdit ? () => setCreating(true) : undefined} />
      ) : (
        <ProjectsTable projects={list} onDelete={canEdit ? setToDelete : undefined} />
      )}

      <NewProjectDialog open={creating} onOpenChange={setCreating} />
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete ${toDelete?.name ?? 'project'}?`}
        description="Its drawings, sheets and takeoff are removed. This can’t be undone."
        confirmLabel="Delete project"
        tone="danger"
        onConfirm={async () => {
          if (!toDelete) return;
          await remove.mutateAsync(toDelete.id);
          toast.success('Project deleted', toDelete.name);
        }}
      />
    </PageContainer>
  );
}

// ------------------------------------------------------------------ first run

const STEPS = [
  {
    title: 'Create a project',
    text: 'One project per job. Add the client so it’s easy to find later.',
  },
  {
    title: 'Upload the drawing set',
    text: 'Drop the plumbing and mechanical drawings (PDF, DXF or DWG). Sheets are sorted, and pipes, fittings and fixtures are detected for you.',
  },
  {
    title: 'Review and export',
    text: 'Check each sheet on the drawing, fix anything that’s off, then export the material takeoff to Excel.',
  },
] as const;

/** `onCreate` is left out for view-only accounts: they wait for a project to be shared. */
function FirstRun({ onCreate }: { onCreate?: () => void }) {
  return (
    <section
      aria-labelledby="first-run-title"
      className="rounded-md border border-line bg-surface px-6 py-10 sm:px-10"
    >
      <h2 id="first-run-title" className="text-2xl font-semibold text-ink">
        Start your first takeoff
      </h2>
      <p className="mt-1 max-w-2xl text-base text-ink-muted">
        Turn a piping drawing set into measured pipe by system and size, fitting and fixture counts,
        and a material list in three steps.
      </p>
      <ol className="mt-8 grid gap-6 md:grid-cols-3">
        {STEPS.map((step, i) => (
          <li key={step.title} className="flex gap-3">
            <span
              aria-hidden="true"
              className="num flex size-7 shrink-0 items-center justify-center rounded-full border border-accent-muted bg-accent-subtle text-sm font-semibold text-accent-fg"
            >
              {i + 1}
            </span>
            <div>
              <h3 className="text-base font-semibold text-ink">{step.title}</h3>
              <p className="mt-1 text-sm text-ink-muted">{step.text}</p>
            </div>
          </li>
        ))}
      </ol>
      {onCreate ? (
        <Button variant="primary" size="lg" leftIcon={<Plus />} onClick={onCreate} className="mt-8">
          New project
        </Button>
      ) : (
        <p className="mt-8 text-sm text-ink-muted">
          Your account is view-only. Projects appear here once an estimator or an admin creates
          them.
        </p>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ table

function ProjectsTable({
  projects,
  onDelete,
}: {
  projects: ProjectOut[];
  /** Left out for view-only accounts (no delete action). */
  onDelete?: (project: ProjectOut) => void;
}) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<ProjectSort>(DEFAULT_PROJECT_SORT);

  const rows = useMemo(
    () => sortProjects(filterProjects(projects, query), sort),
    [projects, query, sort],
  );

  const sortProps = (key: ProjectSortKey) => ({
    sort: sort.key === key ? sort.dir : (false as const),
    onSort: () => setSort((s) => nextSort(s, key)),
  });

  const openRow = (event: MouseEvent<HTMLTableRowElement>, project: ProjectOut) => {
    // Links, buttons and menus inside the row handle their own clicks.
    if ((event.target as HTMLElement).closest('a,button,[role="menuitem"]')) return;
    navigate(`/projects/${project.id}`);
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <Input
          type="search"
          aria-label="Search projects"
          placeholder="Search by project or client"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          leftIcon={<Search />}
          wrapperClassName="w-full max-w-sm"
        />
        <p className="num text-sm text-ink-subtle">
          {query ? `${rows.length} of ${projects.length}` : `${projects.length}`}{' '}
          {projects.length === 1 ? 'project' : 'projects'}
        </p>
      </div>

      <TableContainer className="overflow-visible">
        <Table>
          <THead className="top-12">
            <TR>
              <TH {...sortProps('name')}>Project</TH>
              <TH numeric width={96} {...sortProps('sheets')}>
                Sheets
              </TH>
              <TH width={220}>Review</TH>
              <TH numeric width={128} {...sortProps('pipe')}>
                <span title={PLAN_PIPE_TITLE}>Plan pipe</span>
              </TH>
              <TH width={136} {...sortProps('updated')}>
                Updated
              </TH>
              <TH width={48}>
                <span className="sr-only">Actions</span>
              </TH>
            </TR>
          </THead>
          <TBody>
            {rows.map((project) => (
              <ProjectRow
                key={project.id}
                project={project}
                onClick={(e) => openRow(e, project)}
                onDelete={onDelete ? () => onDelete(project) : undefined}
              />
            ))}
          </TBody>
        </Table>
        {rows.length === 0 ? (
          <EmptyState
            compact
            icon={<Search />}
            title={`No projects match “${query.trim()}”`}
            description="Search looks at project names and clients."
            action={
              <Button leftIcon={<X />} onClick={() => setQuery('')}>
                Clear search
              </Button>
            }
          />
        ) : null}
      </TableContainer>
    </div>
  );
}

function ProjectRow({
  project,
  onClick,
  onDelete,
}: {
  project: ProjectOut;
  onClick: (event: MouseEvent<HTMLTableRowElement>) => void;
  onDelete?: () => void;
}) {
  const navigate = useNavigate();
  const { stats } = project;
  const progress = reviewProgress(stats);

  return (
    <TR interactive onClick={onClick}>
      <TD className="py-2.5">
        <Link
          to={`/projects/${project.id}`}
          className="focus-ring rounded font-medium text-ink hover:text-accent"
        >
          {project.name}
        </Link>
        <p className="text-xs text-ink-subtle">{project.client || 'No client'}</p>
      </TD>
      <TD numeric muted={stats.sheets === 0}>
        {stats.sheets > 0 ? formatInteger(stats.sheets) : EMPTY}
      </TD>
      <TD>
        {progress.total === 0 ? (
          <span className="text-sm text-ink-subtle">No drawings yet</span>
        ) : progress.base === 0 ? (
          <span className="text-sm text-ink-subtle">No sheet included</span>
        ) : (
          <div className="flex flex-col gap-1.5">
            <ProgressBar
              value={progress.fraction}
              label={`${project.name}: sheets reviewed`}
              tone={progress.complete ? 'success' : 'accent'}
              className="max-w-40"
            />
            <span className="num text-xs text-ink-muted">
              {progress.reviewed} of {progress.base} reviewed
            </span>
          </div>
        )}
      </TD>
      <TD numeric muted={stats.total_pipe_ft <= 0}>
        {stats.total_pipe_ft > 0 ? `${formatInteger(stats.total_pipe_ft)} LF` : EMPTY}
        {/* Existing (E) and reference-only pipe, apart from the plan pipe the takeoff counts. */}
        {planPipeNote(stats) ? (
          <p className="text-xs text-ink-subtle">{planPipeNote(stats)}</p>
        ) : null}
      </TD>
      <TD muted>
        <time dateTime={project.updated_at} title={formatDateTime(project.updated_at)}>
          {formatRelativeDate(project.updated_at)}
        </time>
      </TD>
      <TD align="right" className="px-2">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton
              label={`Actions for ${project.name}`}
              tooltip={false}
              icon={<MoreHorizontal />}
              size="sm"
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem
              icon={<FolderOpen />}
              onSelect={() => navigate(`/projects/${project.id}`)}
            >
              Open project
            </DropdownMenuItem>
            {onDelete ? (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem icon={<Trash2 />} danger onSelect={onDelete}>
                  Delete project
                </DropdownMenuItem>
              </>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </TD>
    </TR>
  );
}

function ProjectsTableSkeleton() {
  return (
    <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading projects">
      <Skeleton className="h-8 w-full max-w-sm" />
      <div className="overflow-hidden rounded-md border border-line bg-surface">
        <div className="h-9 border-b border-line bg-subtle" />
        {Array.from({ length: 4 }, (_, i) => (
          <div
            key={i}
            className="flex items-center gap-6 border-b border-line px-3 py-3 last:border-0"
          >
            <div className="flex flex-1 flex-col gap-1.5">
              <Skeleton className="h-4 w-56" />
              <Skeleton className="h-3 w-32" />
            </div>
            <Skeleton className="h-4 w-10" />
            <Skeleton className="h-2 w-40" />
            <Skeleton className="h-4 w-20" />
            <Skeleton className="h-4 w-24" />
          </div>
        ))}
      </div>
    </div>
  );
}
