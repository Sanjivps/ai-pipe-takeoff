import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface EmptyStateProps {
  /** Lucide icon element (rendered at 20px, or 16px when compact). */
  icon?: ReactNode;
  /** What is missing, as a short phrase: "No drawings yet". */
  title: ReactNode;
  /** When or how data appears, under 14 words. */
  description?: ReactNode;
  /** The one next step, matching the title ("Add drawings"). Usually one Button. */
  action?: ReactNode;
  /** A secondary action or help link. */
  secondaryAction?: ReactNode;
  /** Tighter spacing for panels and table bodies (same as `variant="inline"`). */
  compact?: boolean;
  /**
   * `page`: a whole page or tab is empty (default).
   * `section`: one panel on a busy page, inside a dashed border so it doesn't dominate.
   * `inline`: inside a table body or a small panel.
   */
  variant?: 'page' | 'section' | 'inline';
  /**
   * Heading level of the title (default 3). Use 1 when the empty state *is* the page (a
   * not-found page, a project that no longer exists), so the page still has an h1; 2 for a
   * tab's own empty state under the project header. The look doesn't change.
   */
  headingLevel?: 1 | 2 | 3 | 4;
  className?: string;
}

/**
 * Empty or zero-result state: say what's missing and offer the next step. For filtered
 * results write "No sheets match these filters" and offer "Clear filters", never "create".
 */
export function EmptyState({
  icon,
  title,
  description,
  action,
  secondaryAction,
  compact = false,
  variant = compact ? 'inline' : 'page',
  headingLevel = 3,
  className,
}: EmptyStateProps) {
  const small = variant !== 'page';
  const Heading = `h${headingLevel}` as const;
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center text-center duration-base animate-in fade-in-0',
        variant === 'page' && 'gap-3 px-6 py-16',
        variant === 'section' &&
          'gap-2 rounded-md border border-dashed border-line-strong bg-surface px-6 py-10',
        variant === 'inline' && 'gap-2 px-4 py-8',
        className,
      )}
    >
      {icon ? (
        <div
          className={cn(
            'flex items-center justify-center rounded-md border border-line bg-surface text-ink-subtle shadow-xs',
            small ? 'size-9 [&_svg]:size-4' : 'size-10 [&_svg]:size-5',
          )}
          aria-hidden="true"
        >
          {icon}
        </div>
      ) : null}
      <div className="flex max-w-sm flex-col gap-1">
        <Heading className={cn('font-semibold text-ink', small ? 'text-base' : 'text-lg')}>
          {title}
        </Heading>
        {description ? <p className="text-sm text-ink-muted">{description}</p> : null}
      </div>
      {action || secondaryAction ? (
        <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
          {action}
          {secondaryAction}
        </div>
      ) : null}
    </div>
  );
}
