import { describe, expect, it } from 'vitest';

import type { MaterialRule } from '@/api/types';
import { makeSettings } from '@/test/fixtures';

import {
  deepEqual,
  describeSizeRange,
  errorCount,
  hasErrors,
  moveItem,
  newMaterialRule,
  sizeOptions,
  validateMaterialRule,
  validateSettings,
} from './settingsModel';

const rule = (overrides: Partial<MaterialRule> = {}): MaterialRule => ({
  ...newMaterialRule('CW'),
  material: 'Copper Type L',
  ...overrides,
});

describe('deepEqual', () => {
  it('compares nested values regardless of key order', () => {
    expect(deepEqual({ a: 1, b: [1, { c: 2 }] }, { b: [1, { c: 2 }], a: 1 })).toBe(true);
    expect(deepEqual({ a: 1 }, { a: 2 })).toBe(false);
    expect(deepEqual([1, 2], [2, 1])).toBe(false);
    expect(deepEqual({ a: null }, { a: undefined })).toBe(false);
    expect(deepEqual([], {})).toBe(false);
  });

  it('detects edited settings', () => {
    const saved = makeSettings();
    expect(deepEqual(saved, structuredClone(saved))).toBe(true);
    const edited = structuredClone(saved);
    edited.materials[0]!.unit_cost_per_ft = 3.25;
    expect(deepEqual(saved, edited)).toBe(false);
  });
});

describe('validation', () => {
  it('accepts a complete rule', () => {
    expect(validateMaterialRule(rule())).toBeNull();
  });

  it('reports each invalid field of a rule', () => {
    expect(
      validateMaterialRule(
        rule({
          material: '  ',
          min_size_in: 4,
          max_size_in: 2,
          stick_length_ft: 0,
          unit_cost_per_ft: -1,
        }),
      ),
    ).toEqual({
      material: 'Enter a material.',
      size: 'The smallest size is larger than the largest.',
      stick: 'Stick length must be more than 0 ft.',
      cost: 'Price can’t be negative.',
    });
  });

  it('validates the waste factor and hanger spacing', () => {
    const errors = validateSettings(
      makeSettings({ waste_factor_pct: 120, hanger_spacing_ft: -1, materials: [rule()] }),
    );
    expect(errors.waste).toBeDefined();
    expect(errors.hanger).toBeDefined();
    expect(errors.materials).toEqual([null]);
    expect(hasErrors(errors)).toBe(true);
    expect(errorCount(errors)).toBe(2);
  });

  it('passes valid settings', () => {
    const errors = validateSettings(makeSettings({ hanger_spacing_ft: 0, waste_factor_pct: 0 }));
    expect(hasErrors(errors)).toBe(false);
    expect(errorCount(errors)).toBe(0);
  });
});

describe('size options', () => {
  const sizes = [
    { value: 0.5, label: '1/2"' },
    { value: 2, label: '2"' },
    { value: 4, label: '4"' },
  ];

  it('puts "Any size" first for the lower bound and last for the upper bound', () => {
    expect(sizeOptions('min', sizes).map((o) => o.label)).toEqual(['Any size', '1/2"', '2"', '4"']);
    expect(sizeOptions('max', sizes).map((o) => o.value)).toEqual(['0.5', '2', '4', '99']);
  });

  it('keeps off-list values that are in use, sorted', () => {
    expect(sizeOptions('max', sizes, [3, 99, 2]).map((o) => o.label)).toEqual([
      '1/2"',
      '2"',
      '3"',
      '4"',
      'Any size',
    ]);
  });

  it('describes size ranges in words', () => {
    expect(describeSizeRange({ min_size_in: 0, max_size_in: 99 })).toBe('All sizes');
    expect(describeSizeRange({ min_size_in: 0, max_size_in: 2 })).toBe('Up to 2"');
    expect(describeSizeRange({ min_size_in: 2.5, max_size_in: 99 })).toBe('2-1/2" and up');
    expect(describeSizeRange({ min_size_in: 0.5, max_size_in: 4 })).toBe('1/2" to 4"');
  });
});

describe('moveItem', () => {
  it('moves and clamps', () => {
    expect(moveItem(['a', 'b', 'c'], 0, 1)).toEqual(['b', 'a', 'c']);
    expect(moveItem(['a', 'b', 'c'], 2, -5)).toEqual(['c', 'a', 'b']);
    expect(moveItem(['a', 'b', 'c'], 1, 9)).toEqual(['a', 'c', 'b']);
    expect(moveItem(['a'], 3, 0)).toEqual(['a']);
  });
});
