import { describe, expect, it } from 'vitest';

import type { StyleStatOut } from '@/api/types';

import { colorName, describeLineStyle, orderLineStyles, weightName } from './lineStyles';

const stat = (overrides: Partial<StyleStatOut>): StyleStatOut => ({
  style: 'w0.70|#000000||',
  width: 0.7,
  color: '#000000',
  dashes: '',
  layer: '',
  n_segments: 10,
  total_length: 100,
  ortho_ratio: 1,
  label_hits: 0,
  classification: null,
  score: 0,
  sample: null,
  ...overrides,
});

describe('line style names', () => {
  it('names weights and colors in plain words', () => {
    expect(weightName(0.25)).toBe('Fine');
    expect(weightName(0.5)).toBe('Thin');
    expect(weightName(0.7)).toBe('Medium');
    expect(weightName(1.4)).toBe('Heavy');
    expect(colorName('#000000')).toBeNull();
    expect(colorName('#1f3fbf')).toBe('blue');
    expect(colorName('#00706a')).toBe('teal');
    expect(colorName('#808080')).toBe('gray');
    expect(colorName('not a color')).toBeNull();
  });

  it('describes a pen', () => {
    expect(describeLineStyle(stat({ width: 0.7, dashes: '6 3' }))).toBe('Medium dashed line');
    expect(describeLineStyle(stat({ width: 0.7, color: '#1f3fbf' }))).toBe(
      'Medium solid blue line',
    );
  });

  it('lists pipe pens first, then by number of lines, without fills', () => {
    const ordered = orderLineStyles([
      stat({ style: 'a', n_segments: 50 }),
      stat({ style: 'b', n_segments: 5, classification: 'SAN' }),
      stat({ style: 'fill|#000|', n_segments: 99 }),
      stat({ style: 'c', n_segments: 20, classification: 'CW' }),
    ]);
    expect(ordered.map((s) => s.style)).toEqual(['c', 'b', 'a']);
  });
});
