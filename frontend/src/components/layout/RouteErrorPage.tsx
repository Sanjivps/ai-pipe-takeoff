import { isRouteErrorResponse, useRouteError } from 'react-router-dom';

import { ErrorPanel } from './ErrorPanel';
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
    <div className="min-h-dvh bg-canvas">
      <ErrorPanel
        title={chunkFailed ? 'A newer version of Estimator is available' : 'Something went wrong'}
        error={chunkFailed ? 'Reload the page to continue.' : error}
      />
    </div>
  );
}
