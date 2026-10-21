import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface EmptyStateProps {
  /** Lucide icon element. */
  icon?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  /** Primary next step (usually one Button). */
  action?: ReactNode;
  /** Secondary actions or a help link. */
  secondaryAction?: ReactNode;
  /** Tighter spacing for panels and table bodies. */
  compact?: boolean;
  className?: string;
}

/** Empty or zero-result state: say what's missing and offer the next step. */
export function EmptyState({
  icon,
  title,
  description,
  action,
  secondaryAction,
  compact = false,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center text-center',
        compact ? 'gap-2 px-4 py-8' : 'gap-3 px-6 py-16',
        className,
      )}
    >
      {icon ? (
        <div
          className={cn(
            'flex items-center justify-center rounded-md border border-line bg-surface text-ink-subtle',
            compact ? 'size-9 [&_svg]:size-4' : 'size-11 [&_svg]:size-5',
          )}
          aria-hidden="true"
        >
          {icon}
        </div>
      ) : null}
      <div className="flex max-w-sm flex-col gap-1">
        <h3 className={cn('font-semibold text-ink', compact ? 'text-base' : 'text-lg')}>{title}</h3>
        {description ? <p className="text-sm text-ink-muted">{description}</p> : null}
      </div>
      {action || secondaryAction ? (
        <div className="mt-1 flex items-center gap-2">
          {action}
          {secondaryAction}
        </div>
      ) : null}
    </div>
  );
}
