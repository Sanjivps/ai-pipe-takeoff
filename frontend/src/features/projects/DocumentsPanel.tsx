/**
 * The project's drawing files: uploads in flight (with progress, cancel and retry) and
 * uploaded documents (pages, kind, analysis status, delete).
 */
import { FileText, RotateCw, Trash2, X } from 'lucide-react';
import { useState } from 'react';

import { isDocumentBusy, useDeleteDocument } from '@/api/hooks';
import type { DocumentOut } from '@/api/types';
import {
  Badge,
  Button,
  ConfirmDialog,
  IconButton,
  ProgressBar,
  Spinner,
  toast,
  Tooltip,
} from '@/components/ui';
import { formatBytes, formatDateTime, formatFraction, formatRelativeDate } from '@/lib/format';

import type { UploadItem, UploadQueue } from './api';

const KIND_LABEL: Record<string, { label: string; hint: string }> = {
  vector: { label: 'Vector', hint: 'Exported from CAD: pipes are detected automatically.' },
  raster: {
    label: 'Scanned',
    hint: 'Image-only pages: take off by hand in the viewer (calibrate, trace, count).',
  },
  mixed: { label: 'Partly scanned', hint: 'Some pages are images and are taken off by hand.' },
};

export interface DocumentsPanelProps {
  projectId: string;
  documents: DocumentOut[];
  uploads: UploadQueue;
}

export function DocumentsPanel({ projectId, documents, uploads }: DocumentsPanelProps) {
  const remove = useDeleteDocument(projectId);
  const [toDelete, setToDelete] = useState<DocumentOut | null>(null);

  if (documents.length === 0 && uploads.items.length === 0) return null;

  return (
    <section aria-label="Drawing files" className="rounded-md border border-line bg-surface">
      <ul className="divide-y divide-line">
        {uploads.items.map((item) => (
          <UploadRow key={item.id} item={item} uploads={uploads} />
        ))}
        {documents.map((doc) => (
          <DocumentRow key={doc.id} doc={doc} onDelete={() => setToDelete(doc)} />
        ))}
      </ul>
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete ${toDelete?.filename ?? 'this file'}?`}
        description={
          toDelete && toDelete.page_count > 0
            ? `Its ${toDelete.page_count} ${toDelete.page_count === 1 ? 'sheet' : 'sheets'} and every pipe, fitting and fixture on them are removed from the takeoff. This can’t be undone.`
            : 'Its sheets and takeoff items are removed. This can’t be undone.'
        }
        confirmLabel="Delete file"
        tone="danger"
        onConfirm={async () => {
          if (!toDelete) return;
          await remove.mutateAsync(toDelete.id);
          toast.success('File deleted', toDelete.filename);
        }}
      />
    </section>
  );
}

function FileIcon() {
  return (
    <span className="flex size-8 shrink-0 items-center justify-center rounded border border-line bg-subtle text-ink-subtle">
      <FileText className="size-4" aria-hidden="true" />
    </span>
  );
}

function UploadRow({ item, uploads }: { item: UploadItem; uploads: UploadQueue }) {
  const failed = item.status === 'failed';
  return (
    <li className="flex items-center gap-3 px-4 py-2.5">
      <FileIcon />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-baseline gap-3">
          <span className="truncate text-sm font-medium text-ink">{item.file.name}</span>
          <span className="num shrink-0 text-xs text-ink-subtle">
            {formatBytes(item.file.size)}
          </span>
        </div>
        {failed ? (
          <p className="text-xs text-danger-fg">Upload failed: {item.error}</p>
        ) : (
          <div className="flex items-center gap-3">
            <ProgressBar
              value={item.progress}
              label={`Uploading ${item.file.name}`}
              className="max-w-sm"
            />
            <span className="num text-xs text-ink-muted">
              {item.progress >= 1
                ? 'Starting analysis'
                : `Uploading ${formatFraction(item.progress)}`}
            </span>
          </div>
        )}
      </div>
      {failed ? (
        <div className="flex items-center gap-1">
          <Button size="sm" leftIcon={<RotateCw />} onClick={() => uploads.retry(item.id)}>
            Retry
          </Button>
          <IconButton
            size="sm"
            label={`Dismiss ${item.file.name}`}
            icon={<X />}
            onClick={() => uploads.cancel(item.id)}
          />
        </div>
      ) : (
        <IconButton
          size="sm"
          label={`Cancel upload of ${item.file.name}`}
          icon={<X />}
          onClick={() => uploads.cancel(item.id)}
        />
      )}
    </li>
  );
}

function DocumentRow({ doc, onDelete }: { doc: DocumentOut; onDelete: () => void }) {
  const busy = isDocumentBusy(doc);
  const kind = doc.kind ? KIND_LABEL[doc.kind] : undefined;
  return (
    <li className="flex items-center gap-3 px-4 py-2.5">
      <FileIcon />
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-sm font-medium text-ink">{doc.filename}</span>
        <span className="text-xs text-ink-subtle">
          {doc.page_count > 0
            ? `${doc.page_count} ${doc.page_count === 1 ? 'page' : 'pages'}, `
            : ''}
          uploaded{' '}
          <time dateTime={doc.created_at} title={formatDateTime(doc.created_at)}>
            {formatRelativeDate(doc.created_at)}
          </time>
        </span>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {kind ? (
          <Tooltip content={kind.hint}>
            <span>
              <Badge outline tone={doc.kind === 'vector' ? 'neutral' : 'warning'}>
                {kind.label}
              </Badge>
            </span>
          </Tooltip>
        ) : null}
        {busy ? (
          <Badge tone="accent" icon={<Spinner size="xs" />}>
            {doc.status === 'queued' ? 'Queued' : 'Analyzing'}
          </Badge>
        ) : doc.status === 'error' ? (
          <Tooltip content={doc.error ?? 'The file couldn’t be read.'}>
            <span>
              <Badge tone="danger">Failed</Badge>
            </span>
          </Tooltip>
        ) : (
          <Badge tone="success">Ready</Badge>
        )}
        <IconButton
          size="sm"
          label={`Delete ${doc.filename}`}
          icon={<Trash2 />}
          onClick={onDelete}
        />
      </div>
    </li>
  );
}
