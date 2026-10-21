import { useCallback, useMemo, useState, type ReactNode } from 'react';

import { BreadcrumbsContext, type Crumb } from './breadcrumbs-context';

/** Holds the breadcrumb trails registered by mounted pages (see `useBreadcrumbs`). */
export function BreadcrumbsProvider({ children }: { children: ReactNode }) {
  const [entries, setEntries] = useState<ReadonlyArray<readonly [string, Crumb[]]>>([]);

  const register = useCallback((id: string, crumbs: Crumb[]) => {
    setEntries((prev) => [...prev.filter(([key]) => key !== id), [id, crumbs] as const]);
  }, []);

  const unregister = useCallback((id: string) => {
    setEntries((prev) => prev.filter(([key]) => key !== id));
  }, []);

  const crumbs = useMemo(() => {
    let best: Crumb[] = [];
    for (const [, trail] of entries) {
      if (trail.length >= best.length) best = trail;
    }
    return best;
  }, [entries]);

  const value = useMemo(() => ({ register, unregister, crumbs }), [register, unregister, crumbs]);
  return <BreadcrumbsContext.Provider value={value}>{children}</BreadcrumbsContext.Provider>;
}
