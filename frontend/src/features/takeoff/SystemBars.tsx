/**
 * Measured pipe per system as horizontal bars in the systems' drawing colors. Each row is a
 * toggle that narrows the takeoff table to that system (exports are not affected).
 */
import { ColorDot } from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatNumber } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { systemBars } from './takeoffModel';

export function SystemBars({
  bySystem,
  selected,
  onSelect,
}: {
  bySystem: Record<string, number>;
  /** System the table is narrowed to, or null. */
  selected: string | null;
  onSelect: (system: string | null) => void;
}) {
  const vocab = useVocabulary();
  const bars = systemBars(bySystem);
  if (bars.length === 0) return null;
  const total = bars.reduce((sum, b) => sum + b.feet, 0);
  return (
    <section
      aria-labelledby="lf-by-system"
      className="flex flex-col rounded-md border border-line bg-surface"
    >
      <div className="flex items-baseline justify-between gap-3 border-b border-line px-4 py-3">
        <h3 id="lf-by-system" className="text-base font-semibold text-ink">
          Measured pipe by system
        </h3>
        <p className="text-xs text-ink-subtle print:hidden">Select a system to filter the table</p>
      </div>
      <ul className="flex flex-col gap-0.5 p-2">
        {bars.map((bar) => {
          const active = selected === bar.code;
          const dimmed = selected !== null && !active;
          const name = vocab.systemName(bar.code);
          const share = total > 0 ? (bar.feet / total) * 100 : 0;
          return (
            <li key={bar.code}>
              <button
                type="button"
                aria-pressed={active}
                title={`${name}: ${formatNumber(bar.feet, { digits: 1, minDigits: 1 })} LF, ${formatNumber(share, { digits: 0 })}% of measured pipe`}
                onClick={() => onSelect(active ? null : bar.code)}
                className={cn(
                  'focus-ring grid w-full grid-cols-[minmax(132px,176px)_1fr_72px] items-center gap-3 rounded px-2 py-1.5 text-left text-sm',
                  'transition-[background-color,opacity] duration-fast',
                  active ? 'bg-accent-subtle' : 'hover:bg-subtle',
                  dimmed && 'opacity-50 hover:opacity-100',
                )}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <ColorDot color={vocab.systemColor(bar.code)} size="md" />
                  <span className={cn('truncate', active ? 'font-medium text-ink' : 'text-ink')}>
                    {name}
                  </span>
                </span>
                {/* Keeps its colors under forced colors: the bar is the chart (fills meet 3:1). */}
                <span
                  className="h-2 overflow-hidden rounded-full bg-muted forced-color-adjust-none"
                  aria-hidden="true"
                >
                  <span
                    className="block h-full rounded-full transition-[width] duration-slow ease-out print:[print-color-adjust:exact]"
                    style={{
                      width: `${Math.max(2, bar.fraction * 100)}%`,
                      backgroundColor: vocab.systemColor(bar.code),
                    }}
                  />
                </span>
                <span className="num text-right text-ink-muted">
                  {formatNumber(bar.feet, { digits: 0 })}{' '}
                  <span className="text-xs text-ink-subtle">LF</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
