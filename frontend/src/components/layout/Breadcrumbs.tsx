import { ChevronRight } from 'lucide-react';
import { Link } from 'react-router-dom';

import { cn } from '@/lib/cn';

import { useCurrentBreadcrumbs, type Crumb } from './breadcrumbs-context';

/** Renders the trail set via `useBreadcrumbs` (or an explicit `items` list). */
export function Breadcrumbs({ items, className }: { items?: Crumb[]; className?: string }) {
  const current = useCurrentBreadcrumbs();
  const crumbs = items ?? current;
  // Keep the slot before the page sets its trail, so the top bar doesn't reflow.
  if (crumbs.length === 0) return <div aria-hidden="true" className={cn('min-w-0', className)} />;

  return (
    <nav aria-label="Breadcrumb" className={cn('min-w-0', className)}>
      <ol className="flex min-w-0 items-center gap-1 text-sm">
        {crumbs.map((crumb, i) => {
          const last = i === crumbs.length - 1;
          return (
            <li
              key={`${crumb.label}-${i}`}
              className={cn('flex min-w-0 items-center gap-1', !last && 'shrink-0')}
            >
              {i > 0 ? (
                <ChevronRight className="size-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
              ) : null}
              {crumb.to && !last ? (
                <Link
                  to={crumb.to}
                  className="focus-ring truncate rounded px-1 text-ink-muted hover:bg-muted hover:text-ink"
                >
                  {crumb.label}
                </Link>
              ) : (
                <span
                  aria-current={last ? 'page' : undefined}
                  className="truncate px-1 font-medium text-ink"
                >
                  {crumb.label}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
