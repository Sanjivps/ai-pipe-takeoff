import { RefreshCw } from 'lucide-react';
import { Outlet, ScrollRestoration, useLocation } from 'react-router-dom';

import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';

import { ErrorBoundary } from './ErrorBoundary';
import { useHealthState } from './health';
import { pageKey } from './route-context';
import { RouteTransition } from './RouteTransition';
import { TopBar } from './TopBar';

/** Slim banner while the server can't be reached; the page keeps its (possibly stale) data. */
function OfflineBanner() {
  const { state, health } = useHealthState();
  if (state !== 'offline') return null;
  return (
    <Callout
      variant="banner"
      tone="warning"
      title="Can’t reach the server. Changes won’t save until it’s back."
      className="py-2 print:hidden"
      actions={
        <Button
          size="sm"
          variant="ghost"
          leftIcon={<RefreshCw />}
          loading={health.isFetching}
          onClick={() => void health.refetch()}
        >
          Retry now
        </Button>
      }
    />
  );
}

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
      <OfflineBanner />
      <main id="main" className="flex min-h-0 flex-1 flex-col">
        <ErrorBoundary resetKey={location.pathname} headingLevel={1}>
          <RouteTransition transitionKey={pageKey(location.pathname)}>
            <Outlet />
          </RouteTransition>
        </ErrorBoundary>
      </main>
      <ScrollRestoration />
    </div>
  );
}
