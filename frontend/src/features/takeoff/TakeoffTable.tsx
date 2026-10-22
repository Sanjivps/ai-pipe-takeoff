/**
 * The material takeoff as an estimator reads it: grouped by category (pipe, fittings,
 * fixtures, hangers) and system, with a subtotal per system and a total per category.
 * Category groups collapse to their total. Numbers are right-aligned tabular figures; price
 * columns appear only when priced. "Show on drawing" sits at the end of each row.
 */
import { ChevronRight } from 'lucide-react';
import { Fragment, useState } from 'react';

import type { TakeoffCategory, TakeoffLine } from '@/api/types';
import {
  Badge,
  ColorDot,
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
import { EMPTY, formatCurrency, formatInteger } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { ShowOnDrawing } from './ShowOnDrawing';
import {
  basisSummary,
  basisText,
  compactSheetLabels,
  formatQty,
  lineItemName,
  lineSize,
  lineTag,
  sheetBreakdown,
  summarizeSheets,
  type CategoryGroup,
  type Subtotal,
} from './takeoffModel';

export interface TakeoffTableProps {
  groups: CategoryGroup[];
  priced: boolean;
  /** Enables "Show on drawing" on each line (the items it counts, traced in the viewer). */
  projectId?: string;
}

export function TakeoffTable({ groups, priced, projectId }: TakeoffTableProps) {
  const vocab = useVocabulary();
  const [collapsed, setCollapsed] = useState<ReadonlySet<TakeoffCategory>>(new Set());
  const columns = (priced ? 10 : 8) + 1;

  const toggle = (category: TakeoffCategory) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(category)) next.delete(category);
      else next.add(category);
      return next;
    });

  return (
    <Table dense aria-label="Takeoff lines">
      <THead sticky={false} className="sticky top-topbar z-10 print:static">
        <TR>
          <TH className="group-data-[dense]/table:pl-4">Item</TH>
          <TH numeric width={104}>
            Size
          </TH>
          <TH width="22%">Material</TH>
          <TH numeric width={88}>
            Qty
          </TH>
          <TH width={48}>Unit</TH>
          <TH numeric width={96}>
            With waste
          </TH>
          <TH numeric width={64}>
            Sticks
          </TH>
          <TH width={128}>Sheets</TH>
          {priced ? (
            <>
              <TH numeric width={96}>
                Unit cost
              </TH>
              <TH numeric width={112}>
                Extended
              </TH>
            </>
          ) : null}
          <TH width={44} className="group-data-[dense]/table:pr-3">
            <span className="sr-only">Show on drawing</span>
          </TH>
        </TR>
      </THead>
      {groups.map((group) => {
        const isCollapsed = collapsed.has(group.category);
        return (
          <TBody key={group.category}>
            <tr>
              <th
                scope="rowgroup"
                colSpan={columns}
                className="h-9 border-b border-t border-line bg-subtle p-0 text-left text-sm font-semibold text-ink"
              >
                <button
                  type="button"
                  aria-expanded={!isCollapsed}
                  onClick={() => toggle(group.category)}
                  className="focus-ring-inset flex h-9 w-full items-center gap-2 px-3 text-left transition-colors duration-fast hover:bg-muted print:pointer-events-none"
                >
                  <ChevronRight
                    aria-hidden="true"
                    className={cn(
                      'size-4 shrink-0 text-ink-subtle transition-transform duration-base ease-out print:hidden',
                      !isCollapsed && 'rotate-90',
                    )}
                  />
                  {group.label}
                  <span className="num text-xs font-normal text-ink-subtle">
                    {group.subtotal.lineCount} {group.subtotal.lineCount === 1 ? 'line' : 'lines'}
                  </span>
                </button>
              </th>
            </tr>
            {isCollapsed
              ? null
              : group.systems.map((system) => (
                  <Fragment key={system.key}>
                    {group.bySystem ? (
                      <tr>
                        <th
                          scope="rowgroup"
                          colSpan={columns}
                          className="h-8 border-b border-line bg-surface px-4 pt-1 text-left text-sm font-medium text-ink"
                        >
                          <span className="inline-flex items-center gap-2">
                            <ColorDot color={vocab.systemColor(system.system)} size="md" />
                            {system.systemName ?? vocab.systemName(system.system)}
                          </span>
                        </th>
                      </tr>
                    ) : null}
                    {system.lines.map((line, i) => (
                      <LineRow
                        key={`${line.description}-${i}`}
                        line={line}
                        priced={priced}
                        indent={group.bySystem}
                        projectId={projectId}
                      />
                    ))}
                    {group.bySystem && group.systems.length > 1 ? (
                      <SubtotalRow
                        label={`${system.systemName ?? vocab.systemName(system.system)} subtotal`}
                        subtotal={system.subtotal}
                        priced={priced}
                      />
                    ) : null}
                  </Fragment>
                ))}
            <SubtotalRow
              label={`Total ${group.label.toLowerCase()}`}
              subtotal={group.subtotal}
              priced={priced}
              strong
            />
          </TBody>
        );
      })}
    </Table>
  );
}

/** Counted items (EA) carry no waste; their "with waste" cell stays empty. */
const hasWaste = (line: TakeoffLine) =>
  line.waste_pct > 0 || line.quantity_with_waste !== line.quantity;

const Faint = () => <span className="text-ink-faint">{EMPTY}</span>;

function LineRow({
  line,
  priced,
  indent,
  projectId,
}: {
  line: TakeoffLine;
  priced: boolean;
  indent: boolean;
  projectId?: string;
}) {
  // Copies of a sheet number from two files are listed once; the tooltip names each file.
  const compact = compactSheetLabels(line.sheets);
  const sheets = summarizeSheets(compact, 3);
  const shortened = sheets.hidden > 0 || compact.length < line.sheets.length;
  const breakdown = sheetBreakdown(line);
  const tag = lineTag(line);
  const basis = basisText(line.basis);
  const summary = basisSummary(line) ?? basis;
  const counted = line.unit === 'EA';
  const sheetsText = (
    <span className="num" tabIndex={breakdown.length > 0 || shortened ? 0 : undefined}>
      {sheets.text}
      {sheets.hidden > 0 ? <span className="text-ink-subtle"> +{sheets.hidden}</span> : null}
    </span>
  );
  return (
    <TR className="[&:hover>td]:bg-subtle">
      <TD
        className={cn(
          indent ? 'group-data-[dense]/table:pl-8' : 'group-data-[dense]/table:pl-4',
          basis && 'py-1.5',
        )}
      >
        <span className="inline-flex items-center gap-2" title={line.description}>
          <span className="text-ink">{lineItemName(line)}</span>
          {tag ? (
            <Badge outline className="num">
              {tag}
            </Badge>
          ) : null}
          {line.existing ? <Badge outline>Existing</Badge> : null}
        </span>
        {basis ? (
          // Derived quantities (couplings, vertical riser pipe): how the number was worked out,
          // one short line; the full derivation is in the tooltip.
          <Tooltip content={basis} align="start">
            <p
              tabIndex={0}
              className="focus-ring mt-0.5 w-fit max-w-80 truncate rounded-sm text-xs text-ink-subtle"
            >
              {summary}
            </p>
          </Tooltip>
        ) : null}
      </TD>
      <TD numeric className="whitespace-nowrap">
        {lineSize(line)}
      </TD>
      <TD muted truncate title={line.material ?? undefined}>
        {line.material ?? <Faint />}
      </TD>
      <TD numeric>{formatQty(line.quantity, line.unit)}</TD>
      <TD muted className="text-xs">
        {line.unit}
      </TD>
      <TD numeric className="font-medium">
        {hasWaste(line) ? (
          formatQty(line.quantity_with_waste, line.unit)
        ) : counted ? null : (
          <Faint />
        )}
      </TD>
      <TD numeric>
        {line.sticks != null ? formatInteger(line.sticks) : counted ? null : <Faint />}
      </TD>
      <TD muted className="text-xs">
        {breakdown.length > 0 ? (
          <Tooltip
            content={
              <dl className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5">
                {breakdown.map(([sheet, qty]) => (
                  <div key={sheet} className="contents">
                    <dt>{sheet}</dt>
                    <dd className="num text-right">
                      {formatQty(qty, line.unit)} {line.unit}
                    </dd>
                  </div>
                ))}
              </dl>
            }
          >
            {sheetsText}
          </Tooltip>
        ) : shortened ? (
          <Tooltip content={line.sheets.join(', ')}>{sheetsText}</Tooltip>
        ) : (
          sheetsText
        )}
      </TD>
      {priced ? (
        <>
          <TD numeric muted>
            {formatCurrency(line.unit_cost)}
          </TD>
          <TD numeric>{formatCurrency(line.extended_cost)}</TD>
        </>
      ) : null}
      <TD className="group-data-[dense]/table:pr-3">
        {projectId ? (
          <RowActions className="print:hidden">
            <ShowOnDrawing projectId={projectId} line={line} label={line.description} />
          </RowActions>
        ) : null}
      </TD>
    </TR>
  );
}

function SubtotalRow({
  label,
  subtotal,
  priced,
  strong = false,
}: {
  label: string;
  subtotal: Subtotal;
  priced: boolean;
  strong?: boolean;
}) {
  // Totals: bold on the subtle fill. System subtotals: a lighter tint with medium-weight figures
  // and a muted label, so they never read as another item line.
  const cell = cn(
    strong ? 'bg-subtle font-semibold text-ink' : 'bg-subtle/60 font-medium text-ink',
  );
  return (
    <TR>
      <TD
        colSpan={3}
        className={cn(
          cell,
          strong ? 'group-data-[dense]/table:pl-4' : 'text-ink-muted group-data-[dense]/table:pl-8',
        )}
      >
        {label}
      </TD>
      <TD numeric className={cell}>
        {formatQty(subtotal.quantity, subtotal.unit)}
      </TD>
      <TD className={cn(cell, 'text-xs font-normal text-ink-muted')}>{subtotal.unit ?? ''}</TD>
      <TD numeric className={cell}>
        {subtotal.quantityWithWaste !== subtotal.quantity
          ? formatQty(subtotal.quantityWithWaste, subtotal.unit)
          : ''}
      </TD>
      <TD numeric className={cell}>
        {subtotal.sticks != null ? formatInteger(subtotal.sticks) : ''}
      </TD>
      <TD className={cell} />
      {priced ? (
        <>
          <TD className={cell} />
          <TD numeric className={cell}>
            {subtotal.extendedCost != null ? formatCurrency(subtotal.extendedCost) : ''}
          </TD>
        </>
      ) : null}
      <TD className={cell} />
    </TR>
  );
}
