import { describe, expect, it } from 'vitest';

import type { FindSimilarResult } from '@/api/types';
import { makeFixture } from '@/test/fixtures';

import { describeFindSimilar } from './useEditor';

const here = (n: number) =>
  Array.from({ length: n }, (_, i) => makeFixture({ id: `h${i}`, sheet_id: 'sheet' }));

function result(overrides: Partial<FindSimilarResult>): FindSimilarResult {
  return { created: [], matched_sheets: 1, already_counted: 0, ...overrides };
}

describe('describeFindSimilar', () => {
  it('counts every match and says how many were already counted', () => {
    expect(describeFindSimilar(result({ created: here(9), already_counted: 3 }), 'sheet')).toEqual({
      title: 'Found 12 matches — 3 were already counted',
      description: '9 new fixtures added.',
      added: 9,
    });
    expect(
      describeFindSimilar(result({ created: here(1), already_counted: 1 }), 'sheet').title,
    ).toBe('Found 2 matches — 1 was already counted');
  });

  it('keeps it short when everything is new', () => {
    expect(describeFindSimilar(result({ created: here(12) }), 'sheet')).toEqual({
      title: 'Found 12 matches',
      added: 12,
    });
  });

  it('names the sheets when matches were found across the project', () => {
    const created = [...here(2), makeFixture({ id: 'o', sheet_id: 'other' })];
    expect(
      describeFindSimilar(result({ created, matched_sheets: 2, already_counted: 4 }), 'sheet')
        .title,
    ).toBe('Found 7 matches on 2 sheets — 4 were already counted');
  });

  it('explains when nothing new was added', () => {
    expect(describeFindSimilar(result({ already_counted: 3 }), 'sheet')).toMatchObject({
      title: 'All 3 matches were already counted',
      added: 0,
    });
    expect(describeFindSimilar(result({ already_counted: 1 }), 'sheet').title).toBe(
      'That symbol is already counted',
    );
    expect(describeFindSimilar(result({ matched_sheets: 0 }), 'sheet')).toMatchObject({
      title: 'No matches found',
      added: 0,
    });
  });

  it('reads a server that does not report already-counted matches', () => {
    const legacy = { created: here(2), matched_sheets: 1 } as unknown as FindSimilarResult;
    expect(describeFindSimilar(legacy, 'sheet').title).toBe('Found 2 matches');
  });
});
