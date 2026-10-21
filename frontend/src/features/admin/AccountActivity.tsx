/**
 * "Account changes" on the Users page: who added, changed, reset or deactivated which
 * account, and when (`GET /api/users/history`, admins only). Newest first; older entries on
 * request. Passwords are never part of the history.
 */
import { History } from 'lucide-react';
import { useMemo } from 'react';

import { Button, Skeleton } from '@/components/ui';
import { HistoryEntry } from '@/features/history/HistoryEntry';

import { useAccountHistory } from './api';

export function AccountActivity() {
  const query = useAccountHistory();
  const events = useMemo(() => query.data?.pages.flat() ?? [], [query.data]);

  return (
    <section
      aria-labelledby="account-activity"
      className="rounded-md border border-line bg-surface"
    >
      <div className="border-b border-line px-4 py-3">
        <h2 id="account-activity" className="text-base font-semibold text-ink">
          Account changes
        </h2>
        <p className="text-sm text-ink-muted">
          Accounts added, roles changed, passwords reset, and accounts deactivated or reactivated.
        </p>
      </div>
      <div className="px-4">
        {query.isPending ? (
          <div className="flex flex-col gap-2 py-4" aria-busy="true" aria-label="Loading">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        ) : query.isError ? (
          <p className="py-4 text-sm text-ink-subtle">
            The account changes couldn’t be loaded.{' '}
            <button
              type="button"
              className="focus-ring rounded-sm font-medium text-accent-fg hover:underline"
              onClick={() => void query.refetch()}
            >
              Try again
            </button>
          </p>
        ) : events.length === 0 ? (
          <p className="flex items-center gap-2 py-4 text-sm text-ink-subtle">
            <History className="size-4" aria-hidden="true" />
            No account changes yet.
          </p>
        ) : (
          <ol className="divide-y divide-line" aria-label="Account changes">
            {events.map((event) => (
              <HistoryEntry key={event.id} event={event} />
            ))}
          </ol>
        )}
        {query.hasNextPage ? (
          <Button
            variant="ghost"
            size="sm"
            className="-ml-2 mb-3"
            loading={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            Show older changes
          </Button>
        ) : null}
      </div>
    </section>
  );
}
