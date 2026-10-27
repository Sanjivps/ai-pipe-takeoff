/**
 * The project's drawing sets: uploads in flight (with progress, cancel and retry; a file
 * that is already in the project waits for "Upload anyway") and uploaded sets (sheets, kind,
 * analysis status, retry a failed analysis, delete).
 */
import { CopyX, FileText, RotateCw, Trash2, X } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { isDocumentBusy, useDeleteDocument, useReanalyzeDocument } from '@/api/hooks';
import type { DocumentOut, SheetOut } from '@/api/types';
import {
  Badge,
  Button,
  ConfirmDialog,
  CountBadge,
  IconButton,
  ProgressBar,
  StatusBadge,
  toast,
  Tooltip,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import { formatBytes, formatDateTime, formatFraction, formatRelativeDate } from '@/lib/format';

import type { UploadItem, UploadQueue } from './api';
import { cadHint, isCadDocument, pageCountLabel } from './cad';

/** Kinds worth calling out. A PDF exported from CAD is the norm and needs no badge. */
const KIND_LABEL: Record<string, { label: string; hint: string }> = {
  raster: {
    label: 'Scanned',
    hint: 'These sheets are images. Pipe is traced from them where it’s clear enough; check every item.',
  },
  mixed: {
    label: 'Partly scanned',
    hint: 'Some sheets are images. Those are traced where possible, or taken off by hand with the drawing tools.',
  },
};

export interface DocumentsPanelProps {
  projectId: string;
  documents: DocumentOut[];
  /** The project's sheets: a retry warns when it would replace work on a set's sheets. */
  sheets?: readonly SheetOut[];
  uploads: UploadQueue;
  /** Shown on the right of the panel header (the "Add drawings" button). */
  actions?: ReactNode;
  /**
   * The list alone, without its "Drawing sets" header: the Sheets tab shows it under its
   * "2 drawing sets" control, which already names and counts the sets.
   */
  bare?: boolean;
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
  actions,
  bare = false,
}: DocumentsPanelProps) {
  const remove = useDeleteDocument(projectId);
  const reanalyze = useReanalyzeDocument(projectId);
  const [toDelete, setToDelete] = useState<DocumentOut | null>(null);
  const [toRetry, setToRetry] = useState<DocumentOut | null>(null);
  const canEdit = useCanEdit();

  if (documents.length === 0 && uploads.items.length === 0) return null;

  const startRetry = async (doc: DocumentOut) => {
    await reanalyze.mutateAsync(doc.id);
    toast.info(`Analyzing ${doc.filename} again`, 'Its sheets update as the analysis runs.');
  };
  const onRetry = (doc: DocumentOut) => {
    if (sheetsWithWork(doc, sheets) > 0) setToRetry(doc);
    else void startRetry(doc).catch(() => {}); // failures are toasted by the mutation
  };
  const retryWork = toRetry ? sheetsWithWork(toRetry, sheets) : 0;

  return (
    <section
      aria-labelledby={bare ? undefined : 'drawing-sets-title'}
      aria-label={bare ? 'Drawing sets' : undefined}
      className="overflow-hidden rounded-md border border-line bg-surface"
    >
      {bare ? null : (
        <div className="flex min-h-12 items-center justify-between gap-4 border-b border-line px-4 py-2">
          <h3
            id="drawing-sets-title"
            className="flex items-center gap-2 text-sm font-semibold text-ink"
          >
            Drawing sets
            <CountBadge count={documents.length} />
          </h3>
          {actions}
        </div>
      )}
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
        title={`Analyze ${toRetry?.filename ?? 'this drawing set'} again?`}
        description={`${
          retryWork === 1
            ? '1 of its sheets already has takeoff work on it'
            : `${retryWork} of its sheets already have takeoff work on them`
        }. The new analysis replaces it, including anything you added, corrected or marked reviewed.`}
        confirmLabel="Analyze again"
        onConfirm={async () => {
          if (toRetry) await startRetry(toRetry);
        }}
      />
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete ${toDelete?.filename ?? 'this drawing set'}?`}
        description={
          toDelete && toDelete.page_count > 0
            ? `Its ${toDelete.page_count} ${toDelete.page_count === 1 ? 'sheet' : 'sheets'} and every pipe, fitting and fixture on them are removed from the takeoff. This can’t be undone.`
            : 'Its sheets and takeoff items are removed. This can’t be undone.'
        }
        confirmLabel="Delete drawing set"
        tone="danger"
        onConfirm={async () => {
          if (!toDelete) return;
          await remove.mutateAsync(toDelete.id);
          toast.success('Drawing set deleted', toDelete.filename);
        }}
      />
    </section>
  );
}

function FileIcon({ tone = 'neutral' }: { tone?: 'neutral' | 'warning' | 'danger' }) {
  return (
    <span
      className={cn(
        'flex size-8 shrink-0 items-center justify-center rounded border [&_svg]:size-4',
        tone === 'neutral' && 'border-line bg-subtle text-ink-subtle',
        tone === 'warning' && 'border-warning/25 bg-warning-subtle text-warning',
        tone === 'danger' && 'border-danger/20 bg-danger-subtle text-danger',
      )}
    >
      {tone === 'warning' ? <CopyX aria-hidden="true" /> : <FileText aria-hidden="true" />}
    </span>
  );
}

const ROW = 'group/row flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5';

function UploadRow({ item, uploads }: { item: UploadItem; uploads: UploadQueue }) {
  if (item.status === 'duplicate') return <DuplicateRow item={item} uploads={uploads} />;
  const failed = item.status === 'failed';
  return (
    <li className={cn(ROW, 'duration-base animate-in fade-in-0')}>
      <FileIcon tone={failed ? 'danger' : 'neutral'} />
      <div className="flex min-w-48 flex-1 flex-col gap-1">
        <div className="flex items-baseline gap-2">
          <span className="truncate text-sm font-medium text-ink">{item.file.name}</span>
          <span className="num shrink-0 text-xs text-ink-subtle">
            {formatBytes(item.file.size)}
          </span>
        </div>
        {failed ? (
          // The server's reason, as is: the row already names the file and shows it failed.
          <p className="text-xs text-danger-fg">{item.error}</p>
        ) : (
          <div className="flex items-center gap-3">
            <ProgressBar
              value={item.progress}
              label={`Uploading ${item.file.name}`}
              className="max-w-xs"
            />
            <span className="num w-28 shrink-0 text-xs text-ink-muted">
              {item.progress >= 1
                ? 'Starting analysis…'
                : `Uploading ${formatFraction(item.progress)}`}
            </span>
          </div>
        )}
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-1">
        {failed ? (
          <>
            <Button size="sm" leftIcon={<RotateCw />} onClick={() => uploads.retry(item.id)}>
              Upload again
            </Button>
            <IconButton
              size="sm"
              variant="ghost"
              label={`Dismiss ${item.file.name}`}
              icon={<X />}
              onClick={() => uploads.cancel(item.id)}
            />
          </>
        ) : (
          <IconButton
            size="sm"
            variant="ghost"
            label={`Cancel upload of ${item.file.name}`}
            icon={<X />}
            onClick={() => uploads.cancel(item.id)}
          />
        )}
      </div>
    </li>
  );
}

/** A file the server refused because the same file is already in the project. */
function DuplicateRow({ item, uploads }: { item: UploadItem; uploads: UploadQueue }) {
  return (
    <li className={cn(ROW, 'bg-warning-subtle/50 duration-base animate-in fade-in-0')}>
      <FileIcon tone="warning" />
      <div className="flex min-w-48 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-2">
          <span className="truncate text-sm font-medium text-ink">{item.file.name}</span>
          <span className="shrink-0 text-xs font-medium text-warning-fg">
            Already in this project
          </span>
        </div>
        <p className="text-xs text-ink-muted">
          {item.error ??
            'This file is already in the project. Uploading it again counts its sheets twice.'}
        </p>
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-1">
        <Button size="sm" onClick={() => uploads.uploadAnyway(item.id)}>
          Upload anyway
        </Button>
        <IconButton
          size="sm"
          variant="ghost"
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
  const ended = doc.status === 'error';
  // Someone pressed Stop: neutral wording, the same "Analyze again".
  const stopped = ended && Boolean(doc.stopped);
  const failed = ended && !stopped;
  const kind = doc.kind ? KIND_LABEL[doc.kind] : undefined;
  // The hint is a hover tooltip and, for screen readers, text after the badge (no tab stop).
  const badge = isCadDocument(doc)
    ? { label: 'CAD', hint: cadHint(doc) }
    : kind
      ? { label: kind.label, hint: kind.hint }
      : null;
  const kindBadge = badge ? (
    <>
      <Tooltip content={badge.hint}>
        <span className="inline-flex">
          <Badge outline>{badge.label}</Badge>
        </span>
      </Tooltip>
      {/* "Scanned: these sheets are images…", one sentence after the badge's word. */}
      <span className="sr-only">: {badge.hint.charAt(0).toLowerCase() + badge.hint.slice(1)}</span>
    </>
  ) : null;

  return (
    <li className={ROW}>
      <FileIcon tone={failed ? 'danger' : 'neutral'} />
      <div className="flex min-w-48 flex-1 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-sm font-medium text-ink">{doc.filename}</span>
          {kindBadge}
        </div>
        <span className="text-xs text-ink-subtle">
          {doc.page_count > 0 ? `${pageCountLabel(doc)}, ` : ''}
          uploaded{' '}
          <time dateTime={doc.created_at} title={formatDateTime(doc.created_at)}>
            {formatRelativeDate(doc.created_at)}
          </time>
        </span>
        {failed ? (
          <p className="text-xs text-danger-fg">
            {doc.error?.trim() || 'The analysis stopped before it finished.'}
          </p>
        ) : stopped ? (
          <p className="text-xs text-ink-muted">
            {doc.error?.trim()} Analyze it again when you’re ready.
          </p>
        ) : null}
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-2">
        {busy ? (
          <StatusBadge status={doc.status === 'queued' ? 'queued' : 'analyzing'} />
        ) : ended ? (
          <>
            {stopped ? (
              <StatusBadge status="stopped">Analysis stopped</StatusBadge>
            ) : (
              <StatusBadge status="failed">Analysis failed</StatusBadge>
            )}
            {onRetry ? (
              <Button size="sm" leftIcon={<RotateCw />} loading={retrying} onClick={onRetry}>
                Analyze again
              </Button>
            ) : null}
          </>
        ) : null}
        {onDelete ? (
          <IconButton
            size="sm"
            variant="ghost"
            label={`Delete ${doc.filename}`}
            tooltip="Delete drawing set…"
            icon={<Trash2 />}
            onClick={onDelete}
            className="text-ink-subtle opacity-0 transition-opacity duration-fast hover:text-danger focus-visible:opacity-100 group-hover/row:opacity-100 [@media(hover:none)]:opacity-100"
          />
        ) : null}
      </div>
    </li>
  );
}
