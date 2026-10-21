import { createContext, useContext, useEffect, useId } from 'react';

export interface Crumb {
  label: string;
  /** Router path; omit for the current page (rendered as plain text). */
  to?: string;
}

export interface BreadcrumbsContextValue {
  register: (id: string, crumbs: Crumb[]) => void;
  unregister: (id: string) => void;
  crumbs: Crumb[];
}

export const BreadcrumbsContext = createContext<BreadcrumbsContextValue | null>(null);

/**
 * Set the top-bar breadcrumbs for the current page while it is mounted:
 *
 *   useBreadcrumbs([{ label: 'Projects', to: '/' }, { label: project?.name ?? '…' }]);
 *
 * Layouts and pages may both call it; the longest (most specific) trail is shown.
 */
export function useBreadcrumbs(crumbs: Crumb[]): void {
  const ctx = useContext(BreadcrumbsContext);
  const id = useId();
  const key = JSON.stringify(crumbs);
  const register = ctx?.register;
  const unregister = ctx?.unregister;

  useEffect(() => {
    if (!register || !unregister) return;
    register(id, JSON.parse(key) as Crumb[]);
    return () => unregister(id);
  }, [id, key, register, unregister]);
}

/** The trail currently shown in the top bar. */
export function useCurrentBreadcrumbs(): Crumb[] {
  return useContext(BreadcrumbsContext)?.crumbs ?? [];
}
