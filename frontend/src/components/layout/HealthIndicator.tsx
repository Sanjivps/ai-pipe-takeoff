import { RefreshCw, Sparkles } from 'lucide-react';

import { Button } from '@/components/ui/Button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover';
import { Tooltip } from '@/components/ui/Tooltip';
import { useAuth } from '@/features/auth/auth-context';
import { cn } from '@/lib/cn';

import { HEALTH_LABELS, useHealthState } from './health';

/**
 * Server status in the top bar. Quiet when all is well (a small AI-assist icon with details
 * on click); a red "Server offline" pill when the server can't be reached.
 */
export function HealthIndicator({ className }: { className?: string }) {
  const { state, health } = useHealthState();
  const isAdmin = useAuth()?.isAdmin ?? false;
  // Hold the 32px slot while the first check runs, so the search button doesn't shift.
  if (state === 'checking') {
    return <span aria-hidden="true" className={cn('inline-block size-8', className)} />;
  }
  const label = HEALTH_LABELS[state];
  const offline = state === 'offline';

  const trigger = (
    <PopoverTrigger
      className={cn(
        'focus-ring inline-flex h-8 items-center gap-2 rounded text-sm transition-colors duration-fast',
        offline
          ? 'border border-danger/25 bg-danger-subtle px-2.5 font-medium text-danger-fg hover:bg-danger/10'
          : 'w-8 justify-center text-ink-subtle hover:bg-muted hover:text-ink data-[state=open]:bg-muted',
        className,
      )}
      aria-label={`Server status: ${label}`}
    >
      {offline ? (
        <>
          <span aria-hidden="true" className="size-2 rounded-full bg-danger" />
          <span>{label}</span>
        </>
      ) : (
        <Sparkles aria-hidden="true" className={cn('size-4', state === 'ai-off' && 'opacity-60')} />
      )}
    </PopoverTrigger>
  );

  return (
    <Popover>
      {offline ? trigger : <Tooltip content={label}>{trigger}</Tooltip>}
      <PopoverContent align="end" className="w-80" aria-label="Server status">
        {offline ? (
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
        ) : (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium text-ink">
              {state === 'ai-on' ? 'AI assist is on' : 'AI assist is off'}
            </p>
            <p className="text-sm text-ink-muted">
              {state === 'ai-on'
                ? 'Drawings are analyzed from their linework and text. Legends, fixture schedules and unclear labels are also read with AI assist.'
                : // Same wording as the AI assist section in project settings.
                  `Drawings are analyzed from their linework and text as usual. Reading legends and schedules with AI assist is off on this server. ${
                    isAdmin
                      ? 'It needs to be turned on where the server runs; project settings show what to change.'
                      : 'Whoever runs the server can turn it on.'
                  }`}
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
