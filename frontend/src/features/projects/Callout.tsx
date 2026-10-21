import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export type CalloutTone = 'info' | 'success' | 'warning' | 'danger';

const tones: Record<CalloutTone, { box: string; icon: ReactNode; iconClass: string }> = {
  info: { box: 'border-line bg-surface', icon: <Info />, iconClass: 'text-ink-subtle' },
  success: {
    box: 'border-success/25 bg-success-subtle',
    icon: <CheckCircle2 />,
    iconClass: 'text-success',
  },
  warning: {
    box: 'border-warning/25 bg-warning-subtle',
    icon: <AlertTriangle />,
    iconClass: 'text-warning',
  },
  danger: { box: 'border-danger/25 bg-danger-subtle', icon: <XCircle />, iconClass: 'text-danger' },
};

export interface CalloutProps {
  tone?: CalloutTone;
  title: ReactNode;
  children?: ReactNode;
  /** Actions on the right (buttons, links). */
  actions?: ReactNode;
  className?: string;
}

/** Inline message box for page-level guidance and warnings (not for transient feedback). */
export function Callout({ tone = 'info', title, children, actions, className }: CalloutProps) {
  const t = tones[tone];
  return (
    <div
      className={cn('flex items-start gap-3 rounded-md border px-4 py-3', t.box, className)}
      role={tone === 'danger' ? 'alert' : undefined}
    >
      <span aria-hidden="true" className={cn('mt-0.5 flex shrink-0 [&_svg]:size-4', t.iconClass)}>
        {t.icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{title}</p>
        {children ? <div className="mt-0.5 text-sm text-ink-muted">{children}</div> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
