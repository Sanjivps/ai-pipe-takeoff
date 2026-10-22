/**
 * Toast notifications: a tiny external store so toasts can be raised from anywhere —
 * components (`useToast()`), query/mutation callbacks, or plain modules (`toast.error()`).
 * `<Toaster />` (mounted by `ToastProvider`) renders them.
 *
 * Rules (DESIGN_SYSTEM.md, Toasts): a toast confirms an action whose result is off-screen
 * (export, approval, a background job) or offers Undo. Title under ~4 words, same verb as the
 * button ("Project deleted"). Success and info leave after 4 s, warnings after 6 s, a toast
 * with an action (Undo) after 10 s, so there is time to reach it (F8 focuses it); errors stay
 * until dismissed. The timer pauses on hover and focus. At most 3 show.
 */
import { useEffect, useSyncExternalStore } from 'react';

export type ToastTone = 'neutral' | 'success' | 'warning' | 'error';

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastOptions {
  title: string;
  description?: string;
  tone?: ToastTone;
  /** ms before auto-dismiss; `Infinity` keeps it until dismissed. Defaults per tone (above). */
  duration?: number;
  action?: ToastAction;
  /** Reuse an id to replace an existing toast (e.g. progress → done). */
  id?: string;
}

export interface ToastItem extends Required<Pick<ToastOptions, 'title' | 'tone' | 'duration'>> {
  id: string;
  description?: string;
  action?: ToastAction;
  createdAt: number;
}

const MAX_TOASTS = 3;

let toasts: ToastItem[] = [];
const listeners = new Set<() => void>();
let counter = 0;

function emit() {
  for (const listener of listeners) listener();
}

export function subscribeToasts(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getToasts(): ToastItem[] {
  return toasts;
}

export function dismissToast(id: string): void {
  const next = toasts.filter((t) => t.id !== id);
  if (next.length !== toasts.length) {
    toasts = next;
    emit();
  }
}

export function clearToasts(): void {
  toasts = [];
  placementStack = [];
  emit();
  emitPlacement();
}

function defaultDuration(tone: ToastTone, hasAction: boolean): number {
  if (tone === 'error') return Infinity;
  // Time to reach the action from the keyboard (F8) after the menu that raised it closes.
  if (hasAction) return 10000;
  if (tone === 'warning') return 6000;
  return 4000;
}

function show(options: ToastOptions): string {
  const tone = options.tone ?? 'neutral';
  const id = options.id ?? `toast-${++counter}`;
  const item: ToastItem = {
    id,
    title: options.title,
    description: options.description,
    tone,
    duration: options.duration ?? defaultDuration(tone, Boolean(options.action)),
    action: options.action,
    createdAt: Date.now(),
  };
  const existing = toasts.findIndex((t) => t.id === id);
  if (existing >= 0) {
    toasts = toasts.map((t, i) => (i === existing ? item : t));
  } else {
    toasts = [...toasts, item].slice(-MAX_TOASTS);
  }
  emit();
  return id;
}

type ShortcutOptions = Omit<ToastOptions, 'title' | 'tone' | 'description'>;

/** Raise a toast. Returns its id (for `toast.dismiss`). */
export const toast = Object.assign(show, {
  success: (title: string, description?: string, options?: ShortcutOptions) =>
    show({ ...options, title, description, tone: 'success' }),
  error: (title: string, description?: string, options?: ShortcutOptions) =>
    show({ ...options, title, description, tone: 'error' }),
  warning: (title: string, description?: string, options?: ShortcutOptions) =>
    show({ ...options, title, description, tone: 'warning' }),
  info: (title: string, description?: string, options?: ShortcutOptions) =>
    show({ ...options, title, description, tone: 'neutral' }),
  /**
   * A reversible action that already happened, with Undo: `toast.undo('Pipe deleted', restore)`.
   * Use instead of a confirm dialog when the action can be undone.
   */
  undo: (
    title: string,
    onUndo: () => void,
    options?: Omit<ShortcutOptions, 'action'> & { description?: string },
  ) => show({ ...options, title, tone: 'neutral', action: { label: 'Undo', onClick: onUndo } }),
  dismiss: dismissToast,
  clear: clearToasts,
});

export type ToastApi = typeof toast;

/** `const toast = useToast(); toast.success('Saved')`. */
export function useToast(): ToastApi {
  return toast;
}

/** Current toasts (re-renders on change). */
export function useToasts(): ToastItem[] {
  return useSyncExternalStore(subscribeToasts, getToasts, getToasts);
}

// ------------------------------------------------------------------ placement

export type ToastPlacement = 'bottom-right' | 'bottom-center';

let placementStack: ToastPlacement[] = [];
const placementListeners = new Set<() => void>();
function emitPlacement() {
  for (const listener of placementListeners) listener();
}
function subscribePlacement(listener: () => void) {
  placementListeners.add(listener);
  return () => placementListeners.delete(listener);
}
function getPlacement(): ToastPlacement {
  return placementStack[placementStack.length - 1] ?? 'bottom-right';
}

/** Where toasts appear (re-renders on change). */
export function useToastPlacementValue(): ToastPlacement {
  return useSyncExternalStore(subscribePlacement, getPlacement, getPlacement);
}

/**
 * Move toasts while the calling component is mounted, e.g. the sheet viewer uses
 * `useToastPlacement('bottom-center')` so toasts don't cover the inspector.
 */
export function useToastPlacement(placement: ToastPlacement): void {
  useEffect(() => {
    placementStack = [...placementStack, placement];
    emitPlacement();
    return () => {
      const i = placementStack.lastIndexOf(placement);
      placementStack = placementStack.filter((_, j) => j !== i);
      emitPlacement();
    };
  }, [placement]);
}
