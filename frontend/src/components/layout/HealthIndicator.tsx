import { RefreshCw } from 'lucide-react';

import { useHealth } from '@/api/hooks';
import { Button } from '@/components/ui/Button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover';
import { cn } from '@/lib/cn';

export type HealthState = 'checking' | 'offline' | 'ai-on' | 'ai-off';

const LABELS: Record<HealthState, { short: string; dot: string }> = {
  checking: { short: 'Connecting', dot: 'bg-ink-faint' },
  offline: { short: 'Server offline', dot: 'bg-danger' },
  'ai-on': { short: 'AI assist on', dot: 'bg-success' },
  'ai-off': { short: 'AI assist off', dot: 'bg-ink-faint' },
};

/** Server reachability + whether vision-LLM assists are available. */
export function HealthIndicator({ className }: { className?: string }) {
  const health = useHealth();
  const state: HealthState = health.isError
    ? 'offline'
    : !health.data
      ? 'checking'
      : health.data.llm_available
        ? 'ai-on'
        : 'ai-off';
  const label = LABELS[state];

  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          'focus-ring inline-flex h-7 items-center gap-2 rounded px-2 text-sm text-ink-muted hover:bg-muted hover:text-ink',
          className,
        )}
        aria-label={`Server status: ${label.short}`}
      >
        <span
          aria-hidden="true"
          className={cn('size-2 rounded-full', label.dot, state === 'checking' && 'animate-pulse')}
        />
        <span className="hidden sm:inline">{label.short}</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80" aria-label="Server status">
        {state === 'offline' ? (
          <div className="flex flex-col gap-3">
            <div>
              <p className="text-sm font-medium text-ink">Can’t reach the server</p>
              <p className="mt-1 text-sm text-ink-muted">
                Start the backend on port 8000. This page reconnects automatically.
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
        ) : state === 'checking' ? (
          <p className="text-sm text-ink-muted">Checking the server…</p>
        ) : (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium text-ink">
              {state === 'ai-on' ? 'AI assist is on' : 'AI assist is off'}
            </p>
            <p className="text-sm text-ink-muted">
              {state === 'ai-on'
                ? 'Legends, fixture schedules and unclear labels are also read by a vision model.'
                : 'Detection from vector drawings works as usual. To also read legends and schedules with a vision model, set ANTHROPIC_API_KEY on the server.'}
            </p>
            <p className="num text-xs text-ink-subtle">
              Server version {health.data?.version ?? '—'}
            </p>
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}
