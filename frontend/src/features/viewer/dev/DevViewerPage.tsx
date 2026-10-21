/**
 * DEV ONLY — `/dev/viewer[/:sheetId][?stress]`: the sheet viewer on bundled demo data, backed
 * by an in-memory mock API, for demos and UI work without the backend. `?stress` adds a
 * 30-tile sheet with 5,500+ pipes for performance checks.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';

import { queryKeys } from '@/api/hooks';

import { SheetViewer, type SheetNav } from '../SheetViewer';
import { DEV_PROJECT_ID, DEV_SHEET_IDS } from './fixture';
import { installDevBackend } from './mockBackend';

export function DevViewerPage() {
  const { sheetId } = useParams();
  const [params] = useSearchParams();
  const stress = params.has('stress');
  const qc = useQueryClient();

  // Install before the first render's queries fire.
  useMemo(() => installDevBackend({ stress }), [stress]);
  useEffect(() => {
    void qc.invalidateQueries({ queryKey: queryKeys.sheetDetails() });
    void qc.invalidateQueries({ queryKey: queryKeys.project(DEV_PROJECT_ID) });
  }, [qc, stress]);

  const nav = useMemo<SheetNav>(
    () => ({
      backHref: '/',
      sheetHref: (id) => `/dev/viewer/${id}${stress ? '?stress' : ''}`,
    }),
    [stress],
  );
  const id = sheetId ?? (stress ? DEV_SHEET_IDS.stress : DEV_SHEET_IDS.plan);
  return <SheetViewer projectId={DEV_PROJECT_ID} sheetId={id} nav={nav} />;
}
