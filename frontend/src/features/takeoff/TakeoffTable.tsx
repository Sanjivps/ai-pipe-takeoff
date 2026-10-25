/**
 * The material takeoff as an estimator reads it: grouped by category (pipe, fittings,
 * fixtures, hangers) and system, with a subtotal per system and a total per category.
 * Category groups collapse to their total. Numbers are right-aligned tabular figures; price
 * columns appear only when priced. "Show on drawing" sits at the end of each row.
 */
import { ChevronRight } from 'lucide-react';
import { Fragment, useState, type ReactNode } from 'react';

import type { TakeoffLine } from '@/api/types';
import {
  Badge,
  ColorDot,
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
import { EMPTY, formatCurrency, formatInteger } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { ShowOnDrawing } from './ShowOnDrawing';
import { refsBySheet } from './traceModel';
import {
  basisSummary,
  basisText,
  compactSheetLabels,
  formatQty,
  lineItemName,
  lineSize,
  lineTag,
  sheetBreakdown,
  SUBCATEGORY_LABELS,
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
  // Keyed by group (the category, or "coupling" for computed couplings).
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const columns = (priced ? 10 : 8) + 1;

  const toggle = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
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
          <TH numeric width={64} title="Sticks to order, with waste">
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
        const isCollapsed = collapsed.has(group.key);
        return (
          <TBody key={group.key}>
            <tr>
              <th
                scope="rowgroup"
                colSpan={columns}
                className="h-9 border-b border-t border-line bg-subtle p-0 text-left text-sm font-semibold text-ink"
              >
                <button
                  type="button"
                  aria-expanded={!isCollapsed}
                  onClick={() => toggle(group.key)}
                  className="focus-ring-inset flex h-9 w-full items-center gap-2 px-3 text-left transition-colors duration-fast hover:bg-muted print:pointer-events-none"
                >
                  <ChevronRight
                    aria-hidden="true"
                    className={cn(
                      'size-4 shrink-0 text-ink-subtle transition-transform duration-base motion-reduce:transition-none ease-out print:hidden',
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
              label={group.totalLabel}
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
  // Copies of a sheet number from two files are listed once; the popover names each file.
  // Two labels at most, so the "+N" always fits the column on one line.
  const compact = compactSheetLabels(line.sheets);
  const sheets = summarizeSheets(compact, 2);
  const shortened = sheets.hidden > 0 || compact.length < line.sheets.length;
  const breakdown = sheetBreakdown(line);
  const tag = lineTag(line);
  const name = lineItemName(line);
  const basis = basisText(line.basis);
  const summary = basisSummary(line) ?? basis;
  const counted = line.unit === 'EA';
  // "Show on drawing" opens a menu of the line's sheets with their quantities.
  const tracedPerSheet = Boolean(projectId) && refsBySheet(line.item_refs).length > 1;
  const sheetsText = (
    <span className="num whitespace-nowrap">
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
          <span className="text-ink">{name}</span>
          {tag ? (
            <Badge outline className="num">
              {tag}
            </Badge>
          ) : null}
          {line.existing ? <Badge outline>Existing</Badge> : null}
          {line.subcategory && SUBCATEGORY_LABELS[line.subcategory] ? (
            <Badge outline>{SUBCATEGORY_LABELS[line.subcategory]}</Badge>
          ) : null}
          {line.needs_data ? (
            <Badge
              tone="warning"
              title="Not confirmed: the quantity needs this before you price it"
            >
              Needs data: {line.needs_data}
            </Badge>
          ) : null}
        </span>
        {basis ? (
          // Derived quantities (couplings, vertical riser pipe): how the number was worked out,
          // one short line. Mouse users get the full derivation on hover; keyboard users in the
          // sheets popover; screen readers read it here.
          <Tooltip content={basis} align="start">
            <p className="mt-0.5 w-fit max-w-80 truncate text-xs text-ink-subtle">
              {basis === summary ? (
                summary
              ) : (
                <>
                  <span aria-hidden="true">{summary}</span>
                  <span className="sr-only">{basis}</span>
                </>
              )}
            </p>
          </Tooltip>
        ) : null}
      </TD>
      <TD numeric className="whitespace-nowrap">
        {line.size_label || line.size2_label ? lineSize(line) : <Faint />}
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
      <TD muted className="whitespace-nowrap text-xs">
        {shortened || basis || (breakdown.length > 1 && !tracedPerSheet) ? (
          // Something here isn't shown elsewhere in the row (hidden sheets, the derivation):
          // a button with the full list.
          <SheetsPopover line={line} name={name} breakdown={breakdown} basis={basis}>
            {sheetsText}
          </SheetsPopover>
        ) : breakdown.length > 1 ? (
          // Every sheet is listed; the quantity per sheet is in "Show on drawing"'s menu for
          // keyboard users, and on hover here.
          <Tooltip content={<BreakdownList line={line} breakdown={breakdown} />}>
            {sheetsText}
          </Tooltip>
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

/** The per-sheet quantities as a compact list (the sheets cell's hover tooltip). */
function BreakdownList({ line, breakdown }: { line: TakeoffLine; breakdown: [string, number][] }) {
  return (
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
  );
}

/**
 * The sheets cell as a button: a popover with the line's quantity per sheet (or every sheet it
 * comes from) and, for derived lines, how the number was worked out.
 */
function SheetsPopover({
  line,
  name,
  breakdown,
  basis,
  children,
}: {
  line: TakeoffLine;
  name: string;
  breakdown: [string, number][];
  basis: string | null;
  children: ReactNode;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="focus-ring -mx-1 rounded-sm px-1 text-left transition-colors duration-fast hover:text-ink hover:underline hover:decoration-line-strong hover:underline-offset-2"
        >
          {/* The full description, so each line's button has its own name in a screen
              reader's list ("Sheets for 2" Coupling (Plastic) — Sanitary / Waste: P1.1"). */}
          <span className="sr-only">Sheets for {line.description}: </span>
          {children}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0" aria-label={`${line.description} by sheet`}>
        <div className="flex max-h-80 flex-col gap-3 overflow-y-auto p-3 text-sm">
          <p className="font-medium text-ink">{name} by sheet</p>
          {breakdown.length > 0 ? (
            <dl className="flex flex-col gap-0.5">
              {breakdown.map(([sheet, qty]) => (
                <div key={sheet} className="flex items-baseline justify-between gap-6">
                  <dt className="text-ink">{sheet}</dt>
                  <dd className="num text-ink-muted">
                    {formatQty(qty, line.unit)} {line.unit}
                  </dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="text-ink-muted">{line.sheets.join(', ')}</p>
          )}
          {basis ? (
            <section className="flex flex-col gap-1 border-t border-line pt-3">
              <h4 className="text-xs font-medium text-ink-subtle">How this was worked out</h4>
              <p className="text-ink-muted">{basis}</p>
            </section>
          ) : null}
        </div>
      </PopoverContent>
    </Popover>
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
  // Category totals in whole feet, like the project header and the KPIs ("Measured pipe 1,169");
  // system subtotals keep the lines' one decimal.
  const qty = (value: number) =>
    strong && subtotal.unit === 'LF' ? formatInteger(value) : formatQty(value, subtotal.unit);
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
        {qty(subtotal.quantity)}
      </TD>
      <TD className={cn(cell, 'text-xs font-normal text-ink-muted')}>{subtotal.unit ?? ''}</TD>
      <TD numeric className={cell}>
        {subtotal.quantityWithWaste !== subtotal.quantity ? qty(subtotal.quantityWithWaste) : ''}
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
