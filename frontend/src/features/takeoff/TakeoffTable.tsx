/**
 * The material takeoff as an estimator reads it: grouped by category (pipe, fittings,
 * fixtures, hangers) and system, with a subtotal per system and a total per category.
 * Numbers are right-aligned tabular figures. Price columns appear only when priced.
 */
import { Fragment } from 'react';

import type { TakeoffLine } from '@/api/types';
import { Badge, ColorDot, Table, TBody, TD, TH, THead, Tooltip, TR } from '@/components/ui';
import { cn } from '@/lib/cn';
import { EMPTY, formatCurrency, formatInteger } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { ShowOnDrawing } from './ShowOnDrawing';
import {
  formatQty,
  lineDescription,
  lineSize,
  lineTag,
  sheetBreakdown,
  compactSheetLabels,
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
  const columns = priced ? 10 : 8;

  return (
    <div className="rounded-md border border-line bg-surface print:border-0">
      <Table dense>
        <THead className="top-12 print:static">
          <TR>
            <TH className="rounded-tl-md">Description</TH>
            <TH width={96}>Size</TH>
            <TH>Material</TH>
            <TH numeric width={96}>
              Qty
            </TH>
            <TH width={56}>Unit</TH>
            <TH numeric width={104}>
              With waste
            </TH>
            <TH numeric width={72}>
              Sticks
            </TH>
            <TH width={148} className={priced ? undefined : 'rounded-tr-md'}>
              Sheets
            </TH>
            {priced ? (
              <>
                <TH numeric width={96}>
                  Unit cost
                </TH>
                <TH numeric width={120} className="rounded-tr-md">
                  Extended
                </TH>
              </>
            ) : null}
          </TR>
        </THead>
        {groups.map((group, index) => (
          <TBody key={group.category}>
            <tr>
              <th
                scope="rowgroup"
                colSpan={columns}
                className={cn(
                  'h-9 border-b border-line bg-muted px-2 text-left text-sm font-semibold text-ink',
                  index > 0 && 'border-t',
                )}
              >
                {group.label}
                <span className="num ml-2 text-xs font-normal text-ink-subtle">
                  {group.subtotal.lineCount} {group.subtotal.lineCount === 1 ? 'line' : 'lines'}
                </span>
              </th>
            </tr>
            {group.systems.map((system) => (
              <Fragment key={system.key}>
                {group.bySystem ? (
                  <tr>
                    <th
                      scope="rowgroup"
                      colSpan={columns}
                      className="h-8 border-b border-line bg-surface px-2 pt-1 text-left text-sm font-medium text-ink"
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
        ))}
      </Table>
    </div>
  );
}

/** Counted items (EA) carry no waste; their "with waste" cell stays empty. */
const hasWaste = (line: TakeoffLine) =>
  line.waste_pct > 0 || line.quantity_with_waste !== line.quantity;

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
  const sheetsText = (
    <span className="num" tabIndex={breakdown.length > 0 || shortened ? 0 : undefined}>
      {sheets.text}
      {sheets.hidden > 0 ? <span className="text-ink-subtle"> +{sheets.hidden}</span> : null}
    </span>
  );
  return (
    <TR className="hover:[&>td]:bg-subtle">
      <TD className={cn(indent && 'group-data-[dense]/table:pl-7')}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2">
            {lineDescription(line)}
            {tag ? (
              <span className="num rounded border border-line px-1 text-xs text-ink-muted">
                {tag}
              </span>
            ) : null}
            {line.existing ? (
              <Badge tone="warning" outline>
                Existing
              </Badge>
            ) : null}
          </span>

          {projectId ? (
            <span className="-my-1 shrink-0">
              <ShowOnDrawing projectId={projectId} line={line} label={line.description} />
            </span>
          ) : null}
        </div>
        {line.basis ? (
          // Derived quantities (couplings, vertical riser pipe): how the number was worked out.
          <p className="mt-0.5 text-xs text-ink-subtle">{line.basis}</p>
        ) : null}
      </TD>
      <TD className="num whitespace-nowrap">{lineSize(line)}</TD>
      <TD muted>{line.material ?? <span className="text-ink-faint">{EMPTY}</span>}</TD>
      <TD numeric>{formatQty(line.quantity, line.unit)}</TD>
      <TD muted>{line.unit}</TD>
      <TD numeric className="font-medium">
        {hasWaste(line) ? (
          formatQty(line.quantity_with_waste, line.unit)
        ) : (
          <span className="font-normal text-ink-faint">{EMPTY}</span>
        )}
      </TD>
      <TD numeric>
        {line.sticks != null ? (
          formatInteger(line.sticks)
        ) : (
          <span className="text-ink-faint">{EMPTY}</span>
        )}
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
  const cell = cn(strong ? 'bg-subtle font-semibold' : 'font-medium text-ink-muted');
  return (
    <TR>
      <TD colSpan={3} className={cn(cell, !strong && 'group-data-[dense]/table:pl-7')}>
        {label}
      </TD>
      <TD numeric className={cell}>
        {formatQty(subtotal.quantity, subtotal.unit)}
      </TD>
      <TD className={cn(cell, 'text-ink-muted')}>{subtotal.unit ?? ''}</TD>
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
    </TR>
  );
}
