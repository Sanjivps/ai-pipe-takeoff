import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react';
import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

/**
 * Table primitives for dense data (sheets list, takeoff lines).
 * - Wrap in `TableContainer` for scrolling; `THead` is sticky inside it.
 * - `numeric` cells are right-aligned with tabular figures.
 * - `TBody zebra` stripes rows; `TR selected` / `interactive` for selectable rows.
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
}: HTMLAttributes<HTMLTableSectionElement> & { zebra?: boolean }) {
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
      className={cn(
        interactive && 'cursor-pointer [&>td]:transition-colors hover:[&>td]:bg-subtle',
        selected && '[&>td]:!bg-accent-subtle',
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
  const content: ReactNode = onSort ? (
    <button
      type="button"
      onClick={onSort}
      className={cn(
        'focus-ring -mx-1 inline-flex items-center gap-1 rounded px-1 hover:text-ink',
        a === 'right' && 'flex-row-reverse',
      )}
    >
      {children}
      {sort === 'asc' ? (
        <ArrowUp className="size-3.5" aria-hidden="true" />
      ) : sort === 'desc' ? (
        <ArrowDown className="size-3.5" aria-hidden="true" />
      ) : (
        <ChevronsUpDown className="size-3.5 opacity-40" aria-hidden="true" />
      )}
    </button>
  ) : (
    children
  );
  return (
    <th
      scope="col"
      aria-sort={
        sort === 'asc' ? 'ascending' : sort === 'desc' ? 'descending' : onSort ? 'none' : undefined
      }
      className={cn(
        'h-9 whitespace-nowrap border-b border-line px-3 text-xs font-medium text-ink-muted',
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
  ...rest
}: TDProps) {
  return (
    <td
      className={cn(
        'h-10 border-b border-line bg-surface px-3 align-middle text-ink',
        'group-data-[dense]/table:h-8 group-data-[dense]/table:px-2',
        alignClass[align ?? (numeric ? 'right' : 'left')],
        numeric && 'num whitespace-nowrap',
        muted && 'text-ink-muted',
        truncate && 'max-w-0 truncate',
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
