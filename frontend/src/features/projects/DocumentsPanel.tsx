/**
 * The project's drawing files: uploads in flight (with progress, cancel and retry; a file
 * that is already in the project waits for "Upload anyway") and uploaded documents (pages,
 * kind, analysis status, retry a failed analysis, delete).
 */
import { CopyX, FileText, RotateCw, Trash2, X } from 'lucide-react';
import { useState } from 'react';

import { isDocumentBusy, useDeleteDocument, useReanalyzeDocument } from '@/api/hooks';
import type { DocumentOut, SheetOut } from '@/api/types';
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
import { useCanEdit } from '@/features/auth';
import { formatBytes, formatDateTime, formatFraction, formatRelativeDate } from '@/lib/format';

import type { UploadItem, UploadQueue } from './api';
import { cadHint, isCadDocument, pageCountLabel } from './cad';

const KIND_LABEL: Record<string, { label: string; hint: string }> = {
  vector: { label: 'Vector', hint: 'Exported from CAD: pipes are detected automatically.' },
  raster: {
    label: 'Scanned',
    hint: 'Image-only pages: traced from the image where possible (check every item), otherwise taken off by hand in the viewer.',
  },
  mixed: { label: 'Partly scanned', hint: 'Some pages are images and are taken off by hand.' },
};

export interface DocumentsPanelProps {
  projectId: string;
  documents: DocumentOut[];
  /** The project's sheets: a retry warns when it would replace work on a file's sheets. */
  sheets?: readonly SheetOut[];
  uploads: UploadQueue;
}

/** Sheets of `doc` with takeoff items or marked reviewed: a fresh analysis replaces them. */
function sheetsWithWork(doc: DocumentOut, sheets: readonly SheetOut[]): number {
  return sheets.filter(
    (s) =>
      s.document_id === doc.id &&
      (s.reviewed || s.counts.pipes + s.counts.fittings + s.counts.fixtures > 0),
  ).length;
}

export function DocumentsPanel({
  projectId,
  documents,
  sheets = [],
  uploads,
}: DocumentsPanelProps) {
  const remove = useDeleteDocument(projectId);
  const reanalyze = useReanalyzeDocument(projectId);
  const [toDelete, setToDelete] = useState<DocumentOut | null>(null);
  const [toRetry, setToRetry] = useState<DocumentOut | null>(null);
  const canEdit = useCanEdit();

  if (documents.length === 0 && uploads.items.length === 0) return null;

  const startRetry = async (doc: DocumentOut) => {
    await reanalyze.mutateAsync(doc.id);
    toast.info(`Analyzing ${doc.filename} again`, 'Its sheets appear as the analysis goes.');
  };
  const onRetry = (doc: DocumentOut) => {
    if (sheetsWithWork(doc, sheets) > 0) setToRetry(doc);
    else void startRetry(doc).catch(() => {}); // failures are toasted by the mutation
  };
  const retryWork = toRetry ? sheetsWithWork(toRetry, sheets) : 0;

  return (
    <section aria-label="Drawing files" className="rounded-md border border-line bg-surface">
      <ul className="divide-y divide-line">
        {uploads.items.map((item) => (
          <UploadRow key={item.id} item={item} uploads={uploads} />
        ))}
        {documents.map((doc) => (
          <DocumentRow
            key={doc.id}
            doc={doc}
            retrying={reanalyze.isPending && reanalyze.variables === doc.id}
            onRetry={canEdit ? () => onRetry(doc) : undefined}
            onDelete={canEdit ? () => setToDelete(doc) : undefined}
          />
        ))}
      </ul>
      <ConfirmDialog
        open={toRetry !== null}
        onOpenChange={(open) => !open && setToRetry(null)}
        title={`Analyze ${toRetry?.filename ?? 'this file'} again?`}
        description={`${
          retryWork === 1
            ? '1 of its sheets already has takeoff work on it'
            : `${retryWork} of its sheets already have takeoff work on them`
        }. The new analysis replaces it, including anything you added, corrected or marked reviewed.`}
        confirmLabel="Retry analysis"
        onConfirm={async () => {
          if (toRetry) await startRetry(toRetry);
        }}
      />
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
  if (item.status === 'duplicate') return <DuplicateRow item={item} uploads={uploads} />;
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

/** A file the server refused because the same file is already in the project. */
function DuplicateRow({ item, uploads }: { item: UploadItem; uploads: UploadQueue }) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 bg-warning-subtle/60 px-4 py-2.5">
      <span className="flex size-8 shrink-0 items-center justify-center rounded border border-warning/30 bg-surface text-warning-fg">
        <CopyX className="size-4" aria-hidden="true" />
      </span>
      <div className="flex min-w-48 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-3">
          <span className="truncate text-sm font-medium text-ink">{item.file.name}</span>
          <span className="shrink-0 text-xs font-medium text-warning-fg">Not uploaded</span>
        </div>
        <p className="text-xs text-ink-muted">
          {item.error ?? 'This file is already in the project.'}
        </p>
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-1">
        <Button size="sm" onClick={() => uploads.uploadAnyway(item.id)}>
          Upload anyway
        </Button>
        <IconButton
          size="sm"
          label={`Dismiss ${item.file.name}`}
          icon={<X />}
          onClick={() => uploads.cancel(item.id)}
        />
      </div>
    </li>
  );
}

function DocumentRow({
  doc,
  retrying,
  onRetry,
  onDelete,
}: {
  doc: DocumentOut;
  retrying: boolean;
  /** Left out for view-only accounts, like `onDelete`. */
  onRetry?: () => void;
  onDelete?: () => void;
}) {
  const busy = isDocumentBusy(doc);
  const failed = doc.status === 'error';
  const kind = doc.kind ? KIND_LABEL[doc.kind] : undefined;
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5">
      <FileIcon />
      <div className="flex min-w-48 flex-1 flex-col">
        <span className="truncate text-sm font-medium text-ink">{doc.filename}</span>
        <span className="text-xs text-ink-subtle">
          {doc.page_count > 0 ? `${pageCountLabel(doc)}, ` : ''}
          uploaded{' '}
          <time dateTime={doc.created_at} title={formatDateTime(doc.created_at)}>
            {formatRelativeDate(doc.created_at)}
          </time>
        </span>
        {failed ? (
          <p className="mt-0.5 text-xs text-danger-fg">
            {doc.error?.trim() || 'The analysis stopped before it finished.'}
          </p>
        ) : null}
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-2">
        {isCadDocument(doc) ? (
          <Tooltip content={cadHint(doc)}>
            <span>
              <Badge outline tone="accent">
                CAD
              </Badge>
            </span>
          </Tooltip>
        ) : kind ? (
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
        ) : failed ? (
          <>
            <Badge tone="danger">Failed</Badge>
            {onRetry ? (
              <Button size="sm" leftIcon={<RotateCw />} loading={retrying} onClick={onRetry}>
                Retry analysis
              </Button>
            ) : null}
          </>
        ) : (
          <Badge tone="success">Ready</Badge>
        )}
        {onDelete ? (
          <IconButton
            size="sm"
            label={`Delete ${doc.filename}`}
            icon={<Trash2 />}
            onClick={onDelete}
          />
        ) : null}
      </div>
    </li>
  );
}
