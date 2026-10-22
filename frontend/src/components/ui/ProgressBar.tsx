import { cn } from '@/lib/cn';

export interface ProgressBarProps {
  /** 0..1, or `null` for indeterminate. */
  value: number | null;
  /** Accessible name, e.g. "Uploading drawings.pdf". */
  label: string;
  size?: 'sm' | 'md';
  tone?: 'accent' | 'success' | 'danger';
  className?: string;
}

const toneClass = { accent: 'bg-accent', success: 'bg-success', danger: 'bg-danger' } as const;

/** Thin horizontal progress indicator. */
export function ProgressBar({
  value,
  label,
  size = 'sm',
  tone = 'accent',
  className,
}: ProgressBarProps) {
  const pct = value == null ? null : Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct ?? undefined}
      className={cn(
        // Forced colors: an outlined track with a Highlight fill, instead of nothing.
        'relative w-full overflow-hidden rounded-full bg-muted forced-colors:border forced-colors:border-[CanvasText]',
        size === 'sm' ? 'h-1' : 'h-1.5',
        className,
      )}
    >
      {pct == null ? (
        <div
          className={cn(
            'absolute inset-y-0 w-2/5 animate-indeterminate rounded-full forced-colors:bg-[Highlight] forced-colors:forced-color-adjust-none',
            toneClass[tone],
          )}
        />
      ) : (
        <div
          className={cn(
            'h-full rounded-full transition-[width] duration-300 ease-out forced-colors:bg-[Highlight] forced-colors:forced-color-adjust-none',
            toneClass[tone],
          )}
          style={{ width: `${pct}%` }}
        />
      )}
    </div>
  );
}
