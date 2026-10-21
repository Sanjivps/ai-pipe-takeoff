import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';

/** Standard page width and gutters. */
export function PageContainer({
  className,
  wide = false,
  ...rest
}: HTMLAttributes<HTMLDivElement> & { wide?: boolean }) {
  return (
    <div
      className={cn(
        'mx-auto w-full px-4 py-6 sm:px-6',
        wide ? 'max-w-[1600px]' : 'max-w-screen-xl',
        className,
      )}
      {...rest}
    />
  );
}

export interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  /** Right-aligned actions; put the primary action last. */
  actions?: ReactNode;
  /** Small line under the title (e.g. client, updated date). */
  meta?: ReactNode;
  className?: string;
}

/** Page title row. One `h1` per page. */
export function PageHeader({ title, description, actions, meta, className }: PageHeaderProps) {
  return (
    <div className={cn('flex flex-wrap items-start justify-between gap-x-6 gap-y-3', className)}>
      <div className="min-w-0">
        <h1 className="truncate text-3xl font-semibold text-ink">{title}</h1>
        {meta ? (
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-ink-muted">
            {meta}
          </div>
        ) : null}
        {description ? (
          <p className="mt-1 max-w-2xl text-sm text-ink-muted">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
