/**
 * The comparison, row by row: grouped by category and system, the takeoff vs the manual takeoff,
 * the difference and a colored status. Each row traces back to the drawings (the takeoff's sheets,
 * "Show on drawing") and to the spreadsheet rows it came from.
 */
import { ScanEye } from 'lucide-react';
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

export function RowStatusBadge({ status }: { status: RowStatus }) {
  const meta = STATUS_META[status];
  return (
    <Tooltip content={meta.hint}>
      <span className="inline-flex" tabIndex={0}>
        <Badge tone={meta.tone} dot>
          {meta.label}
        </Badge>
      </span>
    </Tooltip>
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
      <Table dense aria-label="Comparison rows">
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
            <TH width={148}>Status</TH>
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
  return (
    <tr className="border-b border-line">
      <th scope="rowgroup" className="h-8 px-4 pt-1 text-left text-sm font-medium text-ink">
        <span className="inline-flex items-center gap-2">
          {group.system ? <ColorDot color={vocab.systemColor(group.system)} size="md" /> : null}
          {group.title}
        </span>
      </th>
      <td className="num px-2 text-right text-xs text-ink-subtle">
        {formatAmount(group.ours, group.unit)} {group.unit}
      </td>
      <td className="num px-2 text-right text-xs text-ink-subtle">
        {formatAmount(group.theirs, group.unit)} {group.unit}
      </td>
      <td className="num px-2 text-right text-xs text-ink-subtle">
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
  const tone = differenceTone(row.status, true);
  return (
    <TR className="hover:[&>td]:bg-subtle">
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
    return row.size_label ? `${row.size_label} pipe` : 'Size not stated';
  }
  if (row.category === 'fixture') return row.item_name ?? row.label;
  const name = row.category === 'valve' ? 'Valve' : (row.item_name ?? 'Fitting');
  return row.size_label ? `${row.size_label} ${name}` : name;
}

function cell(value: number, unit: 'LF' | 'EA') {
  return (
    <>
      {formatAmount(value, unit)} <span className="text-xs text-ink-subtle">{unit}</span>
    </>
  );
}

function Sources({ row }: { row: ComparisonRow }) {
  const ours = row.our_sheets.length ? row.our_sheets.join(', ') : null;
  const manual = row.manual_refs.length;
  if (!ours && !manual) return <span className="text-ink-faint">—</span>;
  const details = (
    <span className="flex flex-col gap-2 py-1">
      {ours ? (
        <span className="flex flex-col">
          <span className="font-medium">Takeoff</span>
          {Object.entries(row.our_by_sheet).map(([sheet, qty]) => (
            <span key={sheet} className="num">
              {sheet}: {formatAmount(qty, row.unit)} {row.unit}
            </span>
          ))}
        </span>
      ) : null}
      {manual ? (
        <span className="flex flex-col">
          <span className="font-medium">Manual takeoff</span>
          {row.manual_refs.slice(0, 8).map((ref) => (
            <span key={`${ref.worksheet}-${ref.row}`}>
              {ref.worksheet} row {ref.row}
              {ref.sheet_ref ? ` (${ref.sheet_ref})` : ''}: “{ref.text}” —{' '}
              <span className="num">
                {formatAmount(ref.quantity, row.unit)} {row.unit}
              </span>
            </span>
          ))}
          {row.manual_refs.length > 8 ? <span>+{row.manual_refs.length - 8} more</span> : null}
        </span>
      ) : null}
    </span>
  );
  return (
    <Tooltip content={details}>
      <span className="block cursor-default truncate text-xs text-ink-muted" tabIndex={0}>
        {ours ?? <span className="text-ink-subtle">Not on any sheet</span>}
        {manual ? (
          <span className="text-ink-subtle">
            {' · '}
            {manual === 1 ? `row ${row.manual_refs[0]!.row}` : `${manual} rows`}
          </span>
        ) : null}
      </span>
    </Tooltip>
  );
}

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
              <span className="text-xs text-ink-subtle">
                {g.ids.length} {g.ids.length === 1 ? 'item' : 'items'}
              </span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
