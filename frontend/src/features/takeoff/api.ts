/** Takeoff-feature hooks: export downloads with progress state and toasts. */
import { useCallback, useState } from 'react';

import { downloadExport, type ExportFormat } from '@/api/client';
import { errorMessage, isAbortError } from '@/api/queryClient';
import type { TakeoffQuery } from '@/api/types';
import { toast } from '@/components/ui';

export const EXPORT_LABELS: Record<ExportFormat, string> = {
  xlsx: 'Excel workbook',
  csv: 'CSV file',
  pdf: 'marked-up PDF',
};

/**
 * Download an export with the current takeoff filters. Tracks which format is in flight
 * (one at a time) and reports the saved file name or the failure in a toast.
 */
export function useExport(projectId: string, query: TakeoffQuery) {
  const [pending, setPending] = useState<ExportFormat | null>(null);
  const { includeExisting, sheetIds } = query;

  const run = useCallback(
    async (format: ExportFormat) => {
      if (pending) return;
      setPending(format);
      try {
        const filename = await downloadExport(projectId, format, { includeExisting, sheetIds });
        toast.success('Takeoff exported', filename);
      } catch (error) {
        if (!isAbortError(error)) {
          toast.error(`Couldn’t export the ${EXPORT_LABELS[format]}`, errorMessage(error));
        }
      } finally {
        setPending(null);
      }
    },
    [pending, projectId, includeExisting, sheetIds],
  );

  return { pending, run };
}
