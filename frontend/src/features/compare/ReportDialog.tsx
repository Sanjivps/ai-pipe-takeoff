/**
 * Preview of the comparison report (the Milestone 1 feasibility deliverable), rendered by the
 * server as a standalone page.
 * Shown in a sandboxed frame (no scripts, no access to the app); downloads as HTML or
 * Markdown, or opens in a new tab for printing.
 */
import { ExternalLink, FileCode2, FileText } from 'lucide-react';

import { ErrorPanel } from '@/components/layout';
import { Button, buttonClasses, Dialog, DialogContent, Skeleton } from '@/components/ui';

import { reportUrl, useCompareDownload, useReportHtml } from './api';

export function ReportDialog({
  open,
  onOpenChange,
  projectId,
  benchmarkId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  benchmarkId: string;
}) {
  const report = useReportHtml(projectId, benchmarkId, open);
  const download = useCompareDownload(benchmarkId);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        size="xl"
        className="top-[max(16px,2.5vh)] h-[95dvh] max-h-[95dvh] w-[95vw] max-w-[1400px]"
        title="Comparison report"
        description="The drawings, what was detected, the comparison, differences, limitations and a proposed acceptance checklist."
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-2">
            <a
              href={reportUrl(benchmarkId)}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClasses({ variant: 'ghost' })}
            >
              <ExternalLink aria-hidden="true" />
              Open in a new tab
            </a>
            <Button
              leftIcon={<FileCode2 />}
              loading={download.pending === 'md'}
              disabled={download.pending !== null}
              onClick={() => void download.run('md')}
            >
              Download as text
            </Button>
            <Button
              variant="primary"
              leftIcon={<FileText />}
              loading={download.pending === 'html'}
              disabled={download.pending !== null}
              onClick={() => void download.run('html')}
            >
              Download as web page
            </Button>
          </div>
        }
      >
        {report.data !== undefined ? (
          <iframe
            title="Comparison report"
            srcDoc={report.data}
            sandbox=""
            className="h-full min-h-[60vh] w-full rounded-md border border-line bg-surface"
          />
        ) : report.error ? (
          <ErrorPanel
            title="Couldn’t prepare the report"
            error={report.error}
            onRetry={() => void report.refetch()}
            showHomeLink={false}
          />
        ) : (
          <div
            className="flex flex-col gap-3 p-4"
            aria-busy="true"
            aria-label="Preparing the report"
          >
            <Skeleton className="h-8 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-40 w-full" />
            <Skeleton className="h-40 w-full" />
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
