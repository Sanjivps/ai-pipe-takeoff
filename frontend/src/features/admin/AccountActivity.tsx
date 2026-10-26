/**
 * "Activity" on the Users page: the install-wide history (`GET /api/users/history`, admins
 * only) — who added, changed, reset or deactivated which account; sign-ins, sign-outs, failed
 * sign-ins and lockouts; and deleted projects (kept after the project and its own history are
 * gone). A compact timeline, newest first, filtered by kind: one line per event with the
 * before → after values behind "Details", the latest few shown and more on request. Passwords
 * are never part of the history.
 */
import { ChevronRight, History, Pencil, UserPlus, type LucideIcon } from 'lucide-react';
import { useId, useMemo, useState } from 'react';

import { SectionHeader } from '@/components/layout';
import { Button, SegmentedControl, Skeleton } from '@/components/ui';
import { ACTION_ICONS, ACTION_TONES } from '@/features/history/actionIcons';
import { ChangeTable } from '@/features/history/HistoryEntry';
import { actorLabel, changeRows, entityLabel, eventSummary } from '@/features/history/historyModel';
import type { AuditAction, AuditEventOut } from '@/features/history/types';
import { useNameLookups } from '@/features/history/useNameLookups';
import { cn } from '@/lib/cn';
import { formatDateTime, formatRelativeDate } from '@/lib/format';

import { type ActivityKind, useAccountHistory } from './api';

/** Changes shown before "Show more". */
const FIRST = 5;
/** Changes added by each "Show more". */
const STEP = 15;

/** Account and sign-in icons; a deleted project uses the history's delete icon and tone. */
const ICONS: Partial<Record<AuditAction, LucideIcon>> = {
  ...ACTION_ICONS,
  create: UserPlus,
  update: Pencil,
};

const TONES: Partial<Record<AuditAction, string>> = {
  ...ACTION_TONES,
  create: 'text-accent',
};

const KINDS: { value: ActivityKind; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'accounts', label: 'Accounts' },
  { value: 'sign_ins', label: 'Sign-ins' },
  { value: 'projects', label: 'Deleted projects' },
];

const EMPTY: Record<ActivityKind, string> = {
  all: 'No activity yet.',
  accounts: 'No account changes yet.',
  sign_ins: 'No sign-ins recorded yet.',
  projects: 'No projects deleted.',
};

/**
 * `hidden`: fetched but not shown yet (the Users page keeps it out until its table has its
 * rows, so the section doesn't move down when they land).
 */
export function AccountActivity({ hidden = false }: { hidden?: boolean }) {
  const [kind, setKind] = useState<ActivityKind>('all');
  const query = useAccountHistory(true, kind);
  const events = useMemo(() => query.data?.pages.flat() ?? [], [query.data]);
  const [limit, setLimit] = useState(FIRST);
  const visible = events.slice(0, limit);
  const more = events.length > limit || query.hasNextPage;

  const showMore = () => {
    const next = limit === FIRST ? FIRST + STEP : limit + STEP;
    setLimit(next);
    if (next > events.length && query.hasNextPage) void query.fetchNextPage();
  };

  if (hidden) return null;
  return (
    <section aria-labelledby="account-activity" className="flex flex-col gap-3">
      <SectionHeader
        title={<span id="account-activity">Activity</span>}
        description="Accounts added or changed, sign-ins and failed sign-ins, and deleted projects."
        actions={
          <SegmentedControl
            aria-label="Show"
            size="sm"
            value={kind}
            onValueChange={(next) => {
              setKind(next);
              setLimit(FIRST);
            }}
            options={KINDS}
          />
        }
      />
      <div className="rounded-md border border-line bg-surface">
        {query.isPending ? (
          // The loaded list's first rows (one line each, as many as it shows at first), so
          // nothing moves when it lands.
          <ul className="divide-y divide-line" aria-busy="true" aria-label="Loading">
            {Array.from({ length: FIRST }, (_, i) => (
              <li key={i} className="flex h-11 items-center gap-3 px-4" aria-hidden="true">
                <Skeleton className="size-6 shrink-0 rounded-full" />
                <Skeleton className={cn('h-3.5', i % 2 ? 'w-1/3' : 'w-1/2')} />
              </li>
            ))}
          </ul>
        ) : query.isError ? (
          <p className="px-4 py-4 text-sm text-ink-muted">
            Couldn’t load the activity.{' '}
            <button
              type="button"
              className="focus-ring rounded-sm font-medium text-accent-fg hover:underline"
              onClick={() => void query.refetch()}
            >
              Try again
            </button>
          </p>
        ) : events.length === 0 ? (
          <p className="flex items-center gap-2 px-4 py-4 text-sm text-ink-muted">
            <History className="size-4 text-ink-subtle" aria-hidden="true" />
            {EMPTY[kind]}
          </p>
        ) : (
          <>
            <ol className="divide-y divide-line" aria-label="Activity">
              {visible.map((event) => (
                <AccountChange key={event.id} event={event} />
              ))}
            </ol>
            {more ? (
              <div className="border-t border-line px-2 py-1.5">
                <Button
                  variant="ghost"
                  size="sm"
                  loading={query.isFetchingNextPage}
                  onClick={showMore}
                >
                  Show older activity
                </Button>
              </div>
            ) : null}
          </>
        )}
      </div>
    </section>
  );
}

function AccountChange({ event }: { event: AuditEventOut }) {
  const names = useNameLookups();
  const rows = useMemo(() => changeRows(event, names), [event, names]);
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const Icon = ICONS[event.action] ?? Pencil;

  return (
    <li className="px-4 py-2.5">
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className={cn(
            'flex size-6 shrink-0 items-center justify-center rounded-full border border-line bg-surface',
            TONES[event.action] ?? 'text-ink-subtle',
          )}
        >
          <Icon className="size-3.5" />
        </span>
        <p className="min-w-0 flex-1 text-sm text-ink">
          <span className="sr-only">{entityLabel(event.entity_type)}: </span>
          {eventSummary(event)}
        </p>
        <p className="hidden shrink-0 items-center gap-1.5 text-xs text-ink-muted sm:flex">
          <span className="font-medium">{actorLabel(event)}</span>
          <span aria-hidden="true" className="text-ink-faint">
            ·
          </span>
          <time dateTime={event.created_at} title={formatDateTime(event.created_at)}>
            {formatRelativeDate(event.created_at)}
          </time>
        </p>
        {rows.length > 0 ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((v) => !v)}
            className="focus-ring -mr-1.5 inline-flex h-6 shrink-0 items-center gap-0.5 rounded px-1.5 text-xs font-medium text-ink-muted transition-colors duration-fast hover:bg-muted hover:text-ink"
          >
            Details
            <ChevronRight
              className={cn(
                'size-3.5 transition-transform duration-fast motion-reduce:transition-none',
                open && 'rotate-90',
              )}
              aria-hidden="true"
            />
          </button>
        ) : (
          <span className="w-[58px] shrink-0" aria-hidden="true" />
        )}
      </div>
      {rows.length > 0 ? (
        <div
          id={detailsId}
          hidden={!open}
          className="ml-9 mt-2 max-w-xl duration-fast animate-in fade-in-0"
        >
          <ChangeTable rows={rows} />
        </div>
      ) : null}
    </li>
  );
}
