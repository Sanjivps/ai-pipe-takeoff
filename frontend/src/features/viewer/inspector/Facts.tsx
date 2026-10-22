/**
 * A label / value list for the inspector: read-only facts (length, material) and, for a
 * view-only account, the values an editor would change (shown as text, not disabled
 * controls, which look broken).
 */
import type { ReactNode } from 'react';

import { Measure } from '@/components/ui';
import { cn } from '@/lib/cn';

export interface Fact {
  label: string;
  value: ReactNode;
  /** Right-aligned tabular figures (lengths, sizes, counts). */
  numeric?: boolean;
  /** Emphasize the value (the item's main figure). */
  strong?: boolean;
  title?: string;
}

export function Facts({
  facts,
  className,
}: {
  facts: readonly (Fact | null | false)[];
  className?: string;
}) {
  const rows = facts.filter((f): f is Fact => Boolean(f));
  if (rows.length === 0) return null;
  return (
    <dl className={cn('grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm', className)}>
      {rows.map((f) => (
        <div key={f.label} className="contents">
          <dt className="text-ink-subtle">{f.label}</dt>
          <dd
            className={cn(
              'min-w-0 text-right text-ink',
              f.numeric && 'num',
              f.strong && 'font-medium',
            )}
            title={f.title}
          >
            {f.numeric ? <Measure>{f.value}</Measure> : f.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
