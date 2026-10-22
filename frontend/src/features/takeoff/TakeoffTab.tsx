/**
 * Route `/projects/:projectId/takeoff`: the material takeoff.
 *
 * One summary card (approval status, then the headline quantities), measured pipe by system
 * beside what to check before exporting, then the grouped table with its filters (existing
 * work, sheets, one system). Exports use the same filters, except the system filter, which
 * only narrows the table. The page prints cleanly (landscape, chrome hidden).
 */
import './takeoff-print.css';

import { FileSpreadsheet, HelpCircle, Upload, X } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';

import { isSheetBusy, useDocuments, useProjectSettings, useSheets, useTakeoff } from '@/api/hooks';
import type { SheetOut, Takeoff } from '@/api/types';
import { ErrorPanel, MetaDot, SectionHeader } from '@/components/layout';
import {
  buttonClasses,
  Callout,
  EmptyState,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Skeleton,
  Spinner,
  StatGroup,
  StatTile,
  Switch,
  Tooltip,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import {
  formatCurrency,
  formatDateTime,
  formatInteger,
  formatNumber,
  formatRelativeDate,
} from '@/lib/format';
import { useDelayedFlag } from '@/lib/motion';
import { useVocabulary } from '@/lib/systems';

import { fileNamesOf, sharedSheetNumbers } from '@/features/projects/sheetModel';

import { ApprovalPanel } from './ApprovalPanel';
import { ExportMenu } from './ExportMenu';
import { SheetFilter } from './SheetFilter';
import { SystemBars } from './SystemBars';
import { TakeoffChecks } from './TakeoffChecks';
import { TakeoffTable } from './TakeoffTable';
import {
  groupTakeoffLines,
  isPriced,
  pipeBreakdown,
  takeoffSheetIds,
  type PipeBreakdown,
} from './takeoffModel';

const plural = (n: number, one: string, many = `${one}s`) =>
  `${formatInteger(n)} ${n === 1 ? one : many}`;
const lf = (n: number) => formatNumber(n, { digits: 0 });

export function TakeoffTab() {
  const { projectId = '' } = useParams();
  const settings = useProjectSettings(projectId);
  const sheets = useSheets(projectId);
  const documents = useDocuments(projectId);
  const canApprove = useCanEdit();
  const [includeExisting, setIncludeExisting] = useState<boolean | undefined>(undefined);
  const [sheetIds, setSheetIds] = useState<string[] | null>(null);

  const query = { includeExisting, sheetIds: sheetIds ?? undefined };
  const takeoff = useTakeoff(projectId, query);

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
  const defaultExisting = settings.data?.include_existing ?? false;
  const existingOn = includeExisting ?? defaultExisting;
  const filtered = sheetIds !== null || existingOn !== defaultExisting;
  const updating = useDelayedFlag(takeoff.isFetching && takeoff.isPlaceholderData, 150);
  const data = takeoff.data;
  const hasTakeoff = Boolean(data && (data.lines.length > 0 || data.approval));
  const approved = Boolean(data?.approval?.approved && !data.approval.stale);

  return (
    <section aria-labelledby="takeoff-title" className="flex flex-col gap-6" data-takeoff-print>
      <SectionHeader
        title={<span id="takeoff-title">Takeoff</span>}
        description={
          data && hasTakeoff ? (
            <span className="num inline-flex flex-wrap items-center gap-x-2">
              <span>{plural(sheetCount, 'sheet')}</span>
              <MetaDot />
              <span>
                Updated{' '}
                <time dateTime={data.generated_at} title={formatDateTime(data.generated_at)}>
                  {formatRelativeDate(data.generated_at)}
                </time>
              </span>
              {existingOn ? (
                <>
                  <MetaDot />
                  <span>Existing work included</span>
                </>
              ) : null}
            </span>
          ) : (
            'Pipe, fittings and fixtures from the included sheets, ready to export.'
          )
        }
        actions={
          data && data.lines.length > 0 ? (
            <ExportMenu
              projectId={projectId}
              query={query}
              template={settings.data?.export_template}
              primary={approved || !canApprove}
            />
          ) : undefined
        }
      />

      {takeoff.isPending ? (
        <TakeoffSkeleton />
      ) : !data ? (
        <ErrorPanel
          title="Couldn’t calculate the takeoff"
          error={takeoff.error}
          onRetry={() => void takeoff.refetch()}
          showHomeLink={false}
        />
      ) : (
        <TakeoffBody
          projectId={projectId}
          takeoff={data}
          sheets={sheets.data}
          countedSheets={countedSheets}
          sheetLinks={sheetLinks}
          hasIncludedSheets={includedSheets.length > 0}
          filtered={filtered}
          renderControls={(systemFilter) => (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 print:hidden">
              <SheetFilter
                sheets={includedSheets}
                sources={sources}
                value={sheetIds}
                onChange={setSheetIds}
              />
              <Switch
                checked={existingOn}
                onCheckedChange={setIncludeExisting}
                label="Include existing work"
                size="sm"
              />
              {systemFilter}
              <span
                aria-live="polite"
                className={cn(
                  'inline-flex items-center gap-2 text-xs text-ink-subtle transition-opacity duration-fast',
                  updating ? 'opacity-100' : 'opacity-0',
                )}
              >
                {updating ? (
                  <>
                    <Spinner size="xs" /> Updating
                  </>
                ) : null}
              </span>
            </div>
          )}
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
  filtered,
  renderControls,
}: {
  projectId: string;
  takeoff: Takeoff;
  sheets: SheetOut[] | undefined;
  /** Included sheets within the sheet filter: the ones this takeoff is built from. */
  countedSheets: SheetOut[];
  /** Takeoff sheet label -> sheet id. */
  sheetLinks: ReadonlyMap<string, string>;
  hasIncludedSheets: boolean;
  filtered: boolean;
  renderControls: (systemFilter: ReactNode) => ReactNode;
}) {
  const vocab = useVocabulary();
  const [system, setSystem] = useState<string | null>(null);
  const shownLines = useMemo(
    () => (system ? takeoff.lines.filter((l) => l.system === system) : takeoff.lines),
    [takeoff.lines, system],
  );
  const groups = useMemo(() => groupTakeoffLines(shownLines), [shownLines]);
  const priced = isPriced(takeoff);
  const analyzing = sheets?.some(isSheetBusy) ?? false;
  const checks = (
    <TakeoffChecks projectId={projectId} warnings={takeoff.warnings} sheetLinks={sheetLinks} />
  );

  if (takeoff.lines.length === 0) {
    const noSheets = (sheets?.length ?? 0) === 0;
    return (
      <div className="flex flex-col gap-6">
        {takeoff.approval ? (
          <SummaryCard
            projectId={projectId}
            takeoff={takeoff}
            countedSheets={countedSheets}
            filtered={filtered}
          />
        ) : null}
        {hasIncludedSheets ? renderControls(null) : null}
        {checks}
        <EmptyState
          variant="section"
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
              ? 'Upload a drawing set. The takeoff is built from its plumbing and mechanical sheets.'
              : analyzing
                ? 'Pipe, fittings and fixtures appear here as each sheet finishes.'
                : 'Include sheets on the Sheets tab, or trace pipe on a sheet by hand.'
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
        />
      </div>
    );
  }

  const systemFilter = system ? (
    <Tooltip content="Only the table is filtered. Exports include every system.">
      <button
        type="button"
        onClick={() => setSystem(null)}
        aria-label={`Clear the system filter (${vocab.systemName(system)})`}
        className="focus-ring inline-flex h-7 items-center gap-1.5 rounded-full border border-accent-muted bg-accent-subtle pl-2.5 pr-1.5 text-xs font-medium text-accent-fg transition-colors duration-fast hover:bg-accent-muted/60 animate-in fade-in-0"
      >
        {vocab.systemName(system)}
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </Tooltip>
  ) : null;

  return (
    <div className="flex flex-col gap-6">
      {analyzing ? (
        <Callout tone="info" title="Analysis is running">
          Quantities update as each sheet finishes.
        </Callout>
      ) : null}

      <SummaryCard
        projectId={projectId}
        takeoff={takeoff}
        countedSheets={countedSheets}
        filtered={filtered}
      />

      <div
        className={cn(
          'grid items-start gap-6',
          takeoff.warnings.length > 0 && 'lg:grid-cols-2 print:grid-cols-1',
        )}
      >
        <SystemBars
          bySystem={takeoff.summary.by_system_ft}
          selected={system}
          onSelect={setSystem}
        />
        {checks}
      </div>

      <section
        aria-labelledby="takeoff-lines"
        className="rounded-md border border-line bg-surface overflow-clip print:border-0"
      >
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 px-4 py-3">
          <h3 id="takeoff-lines" className="text-base font-semibold text-ink">
            Lines{' '}
            <span className="num ml-1 text-sm font-normal text-ink-subtle">
              {formatInteger(shownLines.length)}
            </span>
          </h3>
          {renderControls(systemFilter)}
        </div>
        <TakeoffTable groups={groups} priced={priced} projectId={projectId} />
      </section>
    </div>
  );
}

// ------------------------------------------------------------------ summary

function SummaryCard({
  projectId,
  takeoff,
  countedSheets,
  filtered,
}: {
  projectId: string;
  takeoff: Takeoff;
  countedSheets: SheetOut[];
  filtered: boolean;
}) {
  const { summary } = takeoff;
  const pipe = pipeBreakdown(takeoff);
  const counted = countedSheets.length;
  const reviewed = countedSheets.filter((s) => s.reviewed).length;
  const couplings = summary.couplings ?? 0;
  const priced = isPriced(takeoff);
  const hasLines = takeoff.lines.length > 0;

  return (
    <div className="rounded-md border border-line bg-surface">
      <ApprovalPanel
        projectId={projectId}
        approval={takeoff.approval}
        warnings={takeoff.warnings}
        filtered={filtered}
      />
      {hasLines ? (
        <div className="overflow-x-auto border-t border-line">
          <StatGroup
            aria-label="Takeoff totals"
            className="min-w-[720px] rounded-none border-0 bg-transparent [&>*]:py-4"
          >
            <StatTile
              label={
                <span className="inline-flex items-center gap-1">
                  Measured pipe
                  <PipeHelp pipe={pipe} />
                </span>
              }
              value={pipe.measured}
              format={lf}
              unit="LF"
              note={
                pipe.vertical > 0
                  ? `${lf(pipe.plan)} plan + ${lf(pipe.vertical)} vertical`
                  : 'Measured on the plans'
              }
            />
            <StatTile
              label="With waste"
              value={pipe.withWaste}
              format={lf}
              unit="LF"
              note={`+${formatNumber(pipe.wastePct)}% waste`}
            />
            <StatTile label="Fittings" value={summary.fittings} format={formatInteger} unit="EA" />
            {couplings > 0 ? (
              <StatTile
                label="Couplings"
                value={couplings}
                format={formatInteger}
                unit="EA"
                note="Worked out per material"
              />
            ) : null}
            <StatTile label="Fixtures" value={summary.fixtures} format={formatInteger} unit="EA" />
            <StatTile
              label="Sheets reviewed"
              value={
                <>
                  {formatInteger(reviewed)}
                  <span className="text-base font-medium text-ink-subtle">
                    {' '}
                    of {formatInteger(counted)}
                  </span>
                </>
              }
              note={
                counted === 0 ? (
                  'No sheet is included'
                ) : reviewed < counted ? (
                  <Link
                    to={`/projects/${projectId}/sheets?review=1`}
                    className="focus-ring rounded-sm font-medium text-accent-fg hover:underline print:hidden"
                  >
                    Review the rest
                  </Link>
                ) : (
                  'All reviewed'
                )
              }
            />
            {priced ? (
              <StatTile
                label="Priced material"
                value={formatCurrency(summary.total_cost, { cents: false })}
                note="Lines without a price aren’t included"
              />
            ) : null}
          </StatGroup>
        </div>
      ) : null}
    </div>
  );
}

/** "How this is counted": the measured pipe total broken into its parts. */
function PipeHelp({ pipe }: { pipe: PipeBreakdown }) {
  const row = (label: string, value: string, strong = false) => (
    <div
      className={cn('flex items-baseline justify-between gap-6', strong && 'font-medium text-ink')}
    >
      <dt>{label}</dt>
      <dd className="num">{value}</dd>
    </div>
  );
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label="How measured pipe is counted"
          className="focus-ring -m-0.5 rounded-full p-0.5 text-ink-faint transition-colors duration-fast hover:text-ink-muted print:hidden"
        >
          <HelpCircle className="size-3.5" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80" aria-label="How measured pipe is counted">
        <div className="flex flex-col gap-3 text-sm text-ink-muted">
          <p className="font-medium text-ink">How measured pipe is counted</p>
          <dl className="flex flex-col gap-1">
            {row('Pipe measured on the plans', `${lf(pipe.plan)} LF`)}
            {pipe.vertical > 0 ? row('Vertical riser pipe', `${lf(pipe.vertical)} LF`) : null}
            {pipe.existing > 0 ? row('Existing pipe (included)', `${lf(pipe.existing)} LF`) : null}
            <div className="my-0.5 border-t border-line" />
            {row('Measured pipe', `${lf(pipe.measured)} LF`, true)}
            {row(
              `Waste, ${formatNumber(pipe.wastePct)}%`,
              `+${lf(pipe.withWaste - pipe.measured)} LF`,
            )}
            {row('With waste', `${lf(pipe.withWaste)} LF`, true)}
          </dl>
          <p className="text-xs text-ink-subtle">
            Pipe drawn for reference only (an area enlarged on another sheet) is counted once, where
            it’s drawn at full size. Existing work is left out unless you include it.
          </p>
        </div>
      </PopoverContent>
    </Popover>
  );
}

// ------------------------------------------------------------------ loading

function TakeoffSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading takeoff">
      <div className="rounded-md border border-line bg-surface">
        <div className="flex items-center gap-4 px-4 py-3">
          <Skeleton className="h-6 w-28 rounded" />
          <Skeleton className="h-4 w-80" />
        </div>
        <div className="grid grid-cols-5 divide-x divide-line border-t border-line">
          {Array.from({ length: 5 }, (_, i) => (
            <div key={i} className="flex flex-col gap-2 px-4 py-4">
              <Skeleton className="h-3 w-20" />
              <Skeleton className="h-6 w-24" />
              <Skeleton className="h-3 w-28" />
            </div>
          ))}
        </div>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Skeleton className="h-56 w-full rounded-md" />
        <Skeleton className="h-56 w-full rounded-md" />
      </div>
      <div className="flex flex-col overflow-hidden rounded-md border border-line bg-surface">
        <div className="flex items-center justify-between px-4 py-3">
          <Skeleton className="h-5 w-24" />
          <Skeleton className="h-7 w-72" />
        </div>
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="flex items-center gap-6 border-t border-line px-4 py-2.5">
            <Skeleton className="h-4 flex-1" />
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-4 w-20" />
          </div>
        ))}
      </div>
    </div>
  );
}
