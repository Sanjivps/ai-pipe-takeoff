import { Info } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';
import { useChangeKey, useCountUp } from '@/lib/motion';

import { Skeleton } from './Skeleton';
import { Tooltip } from './Tooltip';

export interface AnimatedNumberProps {
  value: number;
  /** Formats the in-between and final values (e.g. `formatInteger`). */
  format: (value: number) => string;
  className?: string;
}

/**
 * A total that counts to its new value (≤320 ms, ease-out) when it changes after an edit.
 * The first value renders as-is; nothing moves under reduced motion. The final text is always
 * exactly `format(value)`.
 */
export function AnimatedNumber({ value, format, className }: AnimatedNumberProps) {
  const shown = useCountUp(value);
  return <span className={cn('num', className)}>{format(shown === value ? value : shown)}</span>;
}

export interface StatTileProps {
  label: ReactNode;
  /**
   * Formatted value ("1,456"), or a number with `format` to count up on change. Only number
   * and string values flash or count up when they change; any other node renders as is.
   */
  value: ReactNode | number;
  format?: (value: number) => string;
  /** Unit after the value, smaller and muted: "LF", "EA". */
  unit?: ReactNode;
  /** One short line under the value: "+94 LF existing". */
  note?: ReactNode;
  /** Explains how the figure is counted (info icon with a tooltip next to the label). */
  info?: ReactNode;
  /** Status mark next to the label (a `StatusBadge`). */
  status?: ReactNode;
  loading?: boolean;
  /** Briefly highlight the value when it changes (default true). */
  flashOnChange?: boolean;
  size?: 'sm' | 'md';
  className?: string;
}

/**
 * Label-over-value figure (KPI tiles, the project header, inspector facts). Numbers use
 * tabular figures; the unit sits after the number in muted text.
 */
export function StatTile({
  label,
  value,
  format,
  unit,
  note,
  info,
  status,
  loading = false,
  flashOnChange = true,
  size = 'md',
  className,
}: StatTileProps) {
  // Flash and count-up key on primitives only: a JSX value is a new object every render.
  const primitive = typeof value === 'number' || typeof value === 'string' ? value : undefined;
  const changeKey = useChangeKey(primitive);
  const valueNode =
    typeof value === 'number' && format ? <AnimatedNumber value={value} format={format} /> : value;

  return (
    <div className={cn('flex min-w-0 flex-col gap-0.5', className)}>
      <dt className="flex items-center gap-1 text-xs font-medium text-ink-muted">
        <span className="truncate">{label}</span>
        {info ? (
          <Tooltip content={info}>
            <button
              type="button"
              aria-label="How this is counted"
              className="focus-ring -m-0.5 rounded-full p-0.5 text-ink-subtle transition-colors duration-fast hover:text-ink"
            >
              <Info className="size-3.5" aria-hidden="true" />
            </button>
          </Tooltip>
        ) : null}
        {status ? <span className="ml-1">{status}</span> : null}
      </dt>
      <dd className="flex min-w-0 flex-col">
        {loading ? (
          <Skeleton className={cn('my-1 w-20', size === 'sm' ? 'h-5' : 'h-6')} />
        ) : (
          <span
            key={changeKey}
            className={cn(
              'num -mx-1 inline-flex items-baseline gap-1 self-start rounded px-1 font-semibold text-ink',
              size === 'sm' ? 'text-lg' : 'text-2xl',
              flashOnChange && primitive !== undefined && changeKey > 0 && 'flash-change',
            )}
          >
            {valueNode}
            {/* A real space, so the text reads "1 of 2" / "1,456 LF" when copied or announced. */}
            {unit ? ' ' : null}
            {unit ? (
              <span
                className={cn('font-medium text-ink-subtle', size === 'sm' ? 'text-xs' : 'text-sm')}
              >
                {unit}
              </span>
            ) : null}
          </span>
        )}
        {note && !loading ? (
          <span className="num truncate text-xs text-ink-subtle">{note}</span>
        ) : null}
      </dd>
    </div>
  );
}

/** A row of `StatTile`s in one bordered strip with hairline dividers (a `<dl>`). */
export function StatGroup({
  children,
  className,
  'aria-label': ariaLabel,
}: {
  children: ReactNode;
  className?: string;
  'aria-label'?: string;
}) {
  return (
    <dl
      aria-label={ariaLabel}
      className={cn(
        'grid auto-cols-fr grid-flow-col divide-x divide-line rounded-md border border-line bg-surface',
        '[&>*]:px-4 [&>*]:py-3',
        className,
      )}
    >
      {children}
    </dl>
  );
}
