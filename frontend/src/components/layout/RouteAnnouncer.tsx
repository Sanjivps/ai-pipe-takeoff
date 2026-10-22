import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';

import { APP_NAME, TITLE_SEPARATOR } from '@/lib/useDocumentTitle';

import {
  announcementKey,
  consumeAuthTransition,
  isViewerKey,
  markAuthTransition,
} from './route-context';

/** How long to wait for the new page to name itself (its data may still be loading). */
const SETTLE_MS = 3000;
/** How often to look again while a dialog (the palette closing) still holds focus. */
const RETRY_MS = 100;

const isBare = (title: string) => !title.trim() || title.trim() === APP_NAME;
const pageName = (title: string) =>
  title.endsWith(`${TITLE_SEPARATOR}${APP_NAME}`)
    ? title.slice(0, -(TITLE_SEPARATOR.length + APP_NAME.length))
    : title;

const inDialog = (el: Element) => !!el.closest('[role=dialog], [role=alertdialog]');

/**
 * After a page-level change, put keyboard focus on the new page's heading, as a full page load
 * would start at the top. Left alone when focus is still on something on the page (a project
 * tab link, the top bar) and in the viewer, whose keys work from the drawing. Returns 'wait'
 * while a dialog (the palette, closing) still holds focus.
 */
function focusHeading(from: string, to: string): 'done' | 'wait' {
  if (isViewerKey(from) && isViewerKey(to)) return 'done';
  const active = document.activeElement;
  if (active && active !== document.body && active.isConnected) {
    return inDialog(active) ? 'wait' : 'done';
  }
  const heading = document.querySelector<HTMLElement>('main h1, [data-route-heading]');
  if (heading) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
  return 'done';
}

/**
 * Announces client-side page changes to screen readers (they don't read a new tab title in a
 * single-page app) and moves focus to the new page's heading. Mounted once in RootLayout, so
 * it covers the app pages and the full-screen viewer.
 *
 * The message is the tab title without " – Estimator", read once the new page has set it:
 * the page's data may still be loading, so it waits (up to 3 s) for a title other than the
 * bare app name and the previous page's.
 */
export function RouteAnnouncer() {
  const { pathname } = useLocation();
  const key = announcementKey(pathname);
  const [message, setMessage] = useState('');
  const previousKey = useRef<string | null>(null);
  /** The tab title before this navigation (the observer runs after the new page's effects). */
  const lastTitle = useRef(typeof document === 'undefined' ? '' : document.title);

  useEffect(() => {
    const observer = new MutationObserver(() => {
      lastTitle.current = document.title;
    });
    observer.observe(document.head, { childList: true, characterData: true, subtree: true });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const from = previousKey.current;
    previousKey.current = key;
    // First render: a full page load, which the browser announces itself, unless the app has
    // just replaced the sign-in form at the same URL (AuthGate): nothing else names that page.
    const afterSignIn = from === null && consumeAuthTransition();
    if ((from === null && !afterSignIn) || from === key) return;
    const previous = from ?? '';

    const stale = lastTitle.current;
    const deadline = Date.now() + SETTLE_MS;
    const observer = new MutationObserver(() => check());
    let retry: number | undefined;
    let frame = 0;
    let announced = false;

    const tryFocus = () => {
      if (focusHeading(previous, key) === 'wait' && Date.now() < deadline) {
        retry = window.setTimeout(tryFocus, RETRY_MS);
      }
    };
    const finish = (title: string) => {
      observer.disconnect();
      window.clearTimeout(timer);
      // Clear first, so the same words are read again (e.g. back to the same page).
      setMessage('');
      frame = window.requestAnimationFrame(() => {
        announced = true;
        setMessage(pageName(title));
      });
      tryFocus();
    };
    function check() {
      const title = document.title;
      if (!isBare(title) && title !== stale) finish(title);
    }

    observer.observe(document.head, { childList: true, characterData: true, subtree: true });
    const timer = window.setTimeout(() => {
      observer.disconnect();
      if (!isBare(document.title)) finish(document.title);
    }, SETTLE_MS);
    check();
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
      window.clearTimeout(retry);
      window.cancelAnimationFrame(frame);
      // Cut short before reading the page after sign-in (StrictMode's mount check, or a change
      // of page straight away): leave the signal for the next run.
      if (afterSignIn && !announced) {
        previousKey.current = null;
        markAuthTransition();
      }
    };
  }, [key]);

  return (
    <div className="sr-only" aria-live="polite" aria-atomic="true" data-testid="route-announcer">
      {message}
    </div>
  );
}
