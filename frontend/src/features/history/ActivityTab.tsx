/**
 * Route `/projects/:projectId/activity`: everything that changed in the project, newest
 * first — who did what and when, in plain sentences, with the values before → after.
 * Filters (type of change, sheet, person) live in the URL so a filtered view can be shared.
 */
import { History, SearchX } from 'lucide-react';
import { useMemo } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';

import { useSheets } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import { ErrorPanel } from '@/components/layout';
import { Button, EmptyState, Select, Skeleton, type SelectOption } from '@/components/ui';

import { highlightHref } from '@/features/viewer/lib/highlight';

import { useHistoryAutoRefresh, useHistoryPeople, useProjectHistory } from './api';
import { HistoryEntry } from './HistoryEntry';
import { eventItemIds, groupByDay, TYPE_FILTERS, typeFilter } from './historyModel';
import type { AuditEventOut } from './types';

const ALL = 'all';

function sheetLabel(sheet: SheetOut): string {
  return sheet.sheet_number ?? `Page ${sheet.page_index + 1}`;
}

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
      label: s.title ? `${sheetLabel(s)} · ${s.title}` : sheetLabel(s),
      textValue: sheetLabel(s),
    })),
  ];
  const personOptions: SelectOption[] = [
    { value: ALL, label: 'Everyone' },
    ...(people.data ?? []).map((p) => ({
      value: p.actor_id ?? p.actor_name,
      label: p.actor_name,
      description: `${p.events} ${p.events === 1 ? 'change' : 'changes'}`,
    })),
  ];

  const links = (event: AuditEventOut) => {
    const live = event.sheet_id != null && sheetIds.has(event.sheet_id);
    const ids = live ? eventItemIds(event) : [];
    return {
      sheetHref: live ? `/projects/${projectId}/sheets/${event.sheet_id}` : null,
      drawingHref:
        ids.length > 0 && event.sheet_id
          ? highlightHref(projectId, event.sheet_id, ids, {
              label: event.summary,
              source: 'activity',
            })
          : null,
    };
  };

  return (
    <section aria-labelledby="activity-title" className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="activity-title" className="text-2xl font-semibold text-ink">
            Activity
          </h2>
          <p className="mt-0.5 text-sm text-ink-muted">
            Every change to this project, newest first: who changed what, and when.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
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
            className="w-48"
          />
          <Select
            aria-label="Person"
            value={person ?? ALL}
            onValueChange={(v) => setFilter('person', v)}
            options={personOptions}
            className="w-44"
            align="end"
          />
          {filtered ? (
            <Button variant="ghost" onClick={() => setParams({}, { replace: true })}>
              Clear filters
            </Button>
          ) : null}
        </div>
      </div>

      {history.isPending ? (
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
          icon={filtered ? <SearchX /> : <History />}
          title={filtered ? 'No changes match these filters' : 'No activity yet'}
          description={
            filtered
              ? 'Try another sheet, person or type of change.'
              : 'Uploads, analysis, corrections on the drawings, scale changes and approvals are listed here as they happen.'
          }
          action={
            filtered ? (
              <Button onClick={() => setParams({}, { replace: true })}>Clear filters</Button>
            ) : undefined
          }
          className="rounded-md border border-dashed border-line-strong bg-surface"
        />
      ) : (
        <div className="flex flex-col gap-4">
          {groups.map((group) => (
            <section
              key={group.key}
              aria-label={group.label}
              className="rounded-md border border-line bg-surface"
            >
              <h3 className="border-b border-line bg-subtle px-4 py-2 text-sm font-semibold text-ink">
                {group.label}
              </h3>
              <ol className="divide-y divide-line px-4">
                {group.events.map((event) => (
                  <HistoryEntry key={event.id} event={event} showSheet {...links(event)} />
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

function ActivitySkeleton() {
  return (
    <div
      className="flex flex-col gap-3 rounded-md border border-line bg-surface p-4"
      aria-busy="true"
      aria-label="Loading activity"
    >
      {Array.from({ length: 6 }, (_, i) => (
        <div key={i} className="flex items-start gap-3">
          <Skeleton className="size-7 rounded-full" />
          <div className="flex flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-3 w-40" />
          </div>
        </div>
      ))}
    </div>
  );
}
