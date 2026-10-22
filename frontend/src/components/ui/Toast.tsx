import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import { cn } from '@/lib/cn';
import { canAnimate, duration, prefersReducedMotion, useFlip } from '@/lib/motion';

import {
  dismissToast,
  useToastPlacementValue,
  useToasts,
  type ToastItem,
  type ToastTone,
} from './toast-store';

const toneStyles: Record<ToastTone, { icon: ReactNode; iconClass: string }> = {
  neutral: { icon: <Info />, iconClass: 'text-ink-subtle' },
  success: { icon: <CircleCheck />, iconClass: 'text-success' },
  warning: { icon: <TriangleAlert />, iconClass: 'text-warning' },
  error: { icon: <CircleAlert />, iconClass: 'text-danger' },
};

type Rendered = ToastItem & { leaving?: boolean };

/** Where keyboard focus was before it moved into the toast region (to go back to). */
let focusBeforeToasts: HTMLElement | null = null;

/**
 * A toast that holds keyboard focus is about to go (Dismiss, Undo): hand focus to the next
 * toast's Dismiss button (or the previous one), else back to where it was before it entered
 * the toasts, so it never drops to <body> or stays on a leaving, hidden toast.
 */
function moveFocusOffToast(card: HTMLElement | null) {
  if (!card?.contains(document.activeElement)) return;
  const open = Array.from(
    card.parentElement?.querySelectorAll<HTMLElement>(':scope > li[data-state=open]') ?? [],
  );
  const index = open.indexOf(card);
  const neighbour = open[index + 1] ?? open[index - 1];
  const target =
    neighbour?.querySelector<HTMLElement>('button[data-toast-dismiss]') ??
    (focusBeforeToasts?.isConnected ? focusBeforeToasts : null);
  if (target) target.focus({ preventScroll: true });
  else (document.activeElement as HTMLElement | null)?.blur();
}

/** "Undo" -> "undo", "Review next sheet" -> "review next sheet" (for "Press F8 to …"). */
function actionPhrase(label: string): string {
  return label.charAt(0).toLowerCase() + label.slice(1);
}

/**
 * F8 (as in Radix Toast) moves focus to the newest toast's action, or its Dismiss button when
 * it has none, so Undo is one key away from wherever focus is. Nothing happens without toasts.
 */
function focusNewestToast(region: HTMLElement | null): boolean {
  const cards = region?.querySelectorAll<HTMLElement>('li[data-state=open]');
  const newest = cards?.[cards.length - 1];
  const target =
    newest?.querySelector<HTMLElement>('button[data-toast-action]') ??
    newest?.querySelector<HTMLElement>('button[data-toast-dismiss]');
  if (!target) return false;
  target.focus();
  return true;
}

function ToastCard({ item }: { item: Rendered }) {
  const cardRef = useRef<HTMLLIElement>(null);
  const [paused, setPaused] = useState(false);
  const remaining = useRef(item.duration);
  const startedAt = useRef(Date.now());

  // Restart the clock when the toast is replaced (same id, new content).
  useEffect(() => {
    remaining.current = item.duration;
  }, [item.createdAt, item.duration]);

  useEffect(() => {
    if (item.leaving || paused || !Number.isFinite(remaining.current)) return;
    startedAt.current = Date.now();
    const timer = window.setTimeout(() => dismissToast(item.id), remaining.current);
    return () => {
      window.clearTimeout(timer);
      remaining.current -= Date.now() - startedAt.current;
    };
  }, [paused, item.id, item.createdAt, item.leaving]);

  const tone = toneStyles[item.tone];
  const action = item.action ? (
    <button
      type="button"
      data-toast-action=""
      tabIndex={item.leaving ? -1 : undefined}
      aria-keyshortcuts="F8"
      className={cn(
        'focus-ring shrink-0 rounded px-2 py-0.5 text-sm font-medium text-accent transition-colors duration-fast hover:bg-accent-subtle hover:text-accent-hover',
        // Under a description it starts where the text starts; beside a title it is centred.
        item.description ? '-ml-2 mt-1.5 self-start' : '-my-0.5',
      )}
      onClick={() => {
        moveFocusOffToast(cardRef.current);
        item.action?.onClick();
        dismissToast(item.id);
      }}
    >
      {item.action.label}
    </button>
  ) : null;
  return (
    <li
      ref={cardRef}
      role={item.leaving ? undefined : item.tone === 'error' ? 'alert' : 'status'}
      aria-atomic="true"
      aria-hidden={item.leaving || undefined}
      data-flip-key={item.id}
      data-state={item.leaving ? 'closed' : 'open'}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
      className={cn(
        'pointer-events-auto flex w-full items-start gap-3 rounded-md border border-line bg-surface py-3 pl-3.5 pr-2 shadow-toast',
        'data-[state=open]:duration-base data-[state=open]:ease-out data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-bottom-2',
        'data-[state=closed]:pointer-events-none data-[state=closed]:duration-exit-base data-[state=closed]:ease-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-[0.98] data-[state=closed]:fill-mode-forwards',
      )}
    >
      <span className={cn('mt-0.5 flex [&_svg]:size-4', tone.iconClass)} aria-hidden="true">
        {tone.icon}
      </span>
      <div className="flex min-w-0 flex-1 flex-col">
        <p className="text-sm font-medium text-ink">{item.title}</p>
        {item.description ? (
          <p className="mt-0.5 break-words text-sm text-ink-muted">{item.description}</p>
        ) : null}
        {item.action ? (
          // Read with the toast, so keyboard and screen-reader users know how to reach it.
          <span className="sr-only">{` Press F8 to ${actionPhrase(item.action.label)}.`}</span>
        ) : null}
        {/* With a description the action gets its own line (the text keeps the width). */}
        {item.description ? action : null}
      </div>
      {item.description ? null : action}
      <button
        type="button"
        aria-label="Dismiss notification"
        data-toast-dismiss=""
        tabIndex={item.leaving ? -1 : undefined}
        onClick={() => {
          moveFocusOffToast(cardRef.current);
          dismissToast(item.id);
        }}
        className="focus-ring -my-0.5 flex size-6 shrink-0 items-center justify-center rounded text-ink-subtle transition-colors duration-fast hover:bg-muted hover:text-ink"
      >
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </li>
  );
}

/**
 * Keeps dismissed toasts rendered for their exit animation (120 ms) where motion is possible;
 * in tests and under reduced motion they disappear at once.
 */
function useRenderedToasts(toasts: ToastItem[], root: HTMLElement | null): Rendered[] {
  const [rendered, setRendered] = useState<Rendered[]>(toasts);

  useLayoutEffect(() => {
    const animate = canAnimate(root) && !prefersReducedMotion();
    setRendered((prev) => {
      const ids = new Set(toasts.map((t) => t.id));
      const next: Rendered[] = [...toasts];
      if (animate) {
        prev.forEach((item, index) => {
          if (ids.has(item.id)) return;
          next.splice(Math.min(index, next.length), 0, { ...item, leaving: true });
        });
      }
      return next;
    });
  }, [toasts, root]);

  const hasLeaving = rendered.some((t) => t.leaving);
  useEffect(() => {
    if (!hasLeaving) return;
    const timer = window.setTimeout(
      () => setRendered((prev) => prev.filter((t) => !t.leaving)),
      duration.exitBase + 30,
    );
    return () => window.clearTimeout(timer);
  }, [hasLeaving]);

  return rendered;
}

/** Renders active toasts, bottom-right (or bottom-center in the viewer). Mounted once by `ToastProvider`. */
export function Toaster() {
  const toasts = useToasts();
  const placement = useToastPlacementValue();
  const listRef = useRef<HTMLOListElement>(null);
  const [root, setRoot] = useState<HTMLElement | null>(null);
  const rendered = useRenderedToasts(toasts, root);
  useFlip(listRef, rendered.map((t) => `${t.id}:${t.leaving ? 1 : 0}`).join());

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'F8' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
        return;
      }
      if (focusNewestToast(root)) event.preventDefault();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [root]);

  return (
    <section
      ref={setRoot}
      // A labelled landmark (F8 jumps to the newest toast) but not itself live: each toast's
      // status / alert role announces it, and a live region around those would read it twice.
      aria-label="Notifications"
      onFocusCapture={(event) => {
        const from = event.relatedTarget;
        if (from instanceof HTMLElement && !event.currentTarget.contains(from)) {
          focusBeforeToasts = from;
        }
      }}
      className={cn(
        'pointer-events-none fixed bottom-4 z-toast w-[min(380px,calc(100vw-32px))]',
        placement === 'bottom-center' ? 'left-1/2 -translate-x-1/2' : 'right-4',
      )}
    >
      <ol ref={listRef} className="flex flex-col gap-2">
        {rendered.map((item) => (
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
