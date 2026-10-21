/**
 * Route `/projects/:projectId/takeoff`: the material takeoff.
 *
 * Summary figures, LF by system, warnings to resolve before export, filters (existing pipe,
 * sheets) and the grouped table. Exports (Excel, CSV, marked-up PDF) use the same filters.
 * The page prints cleanly (landscape, chrome hidden).
 */
import './takeoff-print.css';

import { AlertTriangle, FileSpreadsheet, FileText, Printer, Upload } from 'lucide-react';
import { Fragment, useMemo, useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';

import { isSheetBusy, useDocuments, useProjectSettings, useSheets, useTakeoff } from '@/api/hooks';
import type { SheetOut, Takeoff } from '@/api/types';
import { ErrorPanel } from '@/components/layout';
import {
  Button,
  buttonClasses,
  ColorDot,
  EmptyState,
  IconButton,
  Skeleton,
  Spinner,
  Switch,
  Tooltip,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import {
  formatCurrency,
  formatDateTime,
  formatInteger,
  formatNumber,
  formatRelativeDate,
} from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { CsvExportMenu, TemplateExportButton } from '@/features/exports/TakeoffExports';
import { fileNamesOf, sharedSheetNumbers } from '@/features/projects/sheetModel';

import { useExport } from './api';
import { ApprovalPanel } from './ApprovalPanel';
import { SheetFilter } from './SheetFilter';
import { TakeoffTable } from './TakeoffTable';
import {
  formatLF,
  groupTakeoffLines,
  isFlaggedItemsWarning,
  isPriced,
  isUnreviewedSheetsWarning,
  mergeRepeatedSheetWarnings,
  splitWarning,
  systemBars,
  takeoffSheetIds,
} from './takeoffModel';

export function TakeoffTab() {
  const { projectId = '' } = useParams();
  const settings = useProjectSettings(projectId);
  const sheets = useSheets(projectId);
  const documents = useDocuments(projectId);
  const [includeExisting, setIncludeExisting] = useState<boolean | undefined>(undefined);
  const [sheetIds, setSheetIds] = useState<string[] | null>(null);

  const query = { includeExisting, sheetIds: sheetIds ?? undefined };
  const takeoff = useTakeoff(projectId, query);
  const exporter = useExport(projectId, query);

  const includedSheets = useMemo(
    () => (sheets.data ?? []).filter((s) => s.included),
    [sheets.data],
  );
  const countedSheets = useMemo(
    () => (sheetIds ? includedSheets.filter((s) => sheetIds.includes(s.id)) : includedSheets),
    [includedSheets, sheetIds],
  );
  const fileNames = useMemo(() => fileNamesOf(documents.data), [documents.data]);
  // Included sheets that share a number are told apart by their file, as the takeoff does.
  const sources = useMemo(
    () => sharedSheetNumbers(includedSheets, fileNames),
    [includedSheets, fileNames],
  );
  // The takeoff's sheet labels -> sheet ids, to link the sheets its warnings name.
  const sheetLinks = useMemo(
    () => takeoffSheetIds(countedSheets, fileNames),
    [countedSheets, fileNames],
  );
  // Sheet count from the sheet list (sheets_included holds sheet numbers, which can repeat).
  const sheetCount = sheets.data
    ? countedSheets.length
    : (takeoff.data?.sheets_included.length ?? 0);
  const existingOn = includeExisting ?? settings.data?.include_existing ?? false;
  const updating = takeoff.isFetching && takeoff.isPlaceholderData;

  return (
    <section aria-labelledby="takeoff-title" className="flex flex-col gap-6" data-takeoff-print>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="takeoff-title" className="text-2xl font-semibold text-ink">
            Takeoff
          </h2>
          {takeoff.data ? (
            <p className="mt-0.5 text-sm text-ink-muted">
              From {sheetCount} {sheetCount === 1 ? 'sheet' : 'sheets'}, calculated{' '}
              <time
                dateTime={takeoff.data.generated_at}
                title={formatDateTime(takeoff.data.generated_at)}
              >
                {formatRelativeDate(takeoff.data.generated_at)}
              </time>
              {existingOn ? ', existing work included' : ''}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <IconButton
            label="Print takeoff"
            icon={<Printer />}
            onClick={() => window.print()}
            disabled={!takeoff.data}
          />
          <Tooltip content="Every included sheet with the takeoff drawn on it, plus a summary page">
            <Button
              leftIcon={<FileText />}
              loading={exporter.pending === 'pdf'}
              disabled={exporter.pending !== null && exporter.pending !== 'pdf'}
              onClick={() => void exporter.run('pdf')}
            >
              Marked-up PDF
            </Button>
          </Tooltip>
          <CsvExportMenu
            projectId={projectId}
            query={query}
            linesPending={exporter.pending === 'csv'}
            disabled={exporter.pending !== null && exporter.pending !== 'csv'}
            onLines={() => void exporter.run('csv')}
          />
          <TemplateExportButton
            projectId={projectId}
            query={query}
            template={settings.data?.export_template}
            disabled={exporter.pending !== null}
          />
          <Button
            variant="primary"
            leftIcon={<FileSpreadsheet />}
            loading={exporter.pending === 'xlsx'}
            disabled={exporter.pending !== null && exporter.pending !== 'xlsx'}
            onClick={() => void exporter.run('xlsx')}
          >
            Export to Excel
          </Button>
        </div>
      </div>

      {takeoff.data && (takeoff.data.lines.length > 0 || takeoff.data.approval) ? (
        <ApprovalPanel
          projectId={projectId}
          approval={takeoff.data.approval}
          warnings={takeoff.data.warnings}
        />
      ) : null}

      {takeoff.isPending ? (
        <TakeoffSkeleton />
      ) : !takeoff.data ? (
        <ErrorPanel
          title="Couldn’t calculate the takeoff"
          error={takeoff.error}
          onRetry={() => void takeoff.refetch()}
          showHomeLink={false}
        />
      ) : (
        <TakeoffBody
          projectId={projectId}
          takeoff={takeoff.data}
          sheets={sheets.data}
          countedSheets={countedSheets}
          sheetLinks={sheetLinks}
          hasIncludedSheets={includedSheets.length > 0}
          controls={
            <div className="flex flex-wrap items-center gap-4 print:hidden">
              <Switch
                checked={existingOn}
                onCheckedChange={setIncludeExisting}
                label="Include existing work"
                description="Pipe and fittings marked (E). Listed on separate lines."
              />
              <SheetFilter
                sheets={includedSheets}
                sources={sources}
                value={sheetIds}
                onChange={setSheetIds}
              />
              {updating ? (
                <span className="inline-flex items-center gap-2 text-sm text-ink-subtle">
                  <Spinner size="xs" /> Updating
                </span>
              ) : null}
            </div>
          }
        />
      )}
    </section>
  );
}

// ------------------------------------------------------------------ body

function TakeoffBody({
  projectId,
  takeoff,
  sheets,
  countedSheets,
  sheetLinks,
  hasIncludedSheets,
  controls,
}: {
  projectId: string;
  takeoff: Takeoff;
  sheets: SheetOut[] | undefined;
  /** Included sheets within the sheet filter: the ones this takeoff is built from. */
  countedSheets: SheetOut[];
  /** Takeoff sheet label -> sheet id. */
  sheetLinks: ReadonlyMap<string, string>;
  hasIncludedSheets: boolean;
  controls: ReactNode;
}) {
  const warnings = (
    <Warnings projectId={projectId} warnings={takeoff.warnings} sheetLinks={sheetLinks} />
  );
  const groups = useMemo(() => groupTakeoffLines(takeoff.lines), [takeoff.lines]);
  const priced = isPriced(takeoff);
  const { summary } = takeoff;

  if (takeoff.lines.length === 0) {
    const analyzing = sheets?.some(isSheetBusy) ?? false;
    const noSheets = (sheets?.length ?? 0) === 0;
    return (
      <div className="flex flex-col gap-6">
        {warnings}
        {hasIncludedSheets ? controls : null}
        <EmptyState
          icon={analyzing ? <Spinner size="md" /> : <FileSpreadsheet />}
          title={
            noSheets
              ? 'No drawings yet'
              : analyzing
                ? 'The takeoff fills in as sheets are analyzed'
                : 'Nothing to take off yet'
          }
          description={
            noSheets
              ? 'Upload the drawing set and the takeoff is built from the plumbing and mechanical sheets.'
              : analyzing
                ? 'Pipe, fittings and fixtures appear here as each sheet finishes.'
                : 'Include sheets in the takeoff on the Sheets tab, or open a sheet to trace pipe and count fixtures by hand.'
          }
          action={
            analyzing ? undefined : (
              <Link
                to={`/projects/${projectId}/sheets`}
                className={buttonClasses({ variant: noSheets ? 'primary' : 'secondary' })}
              >
                {noSheets ? <Upload aria-hidden="true" /> : null}
                {noSheets ? 'Upload drawings' : 'Go to sheets'}
              </Link>
            )
          }
          className="rounded-md border border-dashed border-line-strong bg-surface"
        />
      </div>
    );
  }

  const counted = countedSheets.length;
  const reviewed = countedSheets.filter((s) => s.reviewed).length;
  const wastePct = takeoff.lines.find((l) => l.category === 'pipe')?.waste_pct ?? 0;

  return (
    <div className="flex flex-col gap-6">
      <div
        className={cn(
          'grid gap-4 sm:grid-cols-2',
          priced ? 'xl:grid-cols-5' : 'lg:grid-cols-4',
          'print:grid-cols-5',
        )}
      >
        <StatCard
          label="Pipe, with waste"
          value={formatLF(summary.total_pipe_ft_with_waste)}
          detail={`${formatLF(summary.total_pipe_ft)} measured + ${formatNumber(wastePct)}% waste`}
        />
        <StatCard
          label="Fittings"
          value={formatInteger(summary.fittings)}
          detail={`${groups.find((g) => g.category === 'fitting')?.subtotal.lineCount ?? 0} line items`}
        />
        <StatCard
          label="Fixtures"
          value={formatInteger(summary.fixtures)}
          detail={`${groups.find((g) => g.category === 'fixture')?.subtotal.lineCount ?? 0} types`}
        />
        <StatCard
          label="Sheets included"
          value={formatInteger(counted)}
          detail={counted > 0 ? `${reviewed} of ${counted} reviewed` : 'No sheet is included'}
          tone={counted > 0 && reviewed < counted ? 'warning' : 'neutral'}
        />
        {priced ? (
          <StatCard
            label="Priced material"
            value={formatCurrency(summary.total_cost, { cents: false })}
            detail="Lines without a price are not included"
          />
        ) : null}
      </div>

      <div
        className={cn('grid items-start gap-4', takeoff.warnings.length > 0 && 'lg:grid-cols-2')}
      >
        <SystemBars bySystem={summary.by_system_ft} />
        {warnings}
      </div>

      {controls}
      <TakeoffTable groups={groups} priced={priced} projectId={projectId} />
    </div>
  );
}

function StatCard({
  label,
  value,
  detail,
  tone = 'neutral',
}: {
  label: string;
  value: string;
  detail?: string;
  tone?: 'neutral' | 'warning';
}) {
  return (
    <div className="flex flex-col gap-1 rounded-md border border-line bg-surface px-4 py-3">
      <p className="text-sm text-ink-muted">{label}</p>
      <p className="num text-3xl font-semibold text-ink">{value}</p>
      {detail ? (
        <p
          className={cn('num text-xs', tone === 'warning' ? 'text-warning-fg' : 'text-ink-subtle')}
        >
          {detail}
        </p>
      ) : null}
    </div>
  );
}

/** Horizontal bars of measured LF per system, in the system colors used on the drawings. */
function SystemBars({ bySystem }: { bySystem: Record<string, number> }) {
  const vocab = useVocabulary();
  const bars = systemBars(bySystem);
  if (bars.length === 0) return null;
  return (
    <section
      aria-labelledby="lf-by-system"
      className="rounded-md border border-line bg-surface px-4 py-3"
    >
      <h3 id="lf-by-system" className="text-sm font-medium text-ink">
        Measured pipe by system
      </h3>
      <ul className="mt-3 flex flex-col gap-2">
        {bars.map((bar) => (
          <li
            key={bar.code}
            className="grid grid-cols-[minmax(120px,180px)_1fr_80px] items-center gap-3 text-sm"
          >
            <span className="flex min-w-0 items-center gap-2">
              <ColorDot color={vocab.systemColor(bar.code)} size="md" />
              <span className="truncate text-ink">{vocab.systemName(bar.code)}</span>
            </span>
            <span className="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
              <span
                className="block h-full rounded-full print:[print-color-adjust:exact]"
                style={{
                  width: `${Math.max(2, bar.fraction * 100)}%`,
                  backgroundColor: vocab.systemColor(bar.code),
                }}
              />
            </span>
            <span className="num text-right text-ink-muted">{formatLF(bar.feet)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

const WARNINGS_SHOWN = 4;

/**
 * What to check before exporting, most important first (the server's order): sheets counted
 * twice, items still flagged for review, sheets not marked reviewed, then per-sheet notes.
 * Each sheet a warning names links to it; flagged items open the sheet's review list.
 */
function Warnings({
  projectId,
  warnings,
  sheetLinks,
}: {
  projectId: string;
  warnings: string[];
  sheetLinks: ReadonlyMap<string, string>;
}) {
  const [expanded, setExpanded] = useState(false);
  const all = useMemo(() => mergeRepeatedSheetWarnings(warnings), [warnings]);
  if (all.length === 0) return null;
  const shown = expanded ? all : all.slice(0, WARNINGS_SHOWN);
  return (
    <section
      aria-labelledby="takeoff-warnings"
      className="rounded-md border border-warning/25 bg-warning-subtle px-4 py-3"
    >
      <h3 id="takeoff-warnings" className="flex items-center gap-2 text-sm font-medium text-ink">
        <AlertTriangle className="size-4 text-warning" aria-hidden="true" />
        {all.length === 1
          ? 'Check before exporting'
          : `${all.length} things to check before exporting`}
      </h3>
      <ul className="mt-2 flex list-disc flex-col gap-1.5 break-words pl-10 text-sm leading-5 text-ink-muted">
        {shown.map((w) => (
          <li key={w}>
            <WarningText projectId={projectId} text={w} sheetLinks={sheetLinks} />
          </li>
        ))}
      </ul>
      {all.length > WARNINGS_SHOWN ? (
        <Button
          variant="ghost"
          size="sm"
          className="ml-4 mt-1 print:hidden"
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? 'Show fewer' : `Show all ${all.length}`}
        </Button>
      ) : null}
    </section>
  );
}

const LINK = 'focus-ring rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline';
const SHEETS_TAB = /the Sheets tab/;

/** One warning sentence with the sheets it names linked to the viewer. */
function WarningText({
  projectId,
  text,
  sheetLinks,
}: {
  projectId: string;
  text: string;
  sheetLinks: ReadonlyMap<string, string>;
}) {
  const parts = splitWarning(text, sheetLinks.keys());
  const review = isFlaggedItemsWarning(text);
  return (
    <>
      {parts.map((part, i) => {
        if (typeof part === 'string') {
          // "Exclude the copy you don't need on the Sheets tab": link the tab.
          const [before, after] = part.split(SHEETS_TAB);
          if (after === undefined) return part;
          return (
            <Fragment key={i}>
              {before}
              <Link to={`/projects/${projectId}/sheets`} className={LINK}>
                the Sheets tab
              </Link>
              {after}
            </Fragment>
          );
        }
        const sheetId = sheetLinks.get(part.label);
        if (!sheetId) return part.label;
        return (
          <Link
            key={i}
            to={`/projects/${projectId}/sheets/${sheetId}${review ? '?review=1' : ''}`}
            className={LINK}
            title={review ? `Review the flagged items on ${part.label}` : `Open ${part.label}`}
          >
            {part.label}
          </Link>
        );
      })}
      {isUnreviewedSheetsWarning(text) ? (
        <>
          {' '}
          <Link to={`/projects/${projectId}/sheets?review=1`} className={cn(LINK, 'print:hidden')}>
            Show sheets to review
          </Link>
        </>
      ) : null}
    </>
  );
}

function TakeoffSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading takeoff">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => (
          <div
            key={i}
            className="flex flex-col gap-2 rounded-md border border-line bg-surface px-4 py-3"
          >
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-8 w-32" />
            <Skeleton className="h-3 w-40" />
          </div>
        ))}
      </div>
      <Skeleton className="h-32 w-full" />
      <div className="flex flex-col gap-px overflow-hidden rounded-md border border-line bg-surface">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="flex items-center gap-6 px-3 py-3">
            <Skeleton className="h-4 flex-1" />
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-4 w-20" />
            <Skeleton className="h-4 w-20" />
          </div>
        ))}
      </div>
    </div>
  );
}
