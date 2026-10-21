/** Notices shown above the canvas: flattened (raster) sheets, analysis in progress/failed. */
import { ImageIcon, Loader2, TriangleAlert } from 'lucide-react';

import type { SheetOut } from '@/api/types';

export function SheetBanners({ sheet }: { sheet: SheetOut }) {
  return (
    <>
      {sheet.is_raster && sheet.has_vector ? (
        <div
          role="note"
          className="flex shrink-0 items-start gap-3 border-b border-warning/30 bg-warning-subtle px-4 py-2 text-sm text-warning-fg"
        >
          <ImageIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>
            <span className="font-medium">
              Detected from a scanned image — check sizes and runs.
            </span>{' '}
            Pipes, labels and tags were traced from the picture, so every item is flagged for
            review. Calibrate the scale from a known dimension first, then fix or add what was
            missed with Draw pipe and Count.
          </p>
        </div>
      ) : sheet.is_raster ? (
        <div
          role="note"
          className="flex shrink-0 items-start gap-3 border-b border-warning/30 bg-warning-subtle px-4 py-2 text-sm text-warning-fg"
        >
          <ImageIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>
            <span className="font-medium">This sheet is a scanned image</span>, so pipes and
            fixtures can’t be found automatically. Calibrate the scale from a known dimension, then
            take it off by hand with Draw pipe and Count.
          </p>
        </div>
      ) : null}
      {sheet.status === 'analyzing' || sheet.status === 'pending' ? (
        <div
          role="status"
          className="flex shrink-0 items-center gap-3 border-b border-accent-muted bg-accent-subtle px-4 py-2 text-sm text-accent-fg"
        >
          <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden="true" />
          Analyzing this sheet. Detected items appear when it finishes.
        </div>
      ) : null}
      {sheet.status === 'error' ? (
        <div
          role="alert"
          className="flex shrink-0 items-start gap-3 border-b border-danger/30 bg-danger-subtle px-4 py-2 text-sm text-danger-fg"
        >
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>
            <span className="font-medium">Analysis failed for this sheet.</span> You can still take
            it off by hand, or try Re-analyze.
          </p>
        </div>
      ) : null}
    </>
  );
}
