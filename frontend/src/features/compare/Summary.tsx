/**
 * The comparison at a glance: lines within tolerance as the headline (a line is one
 * size/system/category total on both sides; "row" is kept for spreadsheet rows), then pipe, fittings,
 * valves and fixtures as takeoff vs manual (two bars and the difference), and pipe per system.
 */
import { Badge, ProgressBar } from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatInteger, pluralize } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { RowStatusBadge } from './ComparisonTable';
import {
  differenceTone,
  formatAmount,
  formatPct,
  leftOutText,
  toleranceSummary,
  totalDifferenceText,
} from './compareModel';
import type { Comparison, ComparisonTotal } from './types';

export function ComparisonSummary({ comparison }: { comparison: Comparison }) {
  const rows = comparison.rows.length;
  const matched = comparison.status_counts.match ?? 0;
  return (
    <section
      aria-label="Comparison summary"
      className="grid overflow-hidden rounded-md border border-line bg-surface lg:grid-cols-[minmax(220px,1fr)_minmax(0,3fr)]"
    >
      <div className="flex flex-col justify-center gap-2 border-b border-line p-4 lg:border-b-0 lg:border-r">
        <p className="text-xs font-medium text-ink-muted">Lines within tolerance</p>
        <p className="num text-2xl font-semibold text-ink">
          {formatInteger(matched)}
          <span className="text-base font-medium text-ink-subtle"> of {formatInteger(rows)}</span>
        </p>
        <ProgressBar
          value={rows > 0 ? matched / rows : 0}
          label="Lines within tolerance"
          size="sm"
          tone="success"
        />
        <p className="num text-xs text-ink-subtle">
          {comparison.pipe_agreement_pct !== null
            ? `${formatAmount(comparison.pipe_agreement_pct, 'LF')}% of pipe length agrees`
            : toleranceSummary(comparison.settings)}
        </p>
      </div>
      <dl
        aria-label="Takeoff compared with the manual takeoff"
        className="grid grid-cols-2 divide-line md:grid-cols-4 md:divide-x [&>div]:border-line max-md:[&>div:nth-child(-n+2)]:border-b"
      >
        {comparison.categories.map((t) => (
          <TotalTile key={t.key} total={t} leftOut={leftOutText(comparison, t.key)} />
        ))}
      </dl>
    </section>
  );
}

function TotalTile({ total, leftOut }: { total: ComparisonTotal; leftOut?: string | null }) {
  const max = Math.max(total.ours, total.theirs, 1e-9);
  // Totals can agree while lines don't (a size or system swapped): then the tile names the
  // differences, not "Match".
  const differing = Math.max(0, total.rows - total.rows_matched);
  const hiddenDifferences = total.status === 'match' && differing > 0;
  const difference = totalDifferenceText(total);
  const pct = formatPct(total.difference_pct);
  return (
    <div className="flex min-w-0 flex-col gap-2 p-4">
      <dt className="flex items-center justify-between gap-2 text-xs font-medium text-ink-muted">
        {total.label}
        {hiddenDifferences ? (
          <Badge tone="warning" dot>
            {pluralize(differing, 'difference')}
            <span className="sr-only">: the total is within tolerance, but some lines are not</span>
          </Badge>
        ) : (
          <RowStatusBadge status={total.status} />
        )}
      </dt>
      <dd className="flex flex-col gap-2">
        <span className="num flex items-baseline gap-1 text-2xl font-semibold text-ink">
          {/* The headline is a whole number (KPI); the figures by the bars keep the unit's precision. */}
          {formatAmount(total.ours, 'EA')}
          <span className="text-sm font-medium text-ink-subtle">{total.unit}</span>
          <span
            className={cn('ml-auto text-sm', differenceTone(total.status))}
            title={difference !== pct ? `${pct} against the manual takeoff` : undefined}
          >
            {difference}
            {difference !== pct && total.difference_pct !== null ? (
              <span className="sr-only"> ({pct})</span>
            ) : null}
          </span>
        </span>
        <span className="grid grid-cols-[56px_1fr_auto] items-center gap-x-2 gap-y-1 text-xs">
          <span className="text-ink-subtle">Takeoff</span>
          <Bar fraction={total.ours / max} className="bg-ink-muted" />
          <span className="num text-right text-ink-muted">
            {formatAmount(total.ours, total.unit)}
          </span>
          <span className="text-ink-subtle">Manual</span>
          <Bar fraction={total.theirs / max} className="bg-ink-faint" />
          <span className="num text-right text-ink-muted">
            {formatAmount(total.theirs, total.unit)}
          </span>
        </span>
        <span className="num text-xs text-ink-subtle">
          {formatInteger(total.rows_matched)} of {formatInteger(total.rows)}{' '}
          {total.rows === 1 ? 'line matches' : 'lines match'}
        </span>
        {leftOut ? <span className="num text-xs text-ink-muted">{leftOut}</span> : null}
      </dd>
    </div>
  );
}

function Bar({ fraction, className }: { fraction: number; className: string }) {
  return (
    <span className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
      <span
        className={cn(
          'block h-full rounded-full transition-[width] duration-slow ease-out',
          className,
        )}
        style={{ width: `${Math.max(fraction > 0 ? 2 : 0, Math.min(1, fraction) * 100)}%` }}
      />
    </span>
  );
}

/** Pipe LF per system, takeoff vs manual, with the difference. Full names, two columns. */
export function SystemStrip({ totals }: { totals: ComparisonTotal[] }) {
  const vocab = useVocabulary();
  const header = (
    <div className="grid grid-cols-[minmax(0,1fr)_80px_80px_72px] gap-3 border-b border-line px-2 pb-1.5 text-xs font-medium text-ink-muted">
      <span>System</span>
      <span className="text-right">Takeoff</span>
      <span className="text-right">Manual</span>
      <span className="text-right">Difference</span>
    </div>
  );
  return (
    <section aria-labelledby="pipe-by-system" className="rounded-md border border-line bg-surface">
      <div className="flex items-baseline justify-between gap-3 border-b border-line px-4 py-3">
        <h3 id="pipe-by-system" className="text-base font-semibold text-ink">
          Pipe by system
        </h3>
        <p className="text-xs text-ink-subtle">Linear feet</p>
      </div>
      <div className="grid gap-x-8 px-2 py-3 md:grid-cols-2 md:px-4">
        <div className="hidden md:block">{header}</div>
        <div className="hidden md:block">{header}</div>
        <div className="md:hidden">{header}</div>
        {totals.map((t) => (
          <div
            key={t.key}
            className="grid grid-cols-[minmax(0,1fr)_80px_80px_72px] items-center gap-3 rounded px-2 py-1.5 text-sm hover:bg-subtle"
          >
            <span className="flex min-w-0 items-center gap-2">
              <span
                aria-hidden="true"
                className="size-2.5 shrink-0 rounded-full"
                style={{ backgroundColor: vocab.systemColor(t.key) }}
              />
              <span className="text-ink">{t.label}</span>
            </span>
            <span className="num text-right text-ink">{formatAmount(t.ours, t.unit)}</span>
            <span className="num text-right text-ink-muted">{formatAmount(t.theirs, t.unit)}</span>
            <span className={cn('num text-right', differenceTone(t.status))}>
              {formatPct(t.difference_pct)}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
