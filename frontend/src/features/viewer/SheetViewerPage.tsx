/**
 * Route `/projects/:projectId/sheets/:sheetId` — the full-screen sheet review workspace
 * (outside the app top bar). Keep the named export: `app/routes.tsx` lazy-loads it by name.
 */
import { useMemo } from 'react';
import { useParams } from 'react-router-dom';

import { SheetViewer, type SheetNav } from './SheetViewer';

export function SheetViewerPage() {
  const { projectId = '', sheetId = '' } = useParams();
  const nav = useMemo<SheetNav>(
    () => ({
      backHref: `/projects/${projectId}/sheets`,
      sheetHref: (id) => `/projects/${projectId}/sheets/${id}`,
    }),
    [projectId],
  );
  return <SheetViewer projectId={projectId} sheetId={sheetId} nav={nav} />;
}
