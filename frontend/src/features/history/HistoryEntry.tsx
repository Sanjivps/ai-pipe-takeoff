/**
 * One change-history entry: what happened (a plain sentence), who and when, the values
 * before → after, and a link to show the items on the drawing.
 */
import {
  BadgeCheck,
  BadgeX,
  CheckCircle2,
  Cpu,
  Layers,
  Pencil,
  Plus,
  RefreshCw,
  Ruler,
  UserCheck,
  UserX,
  ScanSearch,
  Trash2,
  Undo2,
  Upload,
  type LucideIcon,
} from 'lucide-react';
import { useMemo } from 'react';
import { Link } from 'react-router-dom';

import { cn } from '@/lib/cn';
import { formatDateTime, formatRelativeDate } from '@/lib/format';

import { changeRows, entityLabel, type ChangeRow } from './historyModel';
import type { AuditAction, AuditEventOut } from './types';
import { useNameLookups } from './useNameLookups';

const ICONS: Record<AuditAction, LucideIcon> = {
  create: Plus,
  update: Pencil,
  delete: Trash2,
  restore: Undo2,
  verify: CheckCircle2,
  bulk: Layers,
  find_similar: ScanSearch,
  scale: Ruler,
  reanalyze: RefreshCw,
  analyze: Cpu,
  upload: Upload,
  approve: BadgeCheck,
  unapprove: BadgeX,
  deactivate: UserX,
  reactivate: UserCheck,
};

const TONES: Partial<Record<AuditAction, string>> = {
  delete: 'text-danger',
  verify: 'text-success',
  approve: 'text-success',
  unapprove: 'text-warning',
  deactivate: 'text-warning',
  reactivate: 'text-success',
};

export function ChangeTable({ rows, className }: { rows: ChangeRow[]; className?: string }) {
  if (rows.length === 0) return null;
  return (
    <dl
      className={cn(
        'grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 rounded border border-line bg-subtle px-2 py-1.5 text-xs',
        className,
      )}
    >
      {rows.map((row) => (
        <div key={row.label} className="contents">
          <dt className="text-ink-subtle">{row.label}</dt>
          <dd className="min-w-0 break-words text-ink">
            {row.before != null ? (
              <span className="text-ink-muted line-through decoration-ink-faint">{row.before}</span>
            ) : null}
            {row.before != null && row.after != null ? (
              <span className="px-1 text-ink-subtle" aria-label="changed to">
                →
              </span>
            ) : null}
            {row.after != null ? <span className="font-medium">{row.after}</span> : null}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export interface HistoryEntryProps {
  event: AuditEventOut;
  /** Show the before → after values of this item (bulk edits keep one set per item). */
  itemId?: string | null;
  /** Sheet chip / link (project feed). */
  sheetHref?: string | null;
  /** "Show on drawing" link for the items the entry touched. */
  drawingHref?: string | null;
  showSheet?: boolean;
  /** Smaller layout for the viewer inspector. */
  compact?: boolean;
  now?: Date;
}

export function HistoryEntry({
  event,
  itemId = null,
  sheetHref,
  drawingHref,
  showSheet = false,
  compact = false,
  now,
}: HistoryEntryProps) {
  const names = useNameLookups();
  const rows = useMemo(() => changeRows(event, names, itemId), [event, names, itemId]);
  const Icon = ICONS[event.action] ?? Pencil;
  const count = event.item_count > 1 ? event.item_count : 0;

  return (
    <li className={cn('flex gap-3', compact ? 'py-2' : 'py-3')}>
      <span
        className={cn(
          'mt-0.5 flex shrink-0 items-center justify-center rounded-full border border-line bg-surface',
          compact ? 'size-6' : 'size-7',
          TONES[event.action] ?? 'text-ink-muted',
        )}
        aria-hidden="true"
      >
        <Icon className={compact ? 'size-3.5' : 'size-4'} />
      </span>
      <div className="min-w-0 flex-1">
        <p className={cn('break-words text-ink', compact ? 'text-sm' : 'text-base')}>
          <span className="sr-only">{entityLabel(event.entity_type)}: </span>
          {event.summary}
        </p>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-subtle">
          <span className="font-medium text-ink-muted">{event.actor_name}</span>
          <span aria-hidden="true">·</span>
          <time dateTime={event.created_at} title={formatDateTime(event.created_at)}>
            {formatRelativeDate(event.created_at, now)}
          </time>
          {showSheet && event.sheet_label ? (
            <>
              <span aria-hidden="true">·</span>
              {sheetHref ? (
                <Link
                  to={sheetHref}
                  className="focus-ring num rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline"
                >
                  {event.sheet_label}
                </Link>
              ) : (
                <span className="num" title="This sheet is no longer in the project">
                  {event.sheet_label}
                </span>
              )}
            </>
          ) : null}
          {count && !compact ? (
            <>
              <span aria-hidden="true">·</span>
              <span className="num">{count} items</span>
            </>
          ) : null}
        </p>
        <ChangeTable rows={rows} className="mt-1.5" />
        {drawingHref ? (
          <Link
            to={drawingHref}
            className="focus-ring mt-1 inline-block rounded-sm text-xs font-medium text-accent-fg underline-offset-2 hover:underline"
          >
            Show on drawing
          </Link>
        ) : null}
      </div>
    </li>
  );
}
