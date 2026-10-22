/**
 * Route `/projects/:projectId/activity`: everything that changed in the project, newest
 * first, as a compact timeline: one line per change (what, on which sheet, who, when), the
 * values before → after inline when they're short and behind "Details" when they aren't.
 * Filters (type of change, sheet, person) live in the URL so a filtered view can be shared.
 */
import { ChevronRight, Eye, History, SearchX } from 'lucide-react';
import { useId, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import { useSheets } from '@/api/hooks';
import { ErrorPanel, SectionHeader } from '@/components/layout';
import { Button, EmptyState, Select, Skeleton, type SelectOption } from '@/components/ui';
import { highlightHref } from '@/features/viewer/lib/highlight';
import { cn } from '@/lib/cn';
import { formatDateTime, formatInteger, formatRelativeDate } from '@/lib/format';
import { displayTitle, sheetLabel } from '@/lib/sheetLabel';

import { ACTION_ICONS, ACTION_TONES } from './actionIcons';
import { useHistoryAutoRefresh, useHistoryPeople, useProjectHistory } from './api';
import { ChangeTable } from './HistoryEntry';
import {
  actorLabel,
  changeRows,
  entityLabel,
  eventSummary,
  eventItemIds,
  groupByDay,
  TYPE_FILTERS,
  typeFilter,
  type ChangeRow,
} from './historyModel';
import type { AuditEventOut } from './types';
import { useNameLookups } from './useNameLookups';

const ALL = 'all';

export function ActivityTab() {
  const { projectId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const type = typeFilter(params.get('type'));
  const sheetId = params.get('sheet');
  const person = params.get('person');
  useHistoryAutoRefresh();

  const sheets = useSheets(projectId);
  const people = useHistoryPeople(projectId);
  const history = useProjectHistory(projectId, {
    entityType: type.types,
    sheetId,
    actor: person,
  });
  const events = useMemo(() => history.data?.pages.flat() ?? [], [history.data]);
  const groups = useMemo(() => groupByDay(events), [events]);
  const sheetIds = useMemo(() => new Set((sheets.data ?? []).map((s) => s.id)), [sheets.data]);
  const filtered = type.types !== null || Boolean(sheetId) || Boolean(person);

  const setFilter = (key: string, value: string) =>
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        if (value === ALL) next.delete(key);
        else next.set(key, value);
        return next;
      },
      { replace: true },
    );

  const sheetOptions: SelectOption[] = [
    { value: ALL, label: 'All sheets' },
    ...(sheets.data ?? []).map((s) => ({
      value: s.id,
      label: s.title ? `${sheetLabel(s)} · ${displayTitle(s.title)}` : sheetLabel(s),
      textValue: sheetLabel(s),
    })),
  ];
  const personOptions: SelectOption[] = [
    { value: ALL, label: 'Everyone' },
    ...(people.data ?? []).map((p) => ({
      value: p.actor_id ?? p.actor_name,
      label: actorLabel(p),
      description: `${p.events} ${p.events === 1 ? 'change' : 'changes'}`,
    })),
  ];

  const links = (event: AuditEventOut) => {
    // Links only for sheets still in the project (known once the sheet list is in).
    const live = event.sheet_id != null && sheets.data != null && sheetIds.has(event.sheet_id);
    const ids = live ? eventItemIds(event) : [];
    return {
      sheetHref: live ? `/projects/${projectId}/sheets/${event.sheet_id}` : null,
      drawingHref:
        ids.length > 0 && event.sheet_id
          ? highlightHref(projectId, event.sheet_id, ids, {
              label: eventSummary(event),
              source: 'activity',
            })
          : null,
    };
  };

  const clearFilters = () => setParams({}, { replace: true });

  return (
    <section aria-labelledby="activity-title" className="flex flex-col gap-6">
      <SectionHeader
        title={<span id="activity-title">Activity</span>}
        description="Every change to this project, newest first: who changed what, and when."
      />
      <div
        className="flex flex-wrap items-center gap-2"
        role="toolbar"
        aria-label="Filter activity"
      >
        <Select
          aria-label="Type of change"
          value={type.value}
          onValueChange={(v) => setFilter('type', v)}
          options={TYPE_FILTERS.map((f) => ({ value: f.value, label: f.label }))}
          className="w-48"
        />
        <Select
          aria-label="Sheet"
          value={sheetId ?? ALL}
          onValueChange={(v) => setFilter('sheet', v)}
          options={sheetOptions}
          className="w-52"
        />
        <Select
          aria-label="Person"
          value={person ?? ALL}
          onValueChange={(v) => setFilter('person', v)}
          options={personOptions}
          className="w-44"
        />
        {filtered ? (
          <Button variant="ghost" onClick={clearFilters}>
            Clear filters
          </Button>
        ) : null}
      </div>

      {/* The rows' sheet links and "Show on drawing" lines depend on the sheet list: the
          skeleton stays until it is in (or failed), so no row grows a line after it lands. */}
      {history.isPending || sheets.isPending ? (
        <ActivitySkeleton />
      ) : history.isError ? (
        <ErrorPanel
          title="Couldn’t load the activity"
          error={history.error}
          onRetry={() => void history.refetch()}
          showHomeLink={false}
        />
      ) : events.length === 0 ? (
        <EmptyState
          variant="section"
          icon={filtered ? <SearchX /> : <History />}
          title={filtered ? 'No changes match these filters' : 'No activity yet'}
          description={
            filtered
              ? 'Try another sheet, person or type of change.'
              : 'Uploads, edits on the drawings and approvals appear here as they happen.'
          }
          action={filtered ? <Button onClick={clearFilters}>Clear filters</Button> : undefined}
          className="py-16"
        />
      ) : (
        <div className="flex flex-col gap-6">
          {groups.map((group) => (
            <section
              key={group.key}
              aria-label={group.label}
              className="rounded-md border border-line bg-surface"
            >
              <h3 className="sticky top-topbar z-[1] flex items-center justify-between rounded-t-md border-b border-line bg-subtle/95 px-4 py-2 text-xs font-semibold text-ink-muted backdrop-blur">
                {group.label}
                <span className="num font-normal text-ink-subtle">
                  {formatInteger(group.events.length)}{' '}
                  {group.events.length === 1 ? 'change' : 'changes'}
                </span>
              </h3>
              <ol className="divide-y divide-line">
                {group.events.map((event) => (
                  <ActivityRow key={event.id} event={event} {...links(event)} />
                ))}
              </ol>
            </section>
          ))}
          {history.hasNextPage ? (
            <Button
              variant="secondary"
              className="self-center"
              loading={history.isFetchingNextPage}
              onClick={() => void history.fetchNextPage()}
            >
              Show older activity
            </Button>
          ) : (
            <p className="text-center text-xs text-ink-subtle">That’s everything.</p>
          )}
        </div>
      )}
    </section>
  );
}

/** Before → after rows short enough to read on the line under the summary. */
const INLINE_ROWS = 2;
const INLINE_CHARS = 28;

function isShort(rows: ChangeRow[]): boolean {
  return (
    rows.length <= INLINE_ROWS &&
    rows.every((r) => (r.before ?? '').length + (r.after ?? '').length <= INLINE_CHARS)
  );
}

function InlineChanges({ rows }: { rows: ChangeRow[] }) {
  return (
    <dl className="mt-0.5 flex flex-wrap gap-x-4 gap-y-0.5 text-xs">
      {rows.map((row) => (
        <div key={row.label} className="flex min-w-0 items-baseline gap-1.5">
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

/**
 * The summary around the first whole-word mention of the sheet's label ("Marked ", " as
 * reviewed"), or null when the summary doesn't name it.
 */
function splitAtLabel(summary: string, label: string): [string, string] | null {
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = new RegExp(`(^|[^\\w.])${escaped}(?![\\w])`).exec(summary);
  if (!match) return null;
  const start = match.index + match[1]!.length;
  return [summary.slice(0, start), summary.slice(start + label.length)];
}

/** The entry's sheet: a link to it, or plain text once the sheet is gone from the project. */
function SheetLink({
  label,
  href,
  inline = false,
}: {
  label: string;
  href: string | null;
  /** Inside the summary sentence: the sentence's size, not the small trailing tag. */
  inline?: boolean;
}) {
  return href ? (
    <Link
      to={href}
      className={cn(
        'focus-ring num rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline',
        !inline && 'text-xs',
      )}
    >
      {label}
    </Link>
  ) : (
    <span
      className={cn('num', inline ? 'text-ink' : 'text-xs text-ink-subtle')}
      title="This sheet is no longer in the project"
    >
      {label}
    </span>
  );
}

/** One change on one line: icon, what happened (with its sheet), who and when. */
function ActivityRow({
  event,
  sheetHref,
  drawingHref,
}: {
  event: AuditEventOut;
  sheetHref: string | null;
  drawingHref: string | null;
}) {
  const names = useNameLookups();
  const rows = useMemo(() => changeRows(event, names, null), [event, names]);
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const Icon = ACTION_ICONS[event.action] ?? ACTION_ICONS.update;
  const count = event.item_count > 1 ? event.item_count : 0;
  const inline = rows.length > 0 && isShort(rows);
  const hasDetails = rows.length > 0 && !inline;
  const summary = eventSummary(event);
  const summaryParts = event.sheet_label ? splitAtLabel(summary, event.sheet_label) : null;

  return (
    <li className="group/row flex gap-3 px-4 py-2.5 transition-colors duration-fast hover:bg-subtle/60">
      <span
        className={cn(
          'mt-px flex size-6 shrink-0 items-center justify-center rounded-full border border-line bg-surface [&_svg]:size-3.5',
          ACTION_TONES[event.action] ?? 'text-ink-subtle',
        )}
        aria-hidden="true"
      >
        <Icon />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <p className="min-w-0 break-words text-sm text-ink">
            <span className="sr-only">{entityLabel(event.entity_type)}: </span>
            {summaryParts ? (
              // "Marked M1.0 as reviewed": the sheet named in the summary is the link to it.
              <>
                {summaryParts[0]}
                <SheetLink label={event.sheet_label!} href={sheetHref} inline />
                {summaryParts[1]}
              </>
            ) : (
              summary
            )}
          </p>
          {event.sheet_label && !summaryParts ? (
            <SheetLink label={event.sheet_label} href={sheetHref} />
          ) : null}
          {count ? <span className="num text-xs text-ink-subtle">{count} items</span> : null}
        </div>
        {inline ? <InlineChanges rows={rows} /> : null}
        {hasDetails || drawingHref ? (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs">
            {hasDetails ? (
              <button
                type="button"
                // Named after its entry ("Details: Changed 3 items on M1.0"), the visible word
                // first, so a list of buttons doesn't read "Details" eight times.
                aria-label={`Details: ${summary}`}
                aria-expanded={open}
                aria-controls={open ? detailsId : undefined}
                onClick={() => setOpen((o) => !o)}
                className="focus-ring -ml-0.5 inline-flex items-center gap-0.5 rounded-sm font-medium text-ink-muted hover:text-ink"
              >
                <ChevronRight
                  aria-hidden="true"
                  className={cn(
                    'size-3.5 transition-transform duration-base motion-reduce:transition-none ease-out',
                    open && 'rotate-90',
                  )}
                />
                Details
              </button>
            ) : null}
            {drawingHref ? (
              <Link
                to={drawingHref}
                aria-label={`Show on drawing: ${summary}`}
                className="focus-ring inline-flex items-center gap-1 rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline [&_svg]:size-3.5"
              >
                <Eye aria-hidden="true" />
                Show on drawing
              </Link>
            ) : null}
          </div>
        ) : null}
        {hasDetails && open ? (
          <div id={detailsId} className="duration-base animate-in fade-in-0 slide-in-from-top-1">
            <ChangeTable rows={rows} className="mt-2 max-w-xl" />
          </div>
        ) : null}
      </div>
      <div className="flex shrink-0 items-baseline gap-3 text-xs">
        <span
          title={actorLabel(event)}
          className="hidden max-w-48 truncate font-medium text-ink-muted sm:inline"
        >
          {actorLabel(event)}
        </span>
        <time
          dateTime={event.created_at}
          title={formatDateTime(event.created_at)}
          className="num w-20 text-right text-ink-subtle"
        >
          {formatRelativeDate(event.created_at)}
        </time>
      </div>
    </li>
  );
}

function ActivitySkeleton() {
  return (
    <div
      className="overflow-hidden rounded-md border border-line bg-surface"
      aria-busy="true"
      aria-label="Loading activity"
    >
      <div className="border-b border-line bg-subtle px-4 py-2.5">
        <Skeleton className="h-3 w-16" />
      </div>
      {Array.from({ length: 7 }, (_, i) => (
        <div
          key={i}
          className="flex items-center gap-3 border-b border-line px-4 py-3 last:border-0"
        >
          <Skeleton className="size-6 rounded-full" />
          <Skeleton
            className={cn('h-3.5', i % 3 === 0 ? 'w-1/2' : i % 3 === 1 ? 'w-2/5' : 'w-3/5')}
          />
          <div className="flex-1" />
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-3 w-14" />
        </div>
      ))}
    </div>
  );
}
