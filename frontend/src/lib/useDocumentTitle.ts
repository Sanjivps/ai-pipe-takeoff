import { useEffect, useRef } from 'react';

export const APP_NAME = 'Estimator';
/** Between the page title and the app name in the browser tab: "Projects – Estimator". */
export const TITLE_SEPARATOR = ' – ';

/**
 * Titles of the mounted pages, oldest first; the newest one is shown. When a page unmounts
 * the tab shows the one below it, or just the app name, never the title of a page that has
 * already gone (the route announcer reads the tab title, so a stale one would be announced).
 */
const stack: Array<{ title: string | null }> = [];

function apply() {
  const top = stack[stack.length - 1];
  document.title = top?.title ? `${top.title}${TITLE_SEPARATOR}${APP_NAME}` : APP_NAME;
}

/**
 * Sets the browser tab title to `<title> – Estimator` while mounted (just the app name for
 * null, for example while the page's data loads).
 */
export function useDocumentTitle(title: string | null | undefined): void {
  const entry = useRef<{ title: string | null } | null>(null);
  useEffect(() => {
    const own: { title: string | null } = { title: null };
    stack.push(own);
    entry.current = own;
    return () => {
      stack.splice(stack.indexOf(own), 1);
      entry.current = null;
      apply();
    };
  }, []);
  useEffect(() => {
    if (!entry.current) return;
    entry.current.title = title || null;
    apply();
  }, [title]);
}
