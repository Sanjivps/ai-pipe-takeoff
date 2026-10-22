import { Check } from 'lucide-react';
import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { Spinner } from './Spinner';
import { STATUS_SPECS, type Status } from './status';

export type BadgeTone = 'neutral' | 'accent' | 'info' | 'success' | 'warning' | 'danger';

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
  size?: 'sm' | 'md';
  /** Leading status dot in the tone color. */
  dot?: boolean;
  /** Leading icon (14px). */
  icon?: ReactNode;
  /** Outline instead of tinted fill: attributes and low-emphasis metadata ("Vector", "CAD"). */
  outline?: boolean;
}

const tones: Record<BadgeTone, { fill: string; outline: string; dot: string }> = {
  neutral: {
    fill: 'bg-muted text-ink-muted ring-1 ring-inset ring-ink/[0.06]',
    outline: 'border-line-strong text-ink-muted',
    dot: 'bg-ink-faint',
  },
  accent: {
    fill: 'bg-accent-subtle text-accent-fg ring-1 ring-inset ring-accent/15',
    outline: 'border-accent-muted text-accent-fg',
    dot: 'bg-accent',
  },
  info: {
    fill: 'bg-info-subtle text-info-fg ring-1 ring-inset ring-info/15',
    outline: 'border-info/30 text-info-fg',
    dot: 'bg-info',
  },
  success: {
    fill: 'bg-success-subtle text-success-fg ring-1 ring-inset ring-success/20',
    outline: 'border-success/30 text-success-fg',
    dot: 'bg-success',
  },
  warning: {
    fill: 'bg-warning-subtle text-warning-fg ring-1 ring-inset ring-warning/20',
    outline: 'border-warning/30 text-warning-fg',
    dot: 'bg-warning',
  },
  danger: {
    fill: 'bg-danger-subtle text-danger-fg ring-1 ring-inset ring-danger/15',
    outline: 'border-danger/30 text-danger-fg',
    dot: 'bg-danger',
  },
};

/** Compact status/metadata label. Color is always paired with text. */
export function Badge({
  tone = 'neutral',
  size = 'sm',
  dot = false,
  icon,
  outline = false,
  className,
  children,
  ...rest
}: BadgeProps) {
  const t = tones[tone];
  return (
    <span
      className={cn(
        // A border on every variant (transparent on the tinted ones, whose edge is a ring) so
        // forced colors (Windows High Contrast) still outlines the badge.
        'inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded border font-medium [&_svg]:size-3.5 [&_svg]:shrink-0',
        size === 'sm' ? 'h-5 px-1.5 text-xs' : 'h-6 px-2 text-sm',
        outline ? cn('bg-surface', t.outline) : cn('border-transparent', t.fill),
        className,
      )}
      {...rest}
    >
      {dot ? (
        <span
          aria-hidden="true"
          className={cn('size-1.5 shrink-0 rounded-full forced-color-adjust-none', t.dot)}
        />
      ) : null}
      {icon}
      {children}
    </span>
  );
}

export interface StatusBadgeProps extends Omit<BadgeProps, 'tone' | 'dot' | 'icon' | 'outline'> {
  status: Status;
  /** Override the standard label (keep the meaning: "Analysis failed", "3 need review"). */
  children?: ReactNode;
}

/** Status pill with the fixed tone, mark and label for `status`. */
export function StatusBadge({ status, children, ...rest }: StatusBadgeProps) {
  const spec = STATUS_SPECS[status];
  const mark = spec.mark ?? 'dot';
  return (
    <Badge
      tone={spec.tone}
      dot={mark === 'dot'}
      outline={mark === 'outline'}
      icon={
        mark === 'check' ? (
          <Check aria-hidden="true" strokeWidth={2.25} />
        ) : mark === 'spinner' ? (
          <Spinner size="xs" />
        ) : undefined
      }
      data-status={status}
      {...rest}
    >
      {children ?? spec.label}
    </Badge>
  );
}

/** Small rounded count next to a label (tabs, filters): `Sheets 12`. */
export function CountBadge({
  count,
  tone = 'neutral',
  className,
}: {
  count: number;
  tone?: 'neutral' | 'accent' | 'warning';
  className?: string;
}) {
  return (
    <span
      className={cn(
        'num inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full border border-transparent px-1.5 text-2xs font-medium',
        tone === 'neutral' && 'bg-muted text-ink-muted',
        tone === 'accent' && 'bg-accent-subtle text-accent-fg',
        tone === 'warning' && 'bg-warning-subtle text-warning-fg',
        className,
      )}
    >
      {count}
    </span>
  );
}
