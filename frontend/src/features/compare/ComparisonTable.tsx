/**
 * The comparison, line by line: grouped by category and system, the takeoff vs the manual takeoff,
 * the difference and a colored status. Each line traces back to the drawings (the takeoff's sheets,
 * "Show on drawing") and to the spreadsheet rows it came from.
 */
import { Info, ScanEye } from 'lucide-react';
import { Fragment } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import {
  Badge,
  buttonClasses,
  ColorDot,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
  IconButton,
  Popover,
  PopoverContent,
  PopoverTrigger,
  RowActions,
  Table,
  TBody,
  TD,
  TH,
  THead,
  Tooltip,
  TR,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { pluralize } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { refsBySheet } from '@/features/takeoff/traceModel';
import { highlightHref } from '@/features/viewer/lib/highlight';

import {
  differenceTone,
  formatAmount,
  formatDifference,
  formatPct,
  STATUS_META,
  type CategorySection,
  type RowGroup,
} from './compareModel';
import type { ComparisonRow, RowStatus } from './types';

const COLUMNS = 8;

/**
 * A row's status. Not a tab stop: mouse users get the hint on hover, screen readers read it with
 * the label, and the Status column header explains every status once.
 */
export function RowStatusBadge({ status }: { status: RowStatus }) {
  const meta = STATUS_META[status];
  return (
    <Tooltip content={meta.hint}>
      {/* A plain span takes the tooltip's ref (Badge doesn't forward one); not focusable. */}
      <span className="inline-flex">
        <Badge tone={meta.tone} dot>
          {meta.label}
          <span className="sr-only">: {meta.hint}</span>
        </Badge>
      </span>
    </Tooltip>
  );
}

const STATUS_ORDER: RowStatus[] = ['match', 'over', 'under', 'missing', 'extra'];

/** The Status column header: one button that explains every status. */
function StatusHelp() {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <IconButton
          label="What the statuses mean"
          icon={<Info />}
          size="sm"
          className="-my-1.5 size-6 text-ink-subtle"
        />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[26rem]" aria-label="What the statuses mean">
        <p className="mb-3 text-sm font-medium text-ink">What the statuses mean</p>
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-sm">
          {STATUS_ORDER.map((status) => {
            const meta = STATUS_META[status];
            return (
              <div key={status} className="contents">
                <dt className="pt-px">
                  <Badge tone={meta.tone} dot>
                    {meta.label}
                  </Badge>
                </dt>
                <dd className="text-ink-muted">{meta.hint}</dd>
              </div>
            );
          })}
        </dl>
      </PopoverContent>
    </Popover>
  );
}

export function ComparisonTable({
  sections,
  projectId,
  benchmarkId = null,
}: {
  sections: CategorySection[];
  projectId: string;
  /** The manual takeoff compared: "Show on drawing" links back to it. */
  benchmarkId?: string | null;
}) {
  return (
    <div className="overflow-x-auto border-t border-line lg:overflow-visible">
      <Table dense aria-label="Comparison lines">
        <THead sticky={false} className="lg:sticky lg:top-topbar lg:z-10">
          <TR>
            <TH className="group-data-[dense]/table:pl-4">Item</TH>
            <TH numeric width={104}>
              Takeoff
            </TH>
            <TH numeric width={104}>
              Manual
            </TH>
            <TH numeric width={104}>
              Difference
            </TH>
            <TH numeric width={72}>
              %
            </TH>
            <TH width={148}>
              <span className="inline-flex items-center gap-1">
                Status
                <StatusHelp />
              </span>
            </TH>
            <TH width={220}>Where</TH>
            <TH width={48} className="group-data-[dense]/table:pr-3">
              <span className="sr-only">Show on drawing</span>
            </TH>
          </TR>
        </THead>
        {sections.map((section, index) => (
          <TBody key={section.category}>
            <tr>
              <th
                scope="rowgroup"
                colSpan={COLUMNS}
                className={cn(
                  'h-9 border-b border-line bg-subtle px-4 text-left text-sm font-semibold text-ink',
                  index > 0 && 'border-t',
                )}
              >
                {section.label}
              </th>
            </tr>
            {section.groups.map((group) => (
              <Fragment key={group.key}>
                {section.groups.length > 1 || group.system ? <GroupHeader group={group} /> : null}
                {group.rows.map((row) => (
                  <Row key={row.key} row={row} projectId={projectId} benchmarkId={benchmarkId} />
                ))}
              </Fragment>
            ))}
          </TBody>
        ))}
      </Table>
    </div>
  );
}

function GroupHeader({ group }: { group: RowGroup }) {
  const vocab = useVocabulary();
  // One line: every cell centred on the same 32px row, the subtotals in the system name's size.
  return (
    <tr className="h-8 border-b border-line text-sm [&>*]:align-middle">
      <th scope="rowgroup" className="px-4 text-left font-medium text-ink">
        <span className="inline-flex items-center gap-2">
          {group.system ? <ColorDot color={vocab.systemColor(group.system)} size="md" /> : null}
          {group.title}
        </span>
      </th>
      <td className="num px-2 text-right text-ink-muted">{cell(group.ours, group.unit)}</td>
      <td className="num px-2 text-right text-ink-muted">{cell(group.theirs, group.unit)}</td>
      <td className="num px-2 text-right text-ink-muted">
        {formatDifference(group.ours - group.theirs, group.unit)}
      </td>
      <td colSpan={COLUMNS - 4} />
    </tr>
  );
}

function Row({
  row,
  projectId,
  benchmarkId,
}: {
  row: ComparisonRow;
  projectId: string;
  benchmarkId: string | null;
}) {
  // The status badge carries the colour; out-of-tolerance figures are only set in medium.
  const tone = differenceTone(row.status);
  return (
    <TR className="[&:hover>td]:bg-subtle">
      <TD className="group-data-[dense]/table:pl-9">
        <span className="text-ink">{rowName(row)}</span>
        {row.existing ? (
          <Badge tone="neutral" outline className="ml-2">
            Existing
          </Badge>
        ) : null}
      </TD>
      <TD numeric>{cell(row.ours, row.unit)}</TD>
      <TD numeric>{cell(row.theirs, row.unit)}</TD>
      <TD numeric className={tone}>
        {formatDifference(row.difference, row.unit)}
      </TD>
      <TD numeric className={tone}>
        {formatPct(row.difference_pct)}
      </TD>
      <TD>
        <RowStatusBadge status={row.status} />
      </TD>
      <TD>
        <Sources row={row} />
      </TD>
      <TD align="right" className="group-data-[dense]/table:pr-3">
        <RowActions>
          <ShowRowOnDrawing row={row} projectId={projectId} benchmarkId={benchmarkId} />
        </RowActions>
      </TD>
    </TR>
  );
}

/** The row's name without the group's system (already in the group header). */
function rowName(row: ComparisonRow): string {
  if (row.category === 'pipe') {
    return row.size_label ? `${row.size_label} pipe` : 'Pipe, no size';
  }
  if (row.category === 'fixture') return row.item_name ?? row.label;
  const name = row.category === 'valve' ? 'Valve' : (row.item_name ?? 'Fitting');
  return row.size_label ? `${row.size_label} ${inSentence(name)}` : name;
}

/** A type name after a size, as the server's labels: '1/2" tee', '2" valve'; 'P/T port' keeps its case. */
function inSentence(name: string): string {
  return /^[A-Z][a-z0-9 ]/.test(name) ? name[0]!.toLowerCase() + name.slice(1) : name;
}

function cell(value: number, unit: 'LF' | 'EA') {
  return (
    <>
      {formatAmount(value, unit)} <span className="text-xs text-ink-subtle">{unit}</span>
    </>
  );
}

/** Where a row's quantities come from: a short summary that opens the full list. */
function Sources({ row }: { row: ComparisonRow }) {
  const sheets = row.our_sheets.length ? row.our_sheets.join(', ') : null;
  const manual = row.manual_refs.length;
  if (!sheets && !manual) return <span className="text-ink-faint">—</span>;
  const hidden = manual - MANUAL_REFS_SHOWN;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="focus-ring -mx-1 block max-w-full truncate rounded-sm px-1 text-left text-xs text-ink-muted transition-colors duration-fast hover:text-ink hover:underline hover:decoration-line-strong hover:underline-offset-2"
        >
          <span className="sr-only">Where {row.label} comes from: </span>
          {sheets ?? <span className="text-ink-subtle">Not on any sheet</span>}
          {manual ? (
            <span className="text-ink-subtle">
              {' · '}
              {manual === 1 ? `row ${row.manual_refs[0]!.row}` : pluralize(manual, 'row')}
            </span>
          ) : null}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-0" aria-label={`Where ${row.label} comes from`}>
        <div className="flex max-h-80 flex-col gap-3 overflow-y-auto p-3 text-sm">
          <p className="font-medium text-ink">{row.label}</p>
          {sheets ? (
            <section className="flex flex-col gap-1">
              <h4 className="text-xs font-medium text-ink-subtle">Takeoff</h4>
              <dl className="flex flex-col gap-0.5">
                {Object.entries(row.our_by_sheet).map(([sheet, qty]) => (
                  <div key={sheet} className="flex items-baseline justify-between gap-6">
                    <dt className="text-ink">{sheet}</dt>
                    <dd className="num text-ink-muted">
                      {formatAmount(qty, row.unit)} {row.unit}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ) : null}
          {manual ? (
            <section className="flex flex-col gap-1">
              <h4 className="text-xs font-medium text-ink-subtle">Manual takeoff</h4>
              <ul className="flex flex-col gap-1.5">
                {row.manual_refs.slice(0, MANUAL_REFS_SHOWN).map((ref) => (
                  <li
                    key={`${ref.worksheet}-${ref.row}`}
                    className="flex items-baseline justify-between gap-6"
                  >
                    <span className="min-w-0">
                      <span className="block truncate text-ink" title={ref.text}>
                        “{ref.text}”
                      </span>
                      <span className="block text-xs text-ink-subtle">
                        {ref.worksheet}, row {ref.row}
                        {ref.sheet_ref ? ` · ${ref.sheet_ref}` : ''}
                      </span>
                    </span>
                    <span className="num shrink-0 text-ink-muted">
                      {formatAmount(ref.quantity, row.unit)} {row.unit}
                    </span>
                  </li>
                ))}
              </ul>
              {hidden > 0 ? (
                <p className="text-xs text-ink-subtle">{pluralize(hidden, 'more row')}</p>
              ) : null}
            </section>
          ) : null}
        </div>
      </PopoverContent>
    </Popover>
  );
}

const MANUAL_REFS_SHOWN = 8;

function ShowRowOnDrawing({
  row,
  projectId,
  benchmarkId,
}: {
  row: ComparisonRow;
  projectId: string;
  benchmarkId: string | null;
}) {
  const navigate = useNavigate();
  const groups = refsBySheet(row.our_items);
  if (groups.length === 0) return null;
  const label = row.label;
  const href = (g: { sheetId: string; ids: string[] }) =>
    highlightHref(projectId, g.sheetId, g.ids, { label, source: 'compare', ref: benchmarkId });
  const name = `Show ${label} on the drawing`;
  if (groups.length === 1) {
    const g = groups[0]!;
    return (
      <Tooltip content={`Show on drawing (${g.label})`}>
        <Link
          to={href(g)}
          aria-label={name}
          className={buttonClasses({ variant: 'ghost', size: 'sm', iconOnly: true })}
        >
          <ScanEye aria-hidden="true" />
        </Link>
      </Tooltip>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <IconButton label={name} tooltip={false} icon={<ScanEye />} size="sm" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>Show on which sheet?</DropdownMenuLabel>
        {groups.map((g) => (
          <DropdownMenuItem key={g.sheetId} onSelect={() => navigate(href(g))}>
            <span className="num flex w-full items-center justify-between gap-6">
              <span className="font-medium">{g.label}</span>
              <span className="text-xs text-ink-subtle">{pluralize(g.ids.length, 'item')}</span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
