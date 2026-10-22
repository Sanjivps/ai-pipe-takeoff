import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

/** A titled group in the inspector, separated from the previous one by a hairline. */
export function InspectorSection({
  title,
  aside,
  children,
  className,
  id,
}: {
  /** Makes the section a focusable landmark (tabIndex -1) others can scroll to. */
  id?: string;
  title: ReactNode;
  /** Right-aligned header content (a count, a small action). */
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      id={id}
      tabIndex={id ? -1 : undefined}
      aria-labelledby={id ? `${id}-title` : undefined}
      className={cn(
        'scroll-mt-2 border-b border-line px-4 py-4 outline-none last:border-b-0',
        className,
      )}
    >
      <div className="mb-3 flex min-h-5 items-center justify-between gap-2">
        <h3 id={id ? `${id}-title` : undefined} className="text-sm font-semibold text-ink">
          {title}
        </h3>
        {aside ? (
          <div className="flex items-center gap-1 text-xs text-ink-subtle">{aside}</div>
        ) : null}
      </div>
      {children}
    </section>
  );
}
