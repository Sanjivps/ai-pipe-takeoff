/**
 * Route `/projects/:projectId/sheets/:sheetId` — the full-screen sheet review workspace
 * (outside the app top bar). Keep the named export: `app/routes.tsx` lazy-loads it by name.
 *
 * `?review=1` (linked from the takeoff's "flagged for review" warning) opens the sheet on
 * its first flagged item, ready to verify or fix it and step on with N.
 */
import { useMemo } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';

import { SheetViewer, type SheetNav } from './SheetViewer';

export function SheetViewerPage() {
  const { projectId = '', sheetId = '' } = useParams();
  const [params] = useSearchParams();
  const startReview = params.get('review') === '1';
  const nav = useMemo<SheetNav>(
    () => ({
      backHref: `/projects/${projectId}/sheets`,
      sheetHref: (id) => `/projects/${projectId}/sheets/${id}`,
    }),
    [projectId],
  );
  return (
    <SheetViewer projectId={projectId} sheetId={sheetId} nav={nav} startReview={startReview} />
  );
}
