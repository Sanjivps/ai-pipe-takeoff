import { ArrowDown, ArrowUp, ChevronsUpDown, X } from 'lucide-react';
import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

import { Measure } from './Measure';
import { Skeleton } from './Skeleton';

/**
 * Table primitives for dense data (DESIGN_SYSTEM.md, Tables).
 * - Wrap in `TableContainer` for scrolling; `THead` is sticky inside it.
 * - Rows are 40px (`dense`: 32px) with hairline dividers; no zebra striping by default.
 * - `numeric` cells are right-aligned with tabular figures (hyphens in `12'-8"` and `1-1/2"`
 *   stay proportional, see `Measure`). Units go in the header.
 * - `TR interactive` for clickable rows (hover tint), `selected` for selection (tint plus a
 *   2px accent edge), `RowActions` for the trailing actions shown on hover or focus.
 */
export function TableContainer({
  className,
  maxHeight,
  ...rest
}: HTMLAttributes<HTMLDivElement> & { maxHeight?: number | string }) {
  return (
    <div
      className={cn(
        'relative w-full overflow-auto rounded-md border border-line bg-surface',
        className,
      )}
      style={maxHeight !== undefined ? { maxHeight } : undefined}
      {...rest}
    />
  );
}

export function Table({
  className,
  dense = false,
  ...rest
}: HTMLAttributes<HTMLTableElement> & { dense?: boolean }) {
  return (
    <table
      data-dense={dense || undefined}
      className={cn('group/table w-full border-separate border-spacing-0 text-sm', className)}
      {...rest}
    />
  );
}

export function THead({
  className,
  sticky = true,
  ...rest
}: HTMLAttributes<HTMLTableSectionElement> & { sticky?: boolean }) {
  return (
    <thead className={cn(sticky && 'sticky top-0 z-10', '[&_th]:bg-subtle', className)} {...rest} />
  );
}

export function TBody({
  className,
  zebra = false,
  ...rest
}: HTMLAttributes<HTMLTableSectionElement> & {
  /** Stripes even rows. Off by default: hairlines carry the rows, and zebra fights hover/selection. */
  zebra?: boolean;
}) {
  return (
    <tbody
      className={cn(
        '[&>tr:last-child>td]:border-b-0',
        zebra && '[&>tr:nth-child(even)>td]:bg-subtle',
        className,
      )}
      {...rest}
    />
  );
}

export function TFoot({ className, ...rest }: HTMLAttributes<HTMLTableSectionElement>) {
  return (
    <tfoot
      className={cn(
        '[&_td]:border-b-0 [&_td]:border-t [&_td]:border-line-strong [&_td]:bg-subtle [&_td]:font-semibold',
        className,
      )}
      {...rest}
    />
  );
}

export interface TRProps extends HTMLAttributes<HTMLTableRowElement> {
  selected?: boolean;
  /** Hover affordance for clickable rows. */
  interactive?: boolean;
}

export function TR({ className, selected = false, interactive = false, ...rest }: TRProps) {
  return (
    <tr
      aria-selected={selected || undefined}
      data-selected={selected || undefined}
      className={cn(
        'group/row',
        // Keyboard focus on a row (J/K or arrow navigation): inset accent outline.
        'focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring/60',
        interactive && 'cursor-pointer [&:hover>td]:bg-subtle',
        selected &&
          '[&>td:first-child]:shadow-[inset_2px_0_0_rgb(var(--accent))] [&>td]:!bg-accent-subtle',
        className,
      )}
      {...rest}
    />
  );
}

type Align = 'left' | 'center' | 'right';
const alignClass: Record<Align, string> = {
  left: 'text-left',
  center: 'text-center',
  right: 'text-right',
};

export type SortDirection = 'asc' | 'desc' | false;

export interface THProps extends ThHTMLAttributes<HTMLTableCellElement> {
  align?: Align;
  /** Right-aligned with tabular figures. */
  numeric?: boolean;
  /** Current sort of this column; set with `onSort` to make the header a button. */
  sort?: SortDirection;
  onSort?: () => void;
  width?: number | string;
}

export function TH({
  className,
  align,
  numeric = false,
  sort,
  onSort,
  width,
  children,
  style,
  ...rest
}: THProps) {
  const a = align ?? (numeric ? 'right' : 'left');
  const sortIcon =
    sort === 'asc' ? (
      <ArrowUp className="size-3.5 shrink-0 text-ink" aria-hidden="true" />
    ) : sort === 'desc' ? (
      <ArrowDown className="size-3.5 shrink-0 text-ink" aria-hidden="true" />
    ) : (
      <ChevronsUpDown
        className="size-3.5 shrink-0 opacity-0 transition-opacity duration-fast group-hover/th:opacity-50 group-focus-visible/th:opacity-50"
        aria-hidden="true"
      />
    );
  // Sortable and plain headers share one inline-flex box, so labels sit on one baseline.
  const content: ReactNode = onSort ? (
    <button
      type="button"
      onClick={onSort}
      className={cn(
        'group/th focus-ring -mx-1 inline-flex h-6 max-w-full items-center gap-1 rounded-sm px-1 align-middle transition-colors duration-fast hover:text-ink',
        sort && 'text-ink',
        // The icon sits on the side away from the column's alignment edge.
        a === 'right' && 'flex-row-reverse',
      )}
    >
      <span className="truncate">{children}</span>
      {sortIcon}
    </button>
  ) : (
    <span className="inline-flex h-6 max-w-full items-center align-middle">{children}</span>
  );
  return (
    <th
      scope="col"
      aria-sort={
        sort === 'asc' ? 'ascending' : sort === 'desc' ? 'descending' : onSort ? 'none' : undefined
      }
      className={cn(
        'h-9 whitespace-nowrap border-b border-line px-3 align-middle text-xs font-medium text-ink-muted',
        'group-data-[dense]/table:h-8 group-data-[dense]/table:px-2',
        alignClass[a],
        numeric && 'num',
        className,
      )}
      style={width !== undefined ? { width, ...style } : style}
      {...rest}
    >
      {content}
    </th>
  );
}

export interface TDProps extends TdHTMLAttributes<HTMLTableCellElement> {
  align?: Align;
  numeric?: boolean;
  /** Secondary text color. */
  muted?: boolean;
  /** Single line with ellipsis (give the column a width). */
  truncate?: boolean;
}

export function TD({
  className,
  align,
  numeric = false,
  muted = false,
  truncate = false,
  children,
  ...rest
}: TDProps) {
  return (
    <td
      className={cn(
        'h-10 border-b border-line bg-surface px-3 align-middle text-ink transition-colors duration-fast',
        'group-data-[dense]/table:h-8 group-data-[dense]/table:px-2',
        alignClass[align ?? (numeric ? 'right' : 'left')],
        numeric && 'num whitespace-nowrap',
        muted && 'text-ink-muted',
        truncate && 'max-w-0 truncate',
        className,
      )}
      {...rest}
    >
      {/* Feet-inches and fractional sizes keep proportional hyphens (`Measure`). */}
      {numeric ? <Measure>{children}</Measure> : children}
    </td>
  );
}

/**
 * Trailing row actions (a `…` menu, "Show on drawing"): always in the DOM for keyboard and
 * screen readers, visible on row hover, focus or while a menu is open, always on touch.
 */
export function RowActions({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        'flex items-center justify-end gap-1 opacity-0 transition-opacity duration-fast',
        'group-hover/row:opacity-100 group-focus-within/row:opacity-100 group-data-[selected]/row:opacity-100',
        'has-[[data-state=open]]:opacity-100 [@media(hover:none)]:opacity-100',
        className,
      )}
      {...rest}
    />
  );
}

/** Full-width row for "no results" / loading inside a table body. */
export function TableEmptyRow({ colSpan, children }: { colSpan: number; children: ReactNode }) {
  return (
    <tr>
      <td colSpan={colSpan} className="bg-surface px-3 py-10 text-center text-sm text-ink-muted">
        {children}
      </td>
    </tr>
  );
}

/** Placeholder rows shaped like the real ones while a table loads. */
export function TableSkeletonRows({
  rows = 5,
  columns,
  numericColumns = [],
}: {
  rows?: number;
  columns: number;
  /** Indexes of right-aligned columns. */
  numericColumns?: number[];
}) {
  const widths = ['w-3/5', 'w-2/5', 'w-1/2', 'w-1/3', 'w-2/3'];
  return (
    <>
      {Array.from({ length: rows }, (_, r) => (
        <tr key={r} aria-hidden="true">
          {Array.from({ length: columns }, (_, c) => (
            <td
              key={c}
              className="h-10 border-b border-line bg-surface px-3 group-data-[dense]/table:h-8 group-data-[dense]/table:px-2"
            >
              <Skeleton
                className={cn(
                  'h-3.5',
                  numericColumns.includes(c) ? 'ml-auto w-12' : widths[(r + c) % widths.length],
                )}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

/**
 * Contextual bar for a batch selection: "3 selected · actions · Clear". Replaces the filter
 * bar while anything is selected.
 */
export function SelectionBar({
  count,
  noun = 'selected',
  onClear,
  children,
  className,
}: {
  count: number;
  /** Text after the count, e.g. "items selected". */
  noun?: string;
  onClear: () => void;
  /** Action buttons (size sm). */
  children?: ReactNode;
  className?: string;
}) {
  if (count <= 0) return null;
  return (
    <div
      role="region"
      aria-label="Selection"
      className={cn(
        'flex h-10 items-center gap-3 rounded-md border border-accent-muted bg-accent-subtle px-3 text-sm',
        'duration-fast animate-in fade-in-0 slide-in-from-top-0.5',
        className,
      )}
    >
      <span className="num font-medium text-accent-fg">
        {count} {noun}
      </span>
      <span aria-hidden="true" className="h-4 w-px bg-accent-muted" />
      <div className="flex min-w-0 flex-1 items-center gap-1.5">{children}</div>
      <button
        type="button"
        onClick={onClear}
        className="focus-ring inline-flex h-7 items-center gap-1 rounded px-2 text-sm font-medium text-accent-fg hover:bg-accent/10"
      >
        <X className="size-3.5" aria-hidden="true" />
        Clear
      </button>
    </div>
  );
}
