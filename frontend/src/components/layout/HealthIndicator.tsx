import { RefreshCw } from 'lucide-react';

import { Button } from '@/components/ui/Button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover';
import { cn } from '@/lib/cn';

import { HEALTH_LABELS, useHealthState } from './health';

/**
 * Server status in the top bar, shown only when it needs attention: a red "Server offline"
 * pill when the server can't be reached. AI assist and the server version live in the
 * account menu (`ServerStatusNote`) and in project settings, not as a permanent top-bar icon
 * that reads as an AI feature nobody in the browser can turn on.
 */
export function HealthIndicator({ className }: { className?: string }) {
  const { state, health } = useHealthState();
  if (state !== 'offline') return null;
  const label = HEALTH_LABELS[state];

  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          'focus-ring inline-flex h-8 items-center gap-2 rounded border border-danger/25 bg-danger-subtle px-2.5 text-sm font-medium text-danger-fg transition-colors duration-fast animate-in fade-in-0 hover:bg-danger/10',
          className,
        )}
        aria-label={`Server status: ${label}`}
      >
        <span aria-hidden="true" className="size-2 rounded-full bg-danger" />
        <span>{label}</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80" aria-label="Server status">
        <div className="flex flex-col gap-3">
          <div>
            <p className="text-sm font-medium text-ink">Can’t reach the server</p>
            <p className="mt-1 text-sm text-ink-muted">
              Changes won’t save until it’s back. This page reconnects on its own.
            </p>
          </div>
          <Button
            size="sm"
            leftIcon={<RefreshCw />}
            loading={health.isFetching}
            onClick={() => void health.refetch()}
            className="self-start"
          >
            Retry now
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

/**
 * One quiet line for the foot of the account menu: whether AI assist is on for this server,
 * and the server version ("AI assist off · Version 0.9.0"). Nothing while the first check runs.
 */
export function ServerStatusNote({ className }: { className?: string }) {
  const { state, health } = useHealthState();
  if (state === 'checking') return null;
  const version = health.data?.version;
  return (
    <p className={cn('px-2 py-1.5 text-xs text-ink-subtle', className)}>
      {HEALTH_LABELS[state]}
      {version ? <span className="num">{` · Version ${version}`}</span> : null}
    </p>
  );
}
