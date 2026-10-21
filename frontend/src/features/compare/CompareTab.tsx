/**
 * Route `/projects/:projectId/compare`: validate the automatic takeoff against an
 * estimator-completed manual takeoff (scope section 4, Phase 1).
 *
 * Upload the estimator's spreadsheet (.xlsx / .csv) → check how its columns were read →
 * see ours vs manual by system and size, fittings, valves and fixtures, with colored
 * statuses, filters and traceability → export the comparison workbook or the feasibility
 * report. The comparison is recomputed from the current takeoff, so corrections made on the
 * drawings show up here at once.
 */
import {
  Columns3,
  Download,
  FileSpreadsheet,
  FileText,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import { useMemo, useRef, useState, type ChangeEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import { ErrorPanel } from '@/components/layout';
import { useCanEdit } from '@/features/auth';
import {
  Badge,
  Button,
  buttonClasses,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  FileDropzone,
  IconButton,
  Input,
  SegmentedControl,
  Select,
  Skeleton,
  Spinner,
  toast,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatDateTime, formatInteger, formatRelativeDate } from '@/lib/format';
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
import { ComparisonTable, StatusBadge } from './ComparisonTable';
import {
  CATEGORY_LABELS,
  filterRows,
  formatAmount,
  formatPct,
  groupRows,
  reasonsSummary,
  STATUS_FILTERS,
  statusCount,
  toleranceSummary,
  type CategoryFilter,
  type StatusFilter,
} from './compareModel';
import { AcceptancePanel, CorrectionPanel, NotComparedPanel } from './DetailsPanels';
import { MappingDialog } from './MappingDialog';
import { ReportDialog } from './ReportDialog';
import { ThresholdsDialog } from './ThresholdsDialog';
import { TolerancesPopover } from './TolerancesPopover';
import type { BenchmarkDetail, Comparison, ComparisonTotal } from './types';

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
      toast.success(
        'Manual takeoff read',
        `${formatInteger(compared)} lines compared${not_compared ? `, ${formatInteger(not_compared)} not compared` : ''}.`,
      );
    } catch {
      /* reported by the mutation's error toast */
    }
  };

  return (
    <section aria-labelledby="compare-title" className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <h2 id="compare-title" className="text-2xl font-semibold text-ink">
            Compare with a manual takeoff
          </h2>
          <p className="mt-0.5 text-sm text-ink-muted">
            Check the automatic takeoff against an estimator’s spreadsheet: pipe length by system
            and size, fittings, valves and fixtures.
          </p>
        </div>
        {benchmarks.length > 0 ? (
          <div className="flex flex-wrap items-center gap-2">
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
          </div>
        ) : null}
      </div>

      {list.isPending ? (
        <Skeleton className="h-48 w-full" />
      ) : list.error && !list.data ? (
        <ErrorPanel
          title="Couldn’t load the manual takeoffs"
          error={list.error}
          onRetry={() => void list.refetch()}
          showHomeLink={false}
        />
      ) : benchmarks.length === 0 ? (
        canEdit ? (
          <UploadFirst onFile={(f) => void onFile(f)} busy={upload.isPending} />
        ) : (
          <EmptyState
            icon={<FileSpreadsheet />}
            title="No manual takeoff yet"
            description="An estimator uploads a manual takeoff here to compare it with the automatic takeoff."
            className="rounded-md border border-dashed border-line-strong bg-surface"
          />
        )
      ) : selectedId ? (
        <BenchmarkView key={selectedId} projectId={projectId} benchmarkId={selectedId} />
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------ upload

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
        Upload another
      </Button>
    </>
  );
}

function UploadFirst({ onFile, busy }: { onFile: (file: File) => void; busy: boolean }) {
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="flex flex-col gap-3">
        <FileDropzone
          accept={ACCEPT}
          maxSizeBytes={MAX_MANUAL_TAKEOFF_BYTES}
          disabled={busy}
          onFiles={(files) => files[0] && onFile(files[0])}
          onReject={(rejections) =>
            toast.error(
              'Couldn’t use that file',
              rejections[0]?.reason ?? 'Choose an .xlsx or .csv file.',
            )
          }
          title={
            busy
              ? 'Reading the spreadsheet…'
              : 'Drop the estimator’s takeoff here or click to choose it'
          }
          hint="Excel (.xlsx) or CSV, up to 20 MB"
          className="min-h-56"
        />
        {busy ? (
          <p className="inline-flex items-center gap-2 text-sm text-ink-muted">
            <Spinner size="xs" /> Finding the header row and the columns…
          </p>
        ) : null}
      </div>
      <div className="rounded-md border border-line bg-surface px-5 py-4 text-sm text-ink-muted">
        <h3 className="text-sm font-semibold text-ink">What gets compared</h3>
        <ul className="mt-2 flex list-disc flex-col gap-1.5 pl-5">
          <li>Pipe length by system and size, in linear feet.</li>
          <li>Fittings by type and size (elbows, tees, wyes, reducers …), valves by size.</li>
          <li>Fixtures and equipment by type (water closets, floor drains, water heaters …).</li>
        </ul>
        <p className="mt-3">
          Any layout works: the header row and the columns (description, size, system, quantity,
          unit …) are found automatically and you can correct them. Subtotals, pricing, insulation,
          hangers and labor are recognized and left out, with the reason.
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
  if (!detail.data) return <Skeleton className="h-48 w-full" />;
  return (
    <div className="flex flex-col gap-6">
      <BenchmarkBar benchmark={detail.data} projectId={projectId} />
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
        <div className="flex flex-col gap-4" aria-busy="true" aria-label="Comparing">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-24" />
            ))}
          </div>
          <Skeleton className="h-96 w-full" />
        </div>
      )}
    </div>
  );
}

function BenchmarkBar({ benchmark, projectId }: { benchmark: BenchmarkDetail; projectId: string }) {
  const [mappingOpen, setMappingOpen] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const remove = useDeleteBenchmark(projectId);
  const download = useCompareDownload(benchmark.id);
  const canEdit = useCanEdit();
  const { stats } = benchmark;
  const needsMapping =
    benchmark.warnings.length > 0 || benchmark.mapping.some((m) => m.note && m.included);

  return (
    <div className="flex flex-col gap-3 rounded-md border border-line bg-surface px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <FileSpreadsheet className="size-5 shrink-0 text-ink-subtle" aria-hidden="true" />
          <div className="min-w-0">
            <p className="truncate font-medium text-ink" title={benchmark.filename}>
              {benchmark.name}
              {benchmark.name !== benchmark.filename.replace(/\.[^.]+$/, '') ? (
                <span className="ml-2 text-sm font-normal text-ink-subtle">
                  {benchmark.filename}
                </span>
              ) : null}
            </p>
            <p className="num text-xs text-ink-subtle">
              {formatInteger(stats.compared)} lines compared
              {stats.not_compared > 0
                ? ` · ${formatInteger(stats.not_compared)} not compared (${reasonsSummary(stats.not_compared_by_reason)})`
                : ''}
              {' · uploaded '}
              <time dateTime={benchmark.created_at} title={formatDateTime(benchmark.created_at)}>
                {formatRelativeDate(benchmark.created_at)}
              </time>
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canEdit ? (
            <>
              <Button
                leftIcon={<Columns3 />}
                onClick={() => setMappingOpen(true)}
                variant={needsMapping ? 'primary' : 'secondary'}
              >
                Check columns
              </Button>
              <TolerancesPopover
                projectId={projectId}
                benchmarkId={benchmark.id}
                settings={benchmark.settings}
              />
            </>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button leftIcon={<Download />} loading={download.pending !== null}>
                Export
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => void download.run('xlsx')}>
                Comparison (Excel)
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void download.run('html')}>
                Feasibility report (HTML)
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void download.run('md')}>
                Feasibility report (Markdown)
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void download.run('source')}>
                Uploaded spreadsheet
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Button
            variant={needsMapping && canEdit ? 'secondary' : 'primary'}
            leftIcon={<FileText />}
            onClick={() => setReportOpen(true)}
          >
            Feasibility report
          </Button>
          {canEdit ? (
            <IconButton
              label="Delete this manual takeoff"
              icon={<Trash2 />}
              variant="ghost"
              onClick={() => setConfirmDelete(true)}
            />
          ) : null}
        </div>
      </div>
      {benchmark.warnings.length > 0 ? (
        <ul role="alert" className="flex flex-col gap-1 text-sm text-warning-fg">
          {benchmark.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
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
        description={`“${benchmark.name}” and its comparison are removed. The project’s own takeoff is not changed.`}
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
  const rows = comparison.rows;

  const sections = useMemo(
    () => groupRows(filterRows(rows, { status, category, query }), (c) => vocab.systemName(c)),
    [rows, status, category, query, vocab],
  );
  const categories = useMemo(() => [...new Set(rows.map((r) => r.category))], [rows]);
  const matched = comparison.status_counts.match ?? 0;

  if (rows.length === 0) {
    return (
      <EmptyState
        icon={<FileSpreadsheet />}
        title="Nothing to compare yet"
        description="Neither takeoff has quantities to compare. Check the columns of the manual takeoff, or analyze the drawings first."
        action={
          <Link
            to={`/projects/${projectId}/sheets`}
            className={buttonClasses({ variant: 'secondary' })}
          >
            Go to sheets
          </Link>
        }
        className="rounded-md border border-dashed border-line-strong bg-surface"
      />
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {comparison.categories.map((t) => (
          <TotalCard key={t.key} total={t} />
        ))}
        <div className="flex flex-col gap-1 rounded-md border border-line bg-surface px-4 py-3">
          <p className="text-sm text-ink-muted">Rows within tolerance</p>
          <p className="num text-3xl font-semibold text-ink">
            {matched}
            <span className="text-lg font-normal text-ink-subtle"> of {rows.length}</span>
          </p>
          <p className="num text-xs text-ink-subtle">
            {comparison.pipe_agreement_pct !== null
              ? `${formatAmount(comparison.pipe_agreement_pct, 'LF')}% of pipe length agrees`
              : toleranceSummary(comparison.settings)}
          </p>
        </div>
      </div>

      {comparison.systems.length > 0 ? <SystemStrip totals={comparison.systems} /> : null}

      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="max-w-full overflow-x-auto">
            <SegmentedControl
              value={status}
              onValueChange={setStatus}
              aria-label="Show rows"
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
          <div className="relative w-64 max-w-full">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-ink-faint"
              aria-hidden="true"
            />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search items, sheets, rows"
              aria-label="Search the comparison"
              className="pl-8"
            />
          </div>
          <span className="text-xs text-ink-subtle">{toleranceSummary(comparison.settings)}</span>
          {updating ? (
            <span className="inline-flex items-center gap-2 text-sm text-ink-subtle">
              <Spinner size="xs" /> Updating
            </span>
          ) : null}
        </div>
        {comparison.notes.length > 0 ? (
          <ul className="flex flex-col gap-0.5 text-xs text-ink-subtle">
            {comparison.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        ) : null}
      </div>

      {sections.length > 0 ? (
        <ComparisonTable
          sections={sections}
          projectId={projectId}
          benchmarkId={comparison.benchmark_id}
        />
      ) : (
        <p className="rounded-md border border-dashed border-line-strong bg-surface px-4 py-8 text-center text-sm text-ink-muted">
          No row matches these filters.{' '}
          <button
            type="button"
            className="focus-ring rounded font-medium text-accent hover:underline"
            onClick={() => {
              setStatus('all');
              setCategory('all');
              setQuery('');
            }}
          >
            Show all rows
          </button>
        </p>
      )}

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

function TotalCard({ total }: { total: ComparisonTotal }) {
  return (
    <div className="flex flex-col gap-1 rounded-md border border-line bg-surface px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm text-ink-muted">{total.label}</p>
        <StatusBadge status={total.status} />
      </div>
      <p className="num text-3xl font-semibold text-ink">
        {formatAmount(total.ours, 'EA')}
        <span className="ml-1 text-lg font-normal text-ink-subtle">{total.unit}</span>
      </p>
      <p className="num text-xs text-ink-subtle">
        Manual {formatAmount(total.theirs, 'EA')} {total.unit} ·{' '}
        <span className={cn(total.status !== 'match' && 'font-medium text-ink-muted')}>
          {formatPct(total.difference_pct)}
        </span>{' '}
        · {total.rows_matched} of {total.rows} rows match
      </p>
    </div>
  );
}

/** Pipe LF per system, ours vs manual, with the status. */
function SystemStrip({ totals }: { totals: ComparisonTotal[] }) {
  const vocab = useVocabulary();
  return (
    <section
      aria-labelledby="pipe-by-system"
      className="rounded-md border border-line bg-surface px-4 py-3"
    >
      <h3 id="pipe-by-system" className="text-sm font-medium text-ink">
        Pipe by system
      </h3>
      <ul className="mt-2 grid gap-x-6 gap-y-1.5 sm:grid-cols-2 xl:grid-cols-4">
        {totals.map((t) => (
          <li key={t.key} className="flex items-center justify-between gap-3 text-sm">
            <span className="inline-flex min-w-0 items-center gap-2">
              <span
                aria-hidden="true"
                className="size-2.5 shrink-0 rounded-full"
                style={{ backgroundColor: vocab.systemColor(t.key) }}
              />
              <span className="truncate">{t.label}</span>
            </span>
            <span className="num inline-flex shrink-0 items-center gap-2 text-xs text-ink-muted">
              {formatAmount(t.ours, 'EA')} / {formatAmount(t.theirs, 'EA')} LF
              <Badge
                tone={
                  t.status === 'match'
                    ? 'success'
                    : t.status === 'missing'
                      ? 'danger'
                      : t.status === 'extra'
                        ? 'accent'
                        : 'warning'
                }
              >
                {formatPct(t.difference_pct)}
              </Badge>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
