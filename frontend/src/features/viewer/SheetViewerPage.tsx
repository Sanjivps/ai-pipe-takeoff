/**
 * PLACEHOLDER — the viewer feature engineer replaces this file.
 * Route: `/projects/:projectId/sheets/:sheetId` — full screen, outside the app top bar.
 * Keep the named export `SheetViewerPage`.
 */
import { ArrowLeft } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';

import { ComingSoon } from '@/components/layout';
import { buttonClasses } from '@/components/ui';

export function SheetViewerPage() {
  const { projectId = '' } = useParams();
  return (
    <div className="flex h-dvh flex-col bg-canvas">
      <header className="flex h-topbar shrink-0 items-center gap-3 border-b border-line bg-surface px-4">
        <Link
          to={`/projects/${projectId}/sheets`}
          className={buttonClasses({ variant: 'ghost', size: 'sm' })}
        >
          <ArrowLeft aria-hidden="true" />
          Back to sheets
        </Link>
      </header>
      <div className="flex flex-1 items-center justify-center p-6">
        <ComingSoon
          title="Sheet viewer"
          description="Review and correct detected pipes, fittings and fixtures on the drawing. Coming soon."
        />
      </div>
    </div>
  );
}
