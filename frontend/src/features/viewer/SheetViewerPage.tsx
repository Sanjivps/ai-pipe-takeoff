/**
 * Route `/projects/:projectId/sheets/:sheetId` — the full-screen sheet review workspace
 * (outside the app top bar). Keep the named export: `app/routes.tsx` lazy-loads it by name.
 *
 * `?review=1` (linked from the takeoff's "flagged for review" warning) opens the sheet on
 * its first flagged item, ready to verify or fix it and step on with N.
 *
 * `?highlight=<id,id,...>` ("Show on drawing" from a takeoff line or the activity log)
 * selects, traces and frames those items, with a bar saying what is shown (`label`, `from`;
 * see `lib/highlight.ts`).
 */
import { useCallback, useMemo } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';

import { parseHighlight, withoutHighlight } from './lib/highlight';
import { SheetViewer, type SheetNav } from './SheetViewer';

export function SheetViewerPage() {
  const { projectId = '', sheetId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const startReview = params.get('review') === '1';
  const raw = params.toString();
  // Parsed once per URL (a long list comes from session storage).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const highlight = useMemo(() => parseHighlight(params), [raw]);
  const dismissHighlight = useCallback(
    () => setParams((p) => withoutHighlight(p), { replace: true }),
    [setParams],
  );
  const nav = useMemo<SheetNav>(
    () => ({
      backHref: `/projects/${projectId}/sheets`,
      backState: { fromSheet: sheetId },
      sheetHref: (id) => `/projects/${projectId}/sheets/${id}`,
    }),
    [projectId, sheetId],
  );
  return (
    <SheetViewer
      projectId={projectId}
      sheetId={sheetId}
      nav={nav}
      startReview={startReview}
      highlight={highlight}
      onHighlightDismiss={dismissHighlight}
    />
  );
}
