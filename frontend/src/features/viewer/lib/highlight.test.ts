import { afterEach, describe, expect, it } from 'vitest';

import {
  BACK_LABELS,
  highlightBackHref,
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
      ref: null,
    });
  });

  it('remembers a comparison row and the manual takeoff it came from', () => {
    const href = highlightHref('p1', 's1', ['a1'], {
      label: '3" Vent',
      source: 'compare',
      ref: 'b1',
    });
    expect(query(href).get('from')).toBe('compare');
    expect(query(href).get('ref')).toBe('b1');
    expect(parseHighlight(query(href))).toEqual({
      ids: ['a1'],
      label: '3" Vent',
      source: 'compare',
      ref: 'b1',
    });
    // A ref that isn't an id is dropped, both ways.
    expect(
      query(highlightHref('p1', 's1', ['a1'], { source: 'compare', ref: '../x' })).has('ref'),
    ).toBe(false);
    expect(
      parseHighlight(new URLSearchParams('highlight=a1&from=compare&ref=%3Cb%3E'))?.ref,
    ).toBeNull();
    // Unknown sources fall back to the takeoff.
    expect(parseHighlight(new URLSearchParams('highlight=a1&from=elsewhere'))?.source).toBe(
      'takeoff',
    );
  });

  it('links back to the tab the items were opened from', () => {
    expect(highlightBackHref('p1', 'takeoff')).toBe('/projects/p1/takeoff');
    expect(highlightBackHref('p1', 'activity')).toBe('/projects/p1/activity');
    expect(highlightBackHref('p1', 'compare', 'b1')).toBe('/projects/p1/compare?takeoff=b1');
    expect(highlightBackHref('p1', 'compare', null)).toBe('/projects/p1/compare');
    expect(BACK_LABELS.compare).toBe('Back to comparison');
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
      new URLSearchParams('highlight=a&label=x&from=compare&ref=b1&review=1'),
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
    expect(highlightMessage(2, 2, 'compare')).toBe('Showing 2 items from the comparison');
  });
});
