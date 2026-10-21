/**
 * "Show on drawing": open the viewer with some items highlighted.
 *
 * The viewer reads `?highlight=<id,id,...>` (item ids of any kind), plus optional `label`
 * (what the items are, e.g. the takeoff line) and `from` (`takeoff` | `activity`). A long
 * list (a takeoff line can count thousands of items) would make an unwieldy URL, so above
 * `MAX_URL_IDS` the ids are kept in this tab's session storage and the URL carries
 * `highlight=@<token>` instead.
 */
import type { ItemKind } from '@/api/types';

import { itemKey, type ItemKey } from './items';

export type HighlightSource = 'takeoff' | 'activity';

export interface HighlightRequest {
  ids: string[];
  label: string | null;
  source: HighlightSource;
}

export const MAX_URL_IDS = 120;
const STORAGE_PREFIX = 'estimator.highlight.';
const ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;

function newToken(): string {
  return Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
}

function storeIds(ids: string[]): string | null {
  try {
    const token = newToken();
    window.sessionStorage.setItem(STORAGE_PREFIX + token, JSON.stringify(ids));
    return token;
  } catch {
    return null; // storage unavailable: fall back to a (long) URL
  }
}

function loadIds(token: string): string[] {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_PREFIX + token);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : [];
  } catch {
    return [];
  }
}

/** Link to a sheet in the viewer with `ids` highlighted. */
export function highlightHref(
  projectId: string,
  sheetId: string,
  ids: readonly string[],
  { label, source = 'takeoff' }: { label?: string | null; source?: HighlightSource } = {},
): string {
  const unique = [...new Set(ids)];
  const params = new URLSearchParams();
  const token = unique.length > MAX_URL_IDS ? storeIds(unique) : null;
  params.set('highlight', token ? `@${token}` : unique.join(','));
  if (label) params.set('label', label.slice(0, 160));
  if (source !== 'takeoff') params.set('from', source);
  return `/projects/${encodeURIComponent(projectId)}/sheets/${encodeURIComponent(sheetId)}?${params.toString()}`;
}

/** The highlight asked for by the viewer URL, or null. */
export function parseHighlight(params: URLSearchParams): HighlightRequest | null {
  const raw = params.get('highlight');
  if (!raw) return null;
  const ids = (raw.startsWith('@') ? loadIds(raw.slice(1)) : raw.split(','))
    .map((s) => s.trim())
    .filter((s) => ID_PATTERN.test(s));
  const from = params.get('from');
  return {
    ids: [...new Set(ids)],
    label: params.get('label')?.trim() || null,
    source: from === 'activity' ? 'activity' : 'takeoff',
  };
}

/** Remove the highlight parameters (after the estimator dismisses the highlight). */
export function withoutHighlight(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete('highlight');
  next.delete('label');
  next.delete('from');
  return next;
}

const KINDS: readonly ItemKind[] = ['pipe', 'fitting', 'fixture'];

/** Item keys on this sheet for the requested ids (ids of any kind; unknown ids dropped). */
export function resolveHighlight(
  ids: readonly string[],
  has: (key: ItemKey) => boolean,
): ItemKey[] {
  const out: ItemKey[] = [];
  for (const id of ids) {
    for (const kind of KINDS) {
      const key = itemKey(kind, id);
      if (has(key)) {
        out.push(key);
        break;
      }
    }
  }
  return out;
}

const plural = (n: number) => (n === 1 ? 'item' : 'items');

/** The highlight bar's sentence. */
export function highlightMessage(found: number, requested: number, source: HighlightSource) {
  const from = source === 'activity' ? 'the activity log' : 'the takeoff';
  if (requested > 0 && found === 0) {
    return `None of the ${requested} ${plural(requested)} from ${from} are on this sheet anymore. They were changed or removed since.`;
  }
  if (found < requested) {
    return `Showing ${found} of ${requested} ${plural(requested)} from ${from}. The others were changed or removed since.`;
  }
  return `Showing ${found} ${plural(found)} from ${from}`;
}
