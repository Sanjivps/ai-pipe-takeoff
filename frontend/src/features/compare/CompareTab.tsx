/**
 * Route `/projects/:projectId/compare`: validate the automatic takeoff against an
 * estimator-completed manual takeoff (scope section 4, Phase 1).
 *
 * Add the estimator's spreadsheet (.xlsx / .csv / tab-delimited text) → check how its columns were read →
 * see the takeoff vs manual by system and size, fittings, valves and fixtures, with statuses,
 * filters and traceability → export the comparison workbook or the comparison report.
 * The comparison is recomputed from the current takeoff, so corrections made on the
 * drawings show up here at once.
 */
import {
  ChevronDown,
  Columns3,
  Download,
  FileSpreadsheet,
  FileText,
  Info,
  MoreHorizontal,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import { useMemo, useRef, useState, type ChangeEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import { ErrorPanel, MetaDot, SectionHeader } from '@/components/layout';
import { useCanEdit } from '@/features/auth';
import {
  Button,
  buttonClasses,
  Callout,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  FileDropzone,
  IconButton,
  Input,
  Popover,
  PopoverContent,
  PopoverTrigger,
  SegmentedControl,
  Select,
  Skeleton,
  Spinner,
  TableEmptyRow,
  toast,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatDateTime, formatInteger, formatRelativeDate } from '@/lib/format';
import { useDelayedFlag } from '@/lib/motion';
import {
  cancelFocusWhenReady,
  requestFocusWhenReady,
  useFocusWhenReady,
} from '@/lib/useFocusWhenReady';
import { useVocabulary } from '@/lib/systems';

import {
  ACCEPT,
  MAX_MANUAL_TAKEOFF_BYTES,
  useBenchmark,
  useBenchmarks,
  useCompareDownload,
  useComparison,
  useDeleteBenchmark,
  useUploadBenchmark,
} from './api';
import { ComparisonTable } from './ComparisonTable';
import {
  CATEGORY_LABELS,
  filterRows,
  groupRows,
  notComparedSummary,
  rowsCompared,
  STATUS_FILTERS,
  statusCount,
  type CategoryFilter,
  type StatusFilter,
} from './compareModel';
import { AcceptancePanel, CorrectionPanel, NotComparedPanel } from './DetailsPanels';
import { MappingDialog } from './MappingDialog';
import { ReportDialog } from './ReportDialog';
import { ComparisonSummary, SystemStrip } from './Summary';
import { ThresholdsDialog } from './ThresholdsDialog';
import { TolerancesPopover } from './TolerancesPopover';
import type { BenchmarkDetail, Comparison } from './types';

export function CompareTab() {
  const { projectId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const list = useBenchmarks(projectId);
  const upload = useUploadBenchmark(projectId);
  const canEdit = useCanEdit();

  const benchmarks = list.data ?? [];
  const requested = params.get('takeoff');
  const selectedId =
    benchmarks.find((b) => b.id === requested)?.id ?? benchmarks[0]?.id ?? undefined;

  const select = (id: string) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('takeoff', id);
        return next;
      },
      { replace: true },
    );

  const onFile = async (file: File) => {
    try {
      const detail = await upload.mutateAsync(file);
      select(detail.id);
      const { compared, not_compared } = detail.stats;
      if (compared === 0) {
        // Nothing read yet (no quantity column found): the warning on the card says why.
        toast.warning(
          'Manual takeoff added',
          'Nothing compared yet. Choose the quantity column in Check columns.',
        );
      } else {
        toast.success(
          'Manual takeoff added',
          `${rowsCompared(compared)}${not_compared ? `, ${formatInteger(not_compared)} left out` : ''}.`,
        );
      }
    } catch {
      /* reported by the mutation's error toast */
      cancelFocusWhenReady(TAKEOFF_NAME_FOCUS);
    }
  };

  return (
    <section aria-labelledby="compare-title" className="flex flex-col gap-6">
      <SectionHeader
        title={<span id="compare-title">Compare with a manual takeoff</span>}
        description="Check the automatic takeoff against an estimator’s own count: pipe by system and size, fittings, valves and fixtures."
        actions={
          benchmarks.length > 0 ? (
            <>
              {benchmarks.length > 1 ? (
                <Select
                  value={selectedId}
                  onValueChange={select}
                  options={benchmarks.map((b) => ({
                    value: b.id,
                    label: b.name,
                    description: `${b.filename} · ${formatRelativeDate(b.created_at)}`,
                  }))}
                  aria-label="Manual takeoff"
                  className="w-64"
                />
              ) : null}
              {canEdit ? (
                <UploadButton onFile={(f) => void onFile(f)} busy={upload.isPending} />
              ) : null}
            </>
          ) : undefined
        }
      />

      {list.isPending ? (
        <CompareSkeleton />
      ) : list.error && !list.data ? (
        <ErrorPanel
          title="Couldn’t load the manual takeoffs"
          error={list.error}
          onRetry={() => void list.refetch()}
          showHomeLink={false}
        />
      ) : benchmarks.length === 0 ? (
        canEdit ? (
          <UploadFirst
            onFile={(f) => {
              // The dropzone gives way to the takeoff's card: focus its name, not <body>.
              requestFocusWhenReady(TAKEOFF_NAME_FOCUS);
              void onFile(f);
            }}
            busy={upload.isPending}
          />
        ) : (
          <EmptyState
            variant="section"
            icon={<FileSpreadsheet />}
            title="No manual takeoff yet"
            description="An estimator adds one here to compare it with the automatic takeoff."
          />
        )
      ) : selectedId ? (
        <BenchmarkView key={selectedId} projectId={projectId} benchmarkId={selectedId} />
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------ upload

/** `useFocusWhenReady` key: the manual takeoff's name after the first upload. */
const TAKEOFF_NAME_FOCUS = 'compare-takeoff-name';

function UploadButton({ onFile, busy }: { onFile: (file: File) => void; busy: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const onChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) onFile(file);
  };
  return (
    <>
      <input
        ref={input}
        type="file"
        accept={ACCEPT}
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        onChange={onChange}
      />
      <Button leftIcon={<Upload />} loading={busy} onClick={() => input.current?.click()}>
        Add manual takeoff
      </Button>
    </>
  );
}

function UploadFirst({ onFile, busy }: { onFile: (file: File) => void; busy: boolean }) {
  return (
    <div className="grid items-stretch gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <FileDropzone
        accept={ACCEPT}
        maxSizeBytes={MAX_MANUAL_TAKEOFF_BYTES}
        disabled={busy}
        onFiles={(files) => files[0] && onFile(files[0])}
        onReject={(rejections) =>
          toast.error(
            'Couldn’t use that file',
            rejections[0]?.reason ?? 'Choose an Excel (.xlsx) or CSV file.',
          )
        }
        title={
          busy ? (
            <span className="inline-flex items-center gap-2">
              <Spinner size="xs" /> Reading the spreadsheet…
            </span>
          ) : (
            'Drop the manual takeoff here, or choose a file'
          )
        }
        hint={
          busy
            ? 'Finding the header row and the columns'
            : 'Excel (.xlsx), CSV or tab-delimited text, up to 20 MB. Any layout works.'
        }
        className="h-full min-h-60 justify-center"
      />
      <div className="flex h-full flex-col gap-3 rounded-md border border-line bg-surface p-5 text-sm text-ink-muted">
        <h3 className="text-base font-semibold text-ink">What gets compared</h3>
        <ul className="flex flex-col gap-2">
          {[
            ['Pipe', 'Length by system and size, in linear feet'],
            ['Fittings', 'By type and size: elbows, tees, wyes, reducers …'],
            ['Valves', 'By size'],
            ['Fixtures', 'By type: water closets, floor drains, water heaters …'],
          ].map(([what, how]) => (
            <li key={what} className="flex gap-3">
              <span className="w-16 shrink-0 font-medium text-ink">{what}</span>
              <span>{how}</span>
            </li>
          ))}
        </ul>
        <p className="mt-auto border-t border-line pt-3 text-xs text-ink-subtle">
          The header row and the columns are found automatically, and you can correct them.
          Subtotals, pricing, insulation, hangers and labor are left out, with the reason.
        </p>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ a benchmark

function BenchmarkView({ projectId, benchmarkId }: { projectId: string; benchmarkId: string }) {
  const detail = useBenchmark(projectId, benchmarkId);
  const comparison = useComparison(projectId, benchmarkId);

  if (detail.error && !detail.data) {
    return (
      <ErrorPanel
        title="Couldn’t load the manual takeoff"
        error={detail.error}
        onRetry={() => void detail.refetch()}
        showHomeLink={false}
      />
    );
  }
  if (!detail.data) return <CompareSkeleton />;
  return (
    <div className="flex flex-col gap-6">
      <BenchmarkCard benchmark={detail.data} projectId={projectId} />
      {comparison.data ? (
        <ComparisonView
          comparison={comparison.data}
          projectId={projectId}
          updating={comparison.isFetching && comparison.isPlaceholderData}
        />
      ) : comparison.error ? (
        <ErrorPanel
          title="Couldn’t compare the takeoffs"
          error={comparison.error}
          onRetry={() => void comparison.refetch()}
          showHomeLink={false}
        />
      ) : (
        <ComparisonSkeleton />
      )}
    </div>
  );
}

function BenchmarkCard({
  benchmark,
  projectId,
}: {
  benchmark: BenchmarkDetail;
  projectId: string;
}) {
  const [mappingOpen, setMappingOpen] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const remove = useDeleteBenchmark(projectId);
  const download = useCompareDownload(benchmark.id);
  const canEdit = useCanEdit();
  const { stats } = benchmark;
  const needsMapping =
    benchmark.warnings.length > 0 || benchmark.mapping.some((m) => m.note && m.included);
  const showFilename = benchmark.name !== benchmark.filename.replace(/\.[^.]+$/, '');
  const nameRef = useRef<HTMLHeadingElement>(null);
  useFocusWhenReady(TAKEOFF_NAME_FOCUS, nameRef);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-md border border-line bg-surface px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <span
            aria-hidden="true"
            className="flex size-9 shrink-0 items-center justify-center rounded-md border border-line bg-subtle text-ink-subtle [&_svg]:size-[18px]"
          >
            <FileSpreadsheet />
          </span>
          <div className="min-w-0">
            <h3
              ref={nameRef}
              tabIndex={-1}
              className="focus-ring -mx-1 truncate rounded-sm px-1 font-semibold text-ink"
              title={benchmark.filename}
            >
              {benchmark.name}
              {showFilename ? (
                <span className="ml-2 text-sm font-normal text-ink-subtle">
                  {benchmark.filename}
                </span>
              ) : null}
            </h3>
            <p className="num flex flex-wrap items-center gap-x-2 text-xs text-ink-muted">
              <span>
                {rowsCompared(stats.compared)}
                {stats.not_compared > 0
                  ? ` · ${notComparedSummary(stats.not_compared, stats.not_compared_by_reason)}`
                  : ''}
              </span>
              <MetaDot />
              <span>
                Uploaded{' '}
                <time dateTime={benchmark.created_at} title={formatDateTime(benchmark.created_at)}>
                  {formatRelativeDate(benchmark.created_at)}
                </time>
              </span>
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canEdit && needsMapping ? (
            <Button leftIcon={<Columns3 />} onClick={() => setMappingOpen(true)}>
              Check columns
            </Button>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                leftIcon={<Download />}
                rightIcon={<ChevronDown className="text-ink-subtle" />}
                loading={download.pending !== null}
              >
                Export
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem
                icon={<FileSpreadsheet />}
                onSelect={() => void download.run('xlsx')}
              >
                Export comparison to Excel
              </DropdownMenuItem>
              <DropdownMenuItem icon={<FileText />} onSelect={() => void download.run('html')}>
                Export report as a web page
              </DropdownMenuItem>
              <DropdownMenuItem icon={<FileText />} onSelect={() => void download.run('md')}>
                Export report as text
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<Download />} onSelect={() => void download.run('source')}>
                Download original spreadsheet
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Button leftIcon={<FileText />} onClick={() => setReportOpen(true)}>
            Open comparison report
          </Button>
          {canEdit ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  label="More actions for this manual takeoff"
                  icon={<MoreHorizontal />}
                  variant="ghost"
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem icon={<Columns3 />} onSelect={() => setMappingOpen(true)}>
                  Check columns…
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem icon={<Trash2 />} danger onSelect={() => setConfirmDelete(true)}>
                  Delete manual takeoff…
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
      </div>

      {benchmark.warnings.length > 0 ? (
        <div role="alert">
          <Callout
            tone="warning"
            title="Check how the spreadsheet was read"
            actions={
              canEdit ? (
                <Button size="sm" onClick={() => setMappingOpen(true)}>
                  Check columns
                </Button>
              ) : undefined
            }
          >
            <ul className="flex flex-col gap-0.5">
              {benchmark.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Callout>
        </div>
      ) : null}

      <MappingDialog open={mappingOpen} onOpenChange={setMappingOpen} benchmark={benchmark} />
      <ReportDialog
        open={reportOpen}
        onOpenChange={setReportOpen}
        projectId={projectId}
        benchmarkId={benchmark.id}
      />
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this manual takeoff?"
        description={`“${benchmark.name}” and its comparison are removed. The project’s own takeoff doesn’t change.`}
        confirmLabel="Delete manual takeoff"
        tone="danger"
        onConfirm={async () => {
          await remove.mutateAsync(benchmark.id);
          toast.success('Manual takeoff deleted');
        }}
      />
    </div>
  );
}

// ------------------------------------------------------------------ comparison

function ComparisonView({
  comparison,
  projectId,
  updating,
}: {
  comparison: Comparison;
  projectId: string;
  updating: boolean;
}) {
  const vocab = useVocabulary();
  const canEdit = useCanEdit();
  const [thresholdsOpen, setThresholdsOpen] = useState(false);
  const [status, setStatus] = useState<StatusFilter>('all');
  const [category, setCategory] = useState<CategoryFilter>('all');
  const [query, setQuery] = useState('');
  const showUpdating = useDelayedFlag(updating, 150);
  const rows = comparison.rows;

  const shown = useMemo(
    () => filterRows(rows, { status, category, query }),
    [rows, status, category, query],
  );
  const sections = useMemo(() => groupRows(shown, (c) => vocab.systemName(c)), [shown, vocab]);
  const categories = useMemo(() => [...new Set(rows.map((r) => r.category))], [rows]);
  const filtered = status !== 'all' || category !== 'all' || query.trim() !== '';
  const clear = () => {
    setStatus('all');
    setCategory('all');
    setQuery('');
  };

  if (rows.length === 0) {
    return (
      <EmptyState
        variant="section"
        icon={<FileSpreadsheet />}
        title="Nothing to compare yet"
        description="Neither takeoff has quantities. Check the columns, or analyze the drawings first."
        action={
          <Link
            to={`/projects/${projectId}/sheets`}
            className={buttonClasses({ variant: 'secondary' })}
          >
            Go to sheets
          </Link>
        }
      />
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <ComparisonSummary comparison={comparison} />
      {comparison.systems.length > 0 ? <SystemStrip totals={comparison.systems} /> : null}

      <section
        aria-labelledby="compare-rows"
        className="overflow-clip rounded-md border border-line bg-surface"
      >
        <div className="flex flex-col gap-3 px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 id="compare-rows" className="text-base font-semibold text-ink">
              Lines{' '}
              <span className="num ml-1 text-sm font-normal text-ink-subtle">
                {filtered ? `${formatInteger(shown.length)} of ` : ''}
                {formatInteger(rows.length)}
              </span>
            </h3>
            <div className="flex flex-wrap items-center gap-2">
              <span
                aria-live="polite"
                className={cn(
                  'inline-flex items-center gap-2 text-xs text-ink-subtle transition-opacity duration-fast',
                  showUpdating ? 'opacity-100' : 'opacity-0',
                )}
              >
                {showUpdating ? (
                  <>
                    <Spinner size="xs" /> Updating
                  </>
                ) : null}
              </span>
              <HowCompared notes={comparison.notes} />
              <TolerancesPopover
                projectId={projectId}
                benchmarkId={comparison.benchmark_id}
                settings={comparison.settings}
                readOnly={!canEdit}
              />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="max-w-full overflow-x-auto">
              <SegmentedControl
                value={status}
                onValueChange={setStatus}
                aria-label="Show lines"
                options={STATUS_FILTERS.map((f) => ({
                  value: f.value,
                  label: (
                    <span className="num">
                      {f.label}
                      <span className="ml-1.5 text-ink-subtle">{statusCount(rows, f.value)}</span>
                    </span>
                  ),
                  ariaLabel: `${f.label} (${statusCount(rows, f.value)})`,
                }))}
              />
            </div>
            <Select<CategoryFilter>
              value={category}
              onValueChange={setCategory}
              aria-label="Category"
              className="w-40"
              options={[
                { value: 'all', label: 'All items' },
                ...categories.map((c) => ({ value: c, label: CATEGORY_LABELS[c] })),
              ]}
            />
            <div className="w-64 max-w-full">
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search items, sheets, spreadsheet rows"
                aria-label="Search the comparison"
                leftIcon={<Search />}
                data-page-search
              />
            </div>
          </div>
        </div>
        {sections.length > 0 ? (
          <ComparisonTable
            sections={sections}
            projectId={projectId}
            benchmarkId={comparison.benchmark_id}
          />
        ) : (
          <table className="w-full border-t border-line">
            <tbody>
              <TableEmptyRow colSpan={1}>
                <span className="flex flex-col items-center gap-2">
                  No lines match these filters.
                  <Button size="sm" onClick={clear}>
                    Clear filters
                  </Button>
                </span>
              </TableEmptyRow>
            </tbody>
          </table>
        )}
      </section>

      <div className="flex flex-col gap-3">
        <NotComparedPanel lines={comparison.not_compared} />
        <AcceptancePanel
          checks={comparison.acceptance}
          onEditThresholds={canEdit ? () => setThresholdsOpen(true) : undefined}
        />
        <CorrectionPanel effort={comparison.correction} />
        {canEdit ? (
          <ThresholdsDialog
            open={thresholdsOpen}
            onOpenChange={setThresholdsOpen}
            projectId={projectId}
            benchmarkId={comparison.benchmark_id}
            settings={comparison.settings}
          />
        ) : null}
      </div>
    </div>
  );
}

/** The server's notes on how lines are matched, behind one info button. */
function HowCompared({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" leftIcon={<Info />}>
          How lines are matched
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96" aria-label="How lines are matched">
        <div className="flex flex-col gap-2 text-sm">
          <p className="font-medium text-ink">How lines are matched</p>
          <ul className="flex list-disc flex-col gap-1.5 pl-4 text-ink-muted">
            {notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      </PopoverContent>
    </Popover>
  );
}

// ------------------------------------------------------------------ loading

function ComparisonSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Comparing">
      <div className="grid grid-cols-[260px_1fr] overflow-hidden rounded-md border border-line bg-surface">
        <div className="flex flex-col gap-3 border-r border-line p-4">
          <Skeleton className="h-3 w-32" />
          <Skeleton className="h-7 w-24" />
          <Skeleton className="h-1.5 w-full" />
        </div>
        <div className="grid grid-cols-4 divide-x divide-line">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex flex-col gap-2 p-4">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-6 w-20" />
              <Skeleton className="h-1.5 w-full" />
              <Skeleton className="h-1.5 w-2/3" />
            </div>
          ))}
        </div>
      </div>
      <Skeleton className="h-28 w-full rounded-md" />
      <Skeleton className="h-96 w-full rounded-md" />
    </div>
  );
}

function CompareSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading the comparison">
      <div className="flex items-center gap-3 rounded-md border border-line bg-surface px-4 py-3">
        <Skeleton className="size-9 rounded-md" />
        <div className="flex flex-col gap-1.5">
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-3 w-72" />
        </div>
      </div>
      <ComparisonSkeleton />
    </div>
  );
}
