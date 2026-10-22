import type { HTMLAttributes, ReactNode, Ref } from 'react';

import { cn } from '@/lib/cn';

/**
 * Standard page width and gutters: content up to 1280px (`wide`: 1600px) with 24px gutters,
 * 32px from 1280px up. Pages that need the full width (the viewer) don't use it.
 */
export function PageContainer({
  className,
  wide = false,
  ...rest
}: HTMLAttributes<HTMLDivElement> & { wide?: boolean }) {
  return (
    <div
      className={cn(
        'mx-auto w-full px-4 py-6 sm:px-6 xl:px-8',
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
  /** Right-aligned actions; one primary at most, put it last. */
  actions?: ReactNode;
  /** Small line under the title (e.g. client, updated date). Separate items with `MetaDot`. */
  meta?: ReactNode;
  /** Status next to the title (a `StatusBadge`). */
  status?: ReactNode;
  className?: string;
}

/**
 * Page title row (DESIGN_SYSTEM.md, Page header): 24px title, optional status, a muted meta
 * line, and the page's actions on the right. One `h1` per page.
 */
export function PageHeader({
  title,
  description,
  actions,
  meta,
  status,
  className,
}: PageHeaderProps) {
  return (
    <div className={cn('flex flex-wrap items-start justify-between gap-x-6 gap-y-3', className)}>
      <div className="min-w-0">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="truncate text-3xl font-semibold text-ink">{title}</h1>
          {status ? <span className="shrink-0">{status}</span> : null}
        </div>
        {meta ? (
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-muted">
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

/** Separator between items of a meta line: "Acme Mechanical · Updated 3 min ago". */
export function MetaDot() {
  return (
    <span aria-hidden="true" className="text-ink-faint">
      ·
    </span>
  );
}

export interface SectionHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  /** Heading level (default h2). */
  as?: 'h2' | 'h3';
  /**
   * Makes the heading a focus target (`tabIndex={-1}`, ring only for keyboard focus), e.g. for
   * `useFocusWhenReady` after an upload replaces the dropzone.
   */
  headingRef?: Ref<HTMLHeadingElement>;
  className?: string;
}

/**
 * Header for a tab or a section inside a page: 18px title, one-line description, actions on
 * the same row. Every project tab starts with one.
 */
export function SectionHeader({
  title,
  description,
  actions,
  as: Heading = 'h2',
  headingRef,
  className,
}: SectionHeaderProps) {
  return (
    <div className={cn('flex flex-wrap items-end justify-between gap-x-6 gap-y-3', className)}>
      <div className="min-w-0">
        <Heading
          ref={headingRef}
          tabIndex={headingRef ? -1 : undefined}
          className={cn(
            'text-xl font-semibold text-ink',
            headingRef && 'focus-ring -mx-1 rounded-sm px-1',
          )}
        >
          {title}
        </Heading>
        {description ? (
          <p className="mt-0.5 max-w-2xl text-sm text-ink-muted">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
