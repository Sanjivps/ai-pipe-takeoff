import { afterEach, describe, expect, it } from 'vitest';

import {
  highlightHref,
  highlightMessage,
  MAX_URL_IDS,
  parseHighlight,
  resolveHighlight,
  withoutHighlight,
} from './highlight';

const query = (href: string) => new URLSearchParams(href.split('?')[1] ?? '');

afterEach(() => window.sessionStorage.clear());

describe('highlight links', () => {
  it('round-trips a short list through the URL', () => {
    const href = highlightHref('p1', 's1', ['a1', 'b2', 'a1'], { label: '4" PVC — Sanitary' });
    expect(href.startsWith('/projects/p1/sheets/s1?')).toBe(true);
    expect(query(href).get('highlight')).toBe('a1,b2');
    expect(parseHighlight(query(href))).toEqual({
      ids: ['a1', 'b2'],
      label: '4" PVC — Sanitary',
      source: 'takeoff',
    });
  });

  it('keeps a long list in session storage', () => {
    const ids = Array.from({ length: MAX_URL_IDS + 5 }, (_, i) => `id${i}`);
    const href = highlightHref('p1', 's1', ids, { source: 'activity' });
    expect(query(href).get('highlight')).toMatch(/^@/);
    expect(href.length).toBeLessThan(200);
    const parsed = parseHighlight(query(href));
    expect(parsed?.ids).toEqual(ids);
    expect(parsed?.source).toBe('activity');
  });

  it('ignores malformed ids and missing tokens', () => {
    expect(parseHighlight(new URLSearchParams('highlight=ok1,<script>,,ok2'))?.ids).toEqual([
      'ok1',
      'ok2',
    ]);
    expect(parseHighlight(new URLSearchParams('highlight=@gone'))?.ids).toEqual([]);
    expect(parseHighlight(new URLSearchParams('review=1'))).toBeNull();
  });

  it('drops only the highlight parameters', () => {
    const next = withoutHighlight(
      new URLSearchParams('highlight=a&label=x&from=activity&review=1'),
    );
    expect(next.toString()).toBe('review=1');
  });

  it('resolves ids of any kind to item keys on the sheet', () => {
    const present = new Set(['pipe:a', 'fitting:b', 'fixture:c']);
    expect(resolveHighlight(['a', 'b', 'c', 'gone'], (k) => present.has(k))).toEqual([
      'pipe:a',
      'fitting:b',
      'fixture:c',
    ]);
  });

  it('says what is shown, and what is gone', () => {
    expect(highlightMessage(1, 1, 'takeoff')).toBe('Showing 1 item from the takeoff');
    expect(highlightMessage(3, 5, 'activity')).toBe(
      'Showing 3 of 5 items from the activity log. The others were changed or removed since.',
    );
    expect(highlightMessage(0, 2, 'takeoff')).toMatch(/^None of the 2 items from the takeoff/);
  });
});
