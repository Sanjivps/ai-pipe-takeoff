/**
 * Toast notifications: a tiny external store so toasts can be raised from anywhere —
 * components (`useToast()`), query/mutation callbacks, or plain modules (`toast.error()`).
 * `<Toaster />` (mounted by `ToastProvider`) renders them.
 */
import { useSyncExternalStore } from 'react';

export type ToastTone = 'neutral' | 'success' | 'warning' | 'error';

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastOptions {
  title: string;
  description?: string;
  tone?: ToastTone;
  /** ms before auto-dismiss; `Infinity` keeps it until dismissed. Default 5 s (errors 8 s). */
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

const MAX_TOASTS = 4;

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
  emit();
}

function show(options: ToastOptions): string {
  const tone = options.tone ?? 'neutral';
  const id = options.id ?? `toast-${++counter}`;
  const item: ToastItem = {
    id,
    title: options.title,
    description: options.description,
    tone,
    duration: options.duration ?? (tone === 'error' ? 8000 : 5000),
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
