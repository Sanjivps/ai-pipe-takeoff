import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';

export type BadgeTone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger';

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
  size?: 'sm' | 'md';
  /** Leading status dot in the tone color. */
  dot?: boolean;
  /** Leading icon (14px). */
  icon?: ReactNode;
  /** Outline instead of tinted fill — for low-emphasis metadata. */
  outline?: boolean;
}

const tones: Record<BadgeTone, { fill: string; outline: string; dot: string }> = {
  neutral: {
    fill: 'bg-muted text-ink-muted',
    outline: 'border-line-strong text-ink-muted',
    dot: 'bg-ink-faint',
  },
  accent: {
    fill: 'bg-accent-subtle text-accent-fg',
    outline: 'border-accent-muted text-accent-fg',
    dot: 'bg-accent',
  },
  success: {
    fill: 'bg-success-subtle text-success-fg',
    outline: 'border-success/30 text-success-fg',
    dot: 'bg-success',
  },
  warning: {
    fill: 'bg-warning-subtle text-warning-fg',
    outline: 'border-warning/30 text-warning-fg',
    dot: 'bg-warning',
  },
  danger: {
    fill: 'bg-danger-subtle text-danger-fg',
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
        'inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded font-medium [&_svg]:size-3.5',
        size === 'sm' ? 'h-5 px-1.5 text-xs' : 'h-6 px-2 text-sm',
        outline ? cn('border bg-surface', t.outline) : t.fill,
        className,
      )}
      {...rest}
    >
      {dot ? <span aria-hidden="true" className={cn('size-1.5 rounded-full', t.dot)} /> : null}
      {icon}
      {children}
    </span>
  );
}
