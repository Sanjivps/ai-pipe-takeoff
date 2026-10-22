import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';

import { cn } from '@/lib/cn';
import { animateEnter, duration } from '@/lib/motion';

/**
 * Subtle page transition: when `transitionKey` changes, the content fades in and rises 4px
 * (180 ms; fade only under reduced motion). Nothing is remounted, so page state survives.
 *
 * AppLayout wraps every page, keyed by the page (a project's tabs count as one page). Inside a
 * project, wrap the tab `<Outlet />` in `<RouteTransition>` (keyed by the full path by
 * default) so switching tabs fades only the tab content, not the header.
 */
export function RouteTransition({
  children,
  transitionKey,
  className,
}: {
  children: ReactNode;
  /** Defaults to the current pathname. */
  transitionKey?: string;
  className?: string;
}) {
  const { pathname } = useLocation();
  const key = transitionKey ?? pathname;
  const ref = useRef<HTMLDivElement>(null);
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const animation = animateEnter(ref.current, { y: 4, duration: duration.base });
    return () => animation?.cancel();
  }, [key]);
  return (
    <div ref={ref} className={cn('flex min-h-0 flex-1 flex-col', className)}>
      {children}
    </div>
  );
}
