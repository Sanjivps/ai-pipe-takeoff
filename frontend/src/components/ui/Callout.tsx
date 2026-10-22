import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { appearMotion } from './motion-classes';

export type CalloutTone = 'info' | 'success' | 'warning' | 'danger' | 'neutral';

const tones: Record<CalloutTone, { box: string; icon: ReactNode; iconClass: string }> = {
  neutral: { box: 'border-line bg-subtle', icon: <Info />, iconClass: 'text-ink-subtle' },
  info: {
    box: 'border-info/20 bg-info-subtle',
    icon: <Info />,
    iconClass: 'text-info',
  },
  success: {
    box: 'border-success/25 bg-success-subtle',
    icon: <CircleCheck />,
    iconClass: 'text-success',
  },
  warning: {
    box: 'border-warning/25 bg-warning-subtle',
    icon: <TriangleAlert />,
    iconClass: 'text-warning',
  },
  danger: {
    box: 'border-danger/25 bg-danger-subtle',
    icon: <CircleAlert />,
    iconClass: 'text-danger',
  },
};

export interface CalloutProps {
  tone?: CalloutTone;
  title: ReactNode;
  children?: ReactNode;
  /** Actions on the right (buttons, links). Name the fix: "Set scale", "Review sheets". */
  actions?: ReactNode;
  /** Replace the tone's icon (keep the meaning). */
  icon?: ReactNode;
  /** Shows a dismiss button. */
  onDismiss?: () => void;
  /** `banner` spans the page width under the page header, without rounded corners. */
  variant?: 'inline' | 'banner';
  className?: string;
}

/**
 * Persistent message tied to a section or the page: guidance, warnings, a next step.
 * One per condition per screen; transient feedback is a toast instead.
 */
export function Callout({
  tone = 'info',
  title,
  children,
  actions,
  icon,
  onDismiss,
  variant = 'inline',
  className,
}: CalloutProps) {
  const t = tones[tone];
  return (
    <div
      className={cn(
        'flex items-start gap-3 border px-4 py-3',
        variant === 'inline' ? 'rounded-md' : 'border-x-0',
        t.box,
        appearMotion,
        className,
      )}
      role={tone === 'danger' ? 'alert' : undefined}
    >
      <span aria-hidden="true" className={cn('mt-0.5 flex shrink-0 [&_svg]:size-4', t.iconClass)}>
        {icon ?? t.icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{title}</p>
        {children ? <div className="mt-0.5 text-sm text-ink-muted">{children}</div> : null}
      </div>
      {actions ? <div className="-my-0.5 flex shrink-0 items-center gap-2">{actions}</div> : null}
      {onDismiss ? (
        <button
          type="button"
          aria-label="Dismiss"
          onClick={onDismiss}
          className="focus-ring -my-0.5 -mr-1 flex size-6 shrink-0 items-center justify-center rounded text-ink-subtle hover:bg-ink/5 hover:text-ink"
        >
          <X className="size-3.5" aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}
