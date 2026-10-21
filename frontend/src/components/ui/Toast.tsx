import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { dismissToast, useToasts, type ToastItem, type ToastTone } from './toast-store';

const toneStyles: Record<ToastTone, { icon: ReactNode; iconClass: string }> = {
  neutral: { icon: <Info />, iconClass: 'text-ink-subtle' },
  success: { icon: <CheckCircle2 />, iconClass: 'text-success' },
  warning: { icon: <AlertTriangle />, iconClass: 'text-warning' },
  error: { icon: <XCircle />, iconClass: 'text-danger' },
};

function ToastCard({ item }: { item: ToastItem }) {
  const [paused, setPaused] = useState(false);
  const remaining = useRef(item.duration);
  const startedAt = useRef(Date.now());

  // Restart the clock when the toast is replaced (same id, new content).
  useEffect(() => {
    remaining.current = item.duration;
  }, [item.createdAt, item.duration]);

  useEffect(() => {
    if (paused || !Number.isFinite(remaining.current)) return;
    startedAt.current = Date.now();
    const timer = window.setTimeout(() => dismissToast(item.id), remaining.current);
    return () => {
      window.clearTimeout(timer);
      remaining.current -= Date.now() - startedAt.current;
    };
  }, [paused, item.id, item.createdAt]);

  const tone = toneStyles[item.tone];
  return (
    <li
      role={item.tone === 'error' ? 'alert' : 'status'}
      aria-atomic="true"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
      className="pointer-events-auto flex w-full items-start gap-3 rounded-md border border-line bg-surface p-3 shadow-popover animate-toast-in"
    >
      <span className={cn('mt-0.5 flex [&_svg]:size-4', tone.iconClass)} aria-hidden="true">
        {tone.icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{item.title}</p>
        {item.description ? (
          <p className="mt-0.5 break-words text-sm text-ink-muted">{item.description}</p>
        ) : null}
        {item.action ? (
          <button
            type="button"
            className="focus-ring mt-2 rounded text-sm font-medium text-accent hover:text-accent-hover"
            onClick={() => {
              item.action?.onClick();
              dismissToast(item.id);
            }}
          >
            {item.action.label}
          </button>
        ) : null}
      </div>
      <button
        type="button"
        aria-label="Dismiss notification"
        onClick={() => dismissToast(item.id)}
        className="focus-ring -mr-1 -mt-1 flex size-6 shrink-0 items-center justify-center rounded text-ink-subtle hover:bg-muted hover:text-ink"
      >
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </li>
  );
}

/** Renders active toasts, bottom-right. Mounted once by `ToastProvider`. */
export function Toaster() {
  const toasts = useToasts();
  return (
    <section
      aria-label="Notifications"
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 z-toast w-[min(380px,calc(100vw-32px))]"
    >
      <ol className="flex flex-col gap-2">
        {toasts.map((item) => (
          <ToastCard key={item.id} item={item} />
        ))}
      </ol>
    </section>
  );
}

/** Provides the toast region. Use `useToast()` (or `toast` from `toast-store`) to raise toasts. */
export function ToastProvider({ children }: { children: ReactNode }) {
  return (
    <>
      {children}
      <Toaster />
    </>
  );
}
