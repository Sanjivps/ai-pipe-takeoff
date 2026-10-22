import { RotateCw } from 'lucide-react';
import { isRouteErrorResponse, useRouteError } from 'react-router-dom';

import { Button } from '@/components/ui/Button';

import { ErrorPanel } from './ErrorPanel';
import { LogoMark } from './Logo';
import { NotFoundPage } from './NotFoundPage';

/** Router `errorElement`: loader/lazy-import/render errors outside an ErrorBoundary. */
export function RouteErrorPage() {
  const error = useRouteError();
  if (isRouteErrorResponse(error) && error.status === 404) return <NotFoundPage />;

  // A stale tab after a deploy can fail to load a code-split chunk; a reload fixes it.
  const chunkFailed =
    error instanceof Error &&
    /dynamically imported module|Importing a module script failed/i.test(error.message);

  return (
    <main className="min-h-dvh bg-canvas px-4 pt-[max(40px,11vh)]">
      <div className="mx-auto flex justify-center">
        <LogoMark className="size-8" />
      </div>
      {chunkFailed ? (
        <div
          role="alert"
          className="mx-auto flex max-w-md flex-col items-center gap-3 py-12 text-center duration-base animate-in fade-in-0"
        >
          <h1 className="text-lg font-semibold text-ink">Estimator has been updated</h1>
          <p className="text-sm text-ink-muted">
            Reload the page to get the latest version. Your saved work isn’t affected.
          </p>
          <Button
            variant="primary"
            leftIcon={<RotateCw />}
            className="mt-1"
            onClick={() => window.location.reload()}
          >
            Reload page
          </Button>
        </div>
      ) : (
        <ErrorPanel title="Something went wrong" error={error} headingLevel={1} />
      )}
    </main>
  );
}
