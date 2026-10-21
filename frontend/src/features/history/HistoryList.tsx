/**
 * Compact history lists for the viewer inspector: one item's changes, or everything that
 * happened on a sheet. Newest first; "Show older" pages back.
 */
import { History } from 'lucide-react';
import { useMemo } from 'react';

import { Button, Skeleton } from '@/components/ui';

import { useHistoryAutoRefresh, useSheetHistory } from './api';
import { HistoryEntry } from './HistoryEntry';

const PAGE = 5;

export interface HistoryListProps {
  sheetId: string;
  /** One item's history; omit for the whole sheet. */
  itemId?: string | null;
  /** Text when there is nothing yet. */
  emptyText?: string;
}

export function HistoryList({ sheetId, itemId = null, emptyText }: HistoryListProps) {
  useHistoryAutoRefresh();
  const query = useSheetHistory(sheetId, itemId, PAGE);
  const events = useMemo(() => query.data?.pages.flat() ?? [], [query.data]);

  if (query.isPending) {
    return (
      <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading history">
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    );
  }
  if (query.isError) {
    return (
      <p className="text-xs text-ink-subtle">
        The history couldn’t be loaded.{' '}
        <button
          type="button"
          className="focus-ring rounded-sm font-medium text-accent-fg hover:underline"
          onClick={() => void query.refetch()}
        >
          Try again
        </button>
      </p>
    );
  }
  if (events.length === 0) {
    return (
      <p className="flex items-center gap-2 text-xs text-ink-subtle">
        <History className="size-3.5" aria-hidden="true" />
        {emptyText ?? 'No changes yet.'}
      </p>
    );
  }
  return (
    <div>
      <ol
        className="-my-2 divide-y divide-line"
        aria-label={itemId ? 'Item history' : 'Sheet history'}
      >
        {events.map((event) => (
          <HistoryEntry key={event.id} event={event} itemId={itemId} compact />
        ))}
      </ol>
      {query.hasNextPage ? (
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2 mt-2"
          loading={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          Show older changes
        </Button>
      ) : null}
    </div>
  );
}
