import { Outlet, ScrollRestoration, useLocation } from 'react-router-dom';

import { ErrorBoundary } from './ErrorBoundary';
import { TopBar } from './TopBar';

/** Shell for regular pages: top bar + scrollable content. The sheet viewer is outside it. */
export function AppLayout() {
  const location = useLocation();
  return (
    <div className="flex min-h-dvh flex-col bg-canvas">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-2 focus:z-toast focus:rounded focus:bg-surface focus:px-3 focus:py-2 focus:text-sm focus:shadow-popover"
      >
        Skip to content
      </a>
      <TopBar />
      <main id="main" className="flex min-h-0 flex-1 flex-col">
        <ErrorBoundary resetKey={location.pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
      <ScrollRestoration />
    </div>
  );
}
