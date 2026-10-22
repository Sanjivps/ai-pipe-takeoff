/**
 * Route `/`: the projects list. First run shows the three-step path into a takeoff;
 * afterwards a searchable, filterable, sortable table with each project's status, review
 * progress, sheets and pipe.
 */
import {
  ChevronRight,
  FolderOpen,
  Info,
  MoreHorizontal,
  Pencil,
  Plus,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import { useMemo, useState, type MouseEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useDeleteProject, useProjects } from '@/api/hooks';
import type { ProjectOut } from '@/api/types';
import { ErrorPanel, PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';
import { LogoMark } from '@/components/layout/Logo';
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
  Kbd,
  ProgressBar,
  RowActions,
  SegmentedControl,
  StatusBadge,
  Table,
  TableContainer,
  TableSkeletonRows,
  TBody,
  TD,
  TH,
  THead,
  toast,
  Tooltip,
  TR,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { EMPTY, formatDateTime, formatInteger, formatRelativeDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { EditProjectDialog } from './EditProjectDialog';
import { NewProjectDialog } from './NewProjectDialog';
import {
  DEFAULT_PROJECT_SORT,
  filterProjects,
  LIST_PIPE_INFO,
  matchesProjectFilter,
  nextSort,
  pipeBreakdown,
  listStatus,
  reviewProgress,
  sortProjects,
  type ProjectFilter,
  type ProjectSort,
  type ProjectSortKey,
} from './projectsModel';

const COLUMNS = 7;

export function ProjectsPage() {
  useDocumentTitle('Projects');
  useBreadcrumbs([{ label: 'Projects' }]);
  const projects = useProjects();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<ProjectOut | null>(null);
  const [toDelete, setToDelete] = useState<ProjectOut | null>(null);
  const remove = useDeleteProject();
  // View-only accounts see every project but can't create, edit or delete one.
  const canEdit = useCanEdit();

  const list = projects.data ?? [];
  const firstRun = projects.isSuccess && list.length === 0;
  // Show the failure as soon as the first attempt fails instead of a long skeleton while the
  // query retries in the background; "Try again" refetches right away.
  const failed = !projects.data && (projects.isError || projects.failureCount > 0);

  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader
        title="Projects"
        actions={
          firstRun || failed || !canEdit ? undefined : (
            <Button variant="primary" leftIcon={<Plus />} onClick={() => setCreating(true)}>
              New project
            </Button>
          )
        }
      />

      {failed ? (
        <ErrorPanel
          title="Couldn’t load projects"
          error={projects.error ?? projects.failureReason}
          onRetry={() => void projects.refetch()}
          showHomeLink={false}
        />
      ) : firstRun ? (
        <FirstRun onCreate={canEdit ? () => setCreating(true) : undefined} />
      ) : (
        <ProjectsTable
          projects={projects.data}
          onEdit={canEdit ? setEditing : undefined}
          onDelete={canEdit ? setToDelete : undefined}
        />
      )}

      <NewProjectDialog open={creating} onOpenChange={setCreating} />
      <EditProjectDialog project={editing} onOpenChange={(open) => !open && setEditing(null)} />
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete ${toDelete?.name ?? 'project'}?`}
        description="All of its drawings, sheets and takeoff items are removed. This can’t be undone."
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
    text: 'Add the plumbing and mechanical drawings as PDF, DXF or DWG. Sheets are sorted and pipes, fittings and fixtures are found for you.',
  },
  {
    title: 'Review and export',
    text: 'Check each sheet on the drawing, correct anything that’s off, then export the takeoff to Excel.',
  },
] as const;

/** `onCreate` is left out for view-only accounts: they wait for a project to be shared. */
function FirstRun({ onCreate }: { onCreate?: () => void }) {
  return (
    <section
      aria-labelledby="first-run-title"
      className="mx-auto mt-2 w-full max-w-[720px] rounded-lg border border-line bg-surface px-6 py-10 duration-slow ease-out animate-in fade-in-0 slide-in-from-bottom-1 sm:px-12"
    >
      <div className="flex flex-col items-center text-center">
        <LogoMark className="size-10" />
        <h2 id="first-run-title" className="mt-5 text-3xl font-semibold text-ink">
          Start your first takeoff
        </h2>
        <p className="mt-2 max-w-md text-base text-ink-muted">
          Turn a piping drawing set into measured pipe by system and size, fitting and fixture
          counts, and a material list.
        </p>
      </div>
      <ol className="mx-auto mt-8 flex max-w-lg flex-col">
        {STEPS.map((step, i) => (
          <li key={step.title} className="relative flex gap-4 pb-6 last:pb-0">
            {i < STEPS.length - 1 ? (
              <span
                aria-hidden="true"
                className="absolute bottom-0 left-[13px] top-8 w-px bg-line"
              />
            ) : null}
            <span
              aria-hidden="true"
              className="num flex size-7 shrink-0 items-center justify-center rounded-full border border-accent-muted bg-accent-subtle text-sm font-semibold text-accent-fg"
            >
              {i + 1}
            </span>
            <div className="pt-0.5">
              <h3 className="text-base font-semibold text-ink">{step.title}</h3>
              <p className="mt-0.5 text-sm text-ink-muted">{step.text}</p>
            </div>
          </li>
        ))}
      </ol>
      <div className="mt-8 flex justify-center">
        {onCreate ? (
          <Button variant="primary" size="lg" leftIcon={<Plus />} onClick={onCreate}>
            New project
          </Button>
        ) : (
          <p className="max-w-sm text-center text-sm text-ink-muted">
            Your account is view-only. Projects appear here once an estimator or an admin creates
            them.
          </p>
        )}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ table

function ProjectsTable({
  projects,
  onEdit,
  onDelete,
}: {
  /** Undefined while loading: the table keeps its shape with skeleton rows. */
  projects: ProjectOut[] | undefined;
  /** Left out for view-only accounts (no edit or delete). */
  onEdit?: (project: ProjectOut) => void;
  onDelete?: (project: ProjectOut) => void;
}) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<ProjectFilter>('all');
  const [sort, setSort] = useState<ProjectSort>(DEFAULT_PROJECT_SORT);
  const all = useMemo(() => projects ?? [], [projects]);

  const counts = useMemo(
    () => ({
      all: all.length,
      active: all.filter((p) => matchesProjectFilter(p, 'active')).length,
      approved: all.filter((p) => matchesProjectFilter(p, 'approved')).length,
    }),
    [all],
  );
  const rows = useMemo(
    () =>
      sortProjects(
        filterProjects(all, query).filter((p) => matchesProjectFilter(p, filter)),
        sort,
      ),
    [all, query, filter, sort],
  );

  const sortProps = (key: ProjectSortKey) => ({
    sort: sort.key === key ? sort.dir : (false as const),
    onSort: () => setSort((s) => nextSort(s, key)),
  });

  const open = (project: ProjectOut) => navigate(`/projects/${project.id}`);
  const onRowClick = (event: MouseEvent<HTMLTableRowElement>, project: ProjectOut) => {
    // Links, buttons and menus inside the row handle their own clicks.
    if ((event.target as HTMLElement).closest('a,button,[role="menuitem"]')) return;
    if (event.metaKey || event.ctrlKey) {
      window.open(`/projects/${project.id}`, '_blank', 'noopener');
      return;
    }
    open(project);
  };

  const filtered = query.trim() !== '' || filter !== 'all';

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Input
          type="search"
          aria-label="Search projects"
          placeholder="Search by project or client"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape' && query) {
              e.stopPropagation();
              setQuery('');
            }
          }}
          leftIcon={<Search />}
          rightSlot={query ? undefined : <Kbd className="mr-1">/</Kbd>}
          wrapperClassName="w-full max-w-xs"
          disabled={!projects}
          data-page-search
        />
        <SegmentedControl<ProjectFilter>
          aria-label="Show"
          value={filter}
          onValueChange={setFilter}
          options={[
            {
              value: 'all',
              label: <FilterLabel label="All" count={counts.all} loaded={!!projects} />,
            },
            {
              value: 'active',
              label: <FilterLabel label="In progress" count={counts.active} loaded={!!projects} />,
            },
            {
              value: 'approved',
              label: <FilterLabel label="Approved" count={counts.approved} loaded={!!projects} />,
            },
          ]}
        />
        <p className="num ml-auto text-sm text-ink-subtle" aria-live="polite">
          {projects
            ? `${filtered ? `${rows.length} of ${all.length}` : all.length} ${
                all.length === 1 ? 'project' : 'projects'
              }`
            : null}
        </p>
      </div>

      <TableContainer className="overflow-visible">
        <Table aria-label="Projects" aria-busy={!projects || undefined}>
          <THead className="top-topbar">
            <TR>
              <TH {...sortProps('name')}>Project</TH>
              <TH width={196}>Status</TH>
              <TH width={200}>Review</TH>
              <TH numeric width={104} {...sortProps('sheets')}>
                Sheets
              </TH>
              <TH numeric width={128} {...sortProps('pipe')}>
                <span className="inline-flex items-center gap-1">
                  Pipe (LF)
                  <Tooltip content={LIST_PIPE_INFO}>
                    <span
                      tabIndex={0}
                      aria-label="How pipe is counted"
                      className="focus-ring inline-flex rounded-sm text-ink-subtle hover:text-ink"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Info className="size-3.5" aria-hidden="true" />
                    </span>
                  </Tooltip>
                </span>
              </TH>
              <TH width={128} {...sortProps('updated')}>
                Updated
              </TH>
              <TH width={52}>
                <span className="sr-only">Actions</span>
              </TH>
            </TR>
          </THead>
          <TBody>
            {!projects ? (
              <TableSkeletonRows rows={4} columns={COLUMNS} numericColumns={[3, 4]} />
            ) : (
              rows.map((project) => (
                <ProjectRow
                  key={project.id}
                  project={project}
                  onClick={(e) => onRowClick(e, project)}
                  onEdit={onEdit ? () => onEdit(project) : undefined}
                  onDelete={onDelete ? () => onDelete(project) : undefined}
                />
              ))
            )}
          </TBody>
        </Table>
        {projects && rows.length === 0 ? (
          query.trim() ? (
            <EmptyState
              variant="inline"
              icon={<Search />}
              title={`No projects match “${query.trim()}”`}
              description="Search looks at project names and clients."
              action={
                <Button leftIcon={<X />} onClick={() => setQuery('')}>
                  Clear search
                </Button>
              }
            />
          ) : (
            <EmptyState
              variant="inline"
              icon={<FolderOpen />}
              title={filter === 'approved' ? 'No approved projects yet' : 'No projects in progress'}
              description={
                filter === 'approved'
                  ? 'A project shows here once its takeoff is approved.'
                  : 'Every project’s takeoff is approved.'
              }
              action={<Button onClick={() => setFilter('all')}>Show all projects</Button>}
            />
          )
        ) : null}
      </TableContainer>
    </div>
  );
}

function FilterLabel({ label, count, loaded }: { label: string; count: number; loaded: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      {label}
      {loaded ? <span className="num text-ink-subtle">{count}</span> : null}
    </span>
  );
}

function ProjectRow({
  project,
  onClick,
  onEdit,
  onDelete,
}: {
  project: ProjectOut;
  onClick: (event: MouseEvent<HTMLTableRowElement>) => void;
  onEdit?: () => void;
  onDelete?: () => void;
}) {
  const navigate = useNavigate();
  const { stats } = project;
  const progress = reviewProgress(stats);
  const status = listStatus(project);
  const breakdown = pipeBreakdown(stats);
  const href = `/projects/${project.id}`;

  return (
    <TR interactive onClick={onClick}>
      {/* max-w-0: the name column takes only the space the fixed-width columns leave, so long
          names and clients truncate to one line each (full text in the title) and every row is
          the same height (DESIGN_SYSTEM.md §4.3). */}
      <TD className="max-w-0 py-2.5">
        {/* The link is its own truncating box, so its focus ring wraps what's visible. */}
        <Link
          to={href}
          title={project.name}
          className="focus-ring inline-block max-w-full truncate rounded-sm align-top font-medium text-ink hover:text-accent"
        >
          {project.name}
        </Link>
        <p
          title={project.client || undefined}
          className={cn('truncate text-xs', project.client ? 'text-ink-muted' : 'text-ink-subtle')}
        >
          {project.client || 'No client'}
        </p>
      </TD>
      <TD>
        <StatusBadge status={status.status}>{status.label}</StatusBadge>
      </TD>
      <TD>
        {progress.total === 0 ? (
          <span className="text-ink-subtle">{EMPTY}</span>
        ) : progress.base === 0 ? (
          <span className="text-sm text-ink-subtle">No sheets in the takeoff</span>
        ) : (
          <div className="flex items-center gap-3">
            <ProgressBar
              value={progress.fraction}
              label={`${project.name}: sheets reviewed`}
              tone={progress.complete ? 'success' : 'accent'}
              className="w-20 shrink-0"
            />
            <span className="num whitespace-nowrap text-xs text-ink-muted">
              {progress.reviewed} of {progress.base} reviewed
            </span>
          </div>
        )}
      </TD>
      <TD numeric muted={stats.sheets === 0}>
        {stats.sheets > 0 ? formatInteger(stats.sheets) : EMPTY}
      </TD>
      <TD numeric muted={stats.total_pipe_ft <= 0}>
        {stats.total_pipe_ft > 0 ? (
          breakdown ? (
            <Tooltip content={breakdown}>
              <span
                tabIndex={0}
                className="focus-ring cursor-help rounded-sm underline decoration-ink-faint/60 decoration-dotted underline-offset-4"
              >
                {formatInteger(stats.total_pipe_ft)}
                <span className="sr-only"> LF, {breakdown}</span>
              </span>
            </Tooltip>
          ) : (
            <>
              {formatInteger(stats.total_pipe_ft)}
              <span className="sr-only"> LF</span>
            </>
          )
        ) : (
          EMPTY
        )}
      </TD>
      <TD muted>
        <time
          dateTime={project.updated_at}
          title={formatDateTime(project.updated_at)}
          className="whitespace-nowrap"
        >
          {formatRelativeDate(project.updated_at)}
        </time>
      </TD>
      <TD align="right" className="px-2">
        {onEdit || onDelete ? (
          <RowActions>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  label={`Actions for ${project.name}`}
                  tooltip={false}
                  icon={<MoreHorizontal />}
                  size="sm"
                  variant="ghost"
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuItem icon={<FolderOpen />} onSelect={() => navigate(href)}>
                  Open project
                </DropdownMenuItem>
                {onEdit ? (
                  <DropdownMenuItem icon={<Pencil />} onSelect={onEdit}>
                    Edit details…
                  </DropdownMenuItem>
                ) : null}
                {onDelete ? (
                  <>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem icon={<Trash2 />} danger onSelect={onDelete}>
                      Delete project…
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          </RowActions>
        ) : (
          <ChevronRight
            className="ml-auto size-4 text-ink-faint opacity-0 transition-opacity duration-fast group-hover/row:opacity-100"
            aria-hidden="true"
          />
        )}
      </TD>
    </TR>
  );
}
