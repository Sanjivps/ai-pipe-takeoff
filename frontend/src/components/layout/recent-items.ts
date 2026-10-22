/**
 * Recently opened projects and sheets, for the command palette. Kept per browser in
 * localStorage (a convenience: losing it loses nothing).
 */
import { useSyncExternalStore } from 'react';

export interface RecentItem {
  kind: 'project' | 'sheet';
  /** Project id or sheet id. */
  id: string;
  projectId: string;
  label: string;
  /** Muted text after the label: the client, or the project of a sheet. */
  hint?: string;
  href: string;
  at: number;
}

const KEY = 'estimator.recent.v1';
const MAX = 8;
const listeners = new Set<() => void>();
let cache: RecentItem[] | null = null;

function read(): RecentItem[] {
  if (cache) return cache;
  try {
    const raw = window.localStorage.getItem(KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    cache = Array.isArray(parsed)
      ? (parsed as RecentItem[]).filter((i) => i && i.id && i.href)
      : [];
  } catch {
    cache = [];
  }
  return cache;
}

function write(items: RecentItem[]) {
  cache = items;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(items));
  } catch {
    // Storage full or blocked: keep the in-memory list.
  }
  for (const l of listeners) l();
}

/** Put an item at the top of the recent list (deduplicated by kind + id). */
export function recordRecent(item: Omit<RecentItem, 'at'>): void {
  const items = read();
  const first = items[0];
  if (first && first.kind === item.kind && first.id === item.id && first.label === item.label) {
    return;
  }
  write(
    [
      { ...item, at: Date.now() },
      ...items.filter((i) => !(i.kind === item.kind && i.id === item.id)),
    ].slice(0, MAX),
  );
}

/** Drop items that no longer exist (a deleted project and its sheets). */
export function forgetRecent(predicate: (item: RecentItem) => boolean): void {
  const items = read();
  const next = items.filter((i) => !predicate(i));
  if (next.length !== items.length) write(next);
}

export function useRecentItems(): RecentItem[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    read,
    () => [],
  );
}
