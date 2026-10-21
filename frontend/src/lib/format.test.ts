import { describe, expect, it } from 'vitest';

import {
  EMPTY,
  formatBytes,
  formatCurrency,
  formatDateTime,
  formatFeet,
  formatFeetInches,
  formatFraction,
  formatInteger,
  formatLength,
  formatNumber,
  formatPercent,
  formatQuantity,
  formatRelativeDate,
  formatSize,
  formatSizePair,
  humanize,
  parseApiDate,
  parseLength,
  parseMixedNumber,
  parseSize,
  pluralize,
} from './format';

describe('numbers', () => {
  it('formats with grouping and digit limits', () => {
    expect(formatNumber(1234.56)).toBe('1,234.6');
    expect(formatNumber(1234.56, { digits: 2, minDigits: 2 })).toBe('1,234.56');
    expect(formatNumber(2, { digits: 1, minDigits: 1 })).toBe('2.0');
    expect(formatInteger(1234.4)).toBe('1,234');
    expect(formatNumber(-0.01)).toBe('0');
  });

  it('returns the empty marker for missing or non-finite values', () => {
    for (const v of [null, undefined, NaN, Infinity]) {
      expect(formatNumber(v)).toBe(EMPTY);
      expect(formatFeetInches(v)).toBe(EMPTY);
      expect(formatFeet(v)).toBe(EMPTY);
      expect(formatSize(v)).toBe(EMPTY);
      expect(formatCurrency(v)).toBe(EMPTY);
    }
  });

  it('formats currency, percents and quantities', () => {
    expect(formatCurrency(1234.5)).toBe('$1,234.50');
    expect(formatCurrency(1234.5, { cents: false })).toBe('$1,235');
    expect(formatPercent(10)).toBe('10%');
    expect(formatPercent(12.5)).toBe('12.5%');
    expect(formatFraction(0.423)).toBe('42%');
    expect(formatQuantity(1234.56, 'LF')).toBe('1,234.6 LF');
    expect(formatQuantity(12, 'EA')).toBe('12 EA');
    expect(pluralize(1, 'sheet')).toBe('1 sheet');
    expect(pluralize(3, 'sheet')).toBe('3 sheets');
    expect(pluralize(2, 'fixture', 'fixtures')).toBe('2 fixtures');
  });
});

describe('lengths', () => {
  it('formats feet-inches rounded to the nearest inch', () => {
    expect(formatFeetInches(123 + 4 / 12)).toBe(`123'-4"`);
    expect(formatFeetInches(0.5)).toBe(`0'-6"`);
    expect(formatFeetInches(0)).toBe(`0'-0"`);
    expect(formatFeetInches(11.999)).toBe(`12'-0"`);
    expect(formatFeetInches(1234 + 5 / 12)).toBe(`1,234'-5"`);
    expect(formatFeetInches(-2.5)).toBe(`-2'-6"`);
    expect(formatFeetInches(-0.001)).toBe(`0'-0"`);
  });

  it('formats decimal feet', () => {
    expect(formatFeet(123.44)).toBe('123.4 ft');
    expect(formatFeet(123.45, { digits: 2 })).toBe('123.45 ft');
    expect(formatFeet(5, { unit: false })).toBe('5.0');
    expect(formatLength(10.5, 'ftin')).toBe(`10'-6"`);
    expect(formatLength(10.5, 'decimal')).toBe('10.5 ft');
  });

  it('parses estimator length notation into feet', () => {
    expect(parseLength(`12'-6"`)).toBeCloseTo(12.5);
    expect(parseLength(`12' 6"`)).toBeCloseTo(12.5);
    expect(parseLength(`12'6"`)).toBeCloseTo(12.5);
    expect(parseLength(`12'`)).toBe(12);
    expect(parseLength(`12'-6`)).toBeCloseTo(12.5);
    expect(parseLength(`6"`)).toBeCloseTo(0.5);
    expect(parseLength(`12'-6 1/2"`)).toBeCloseTo(12 + 6.5 / 12);
    expect(parseLength('12.5')).toBe(12.5);
    expect(parseLength('12.5 ft')).toBe(12.5);
    expect(parseLength('12 ft 6 in')).toBeCloseTo(12.5);
    expect(parseLength('6 in')).toBeCloseTo(0.5);
    expect(parseLength(`1,250'`)).toBe(1250);
    expect(parseLength('12′-6″')).toBeCloseTo(12.5);
    expect(parseLength('10 1/2')).toBe(10.5);
  });

  it('rejects text that is not a length', () => {
    for (const bad of ['', '   ', 'abc', `12'-x"`, `1'2'`, '6"7"', '1/0']) {
      expect(parseLength(bad)).toBeNull();
    }
  });
});

describe('sizes', () => {
  it('formats nominal sizes like systems.size_label', () => {
    expect(formatSize(0.75)).toBe('3/4"');
    expect(formatSize(0.5)).toBe('1/2"');
    expect(formatSize(0.375)).toBe('3/8"');
    expect(formatSize(1.5)).toBe('1-1/2"');
    expect(formatSize(1.25)).toBe('1-1/4"');
    expect(formatSize(4)).toBe('4"');
    expect(formatSize(2.3)).toBe('2.3"');
    expect(formatSizePair(2, 1.5)).toBe('2" x 1-1/2"');
    expect(formatSizePair(2, null)).toBe('2"');
  });

  it('parses mixed numbers and sizes', () => {
    expect(parseMixedNumber('1 1/2')).toBe(1.5);
    expect(parseMixedNumber('1-1/2')).toBe(1.5);
    expect(parseMixedNumber('1/2')).toBe(0.5);
    expect(parseMixedNumber('1½')).toBe(1.5);
    expect(parseMixedNumber('.75')).toBe(0.75);
    expect(parseMixedNumber('-2')).toBe(-2);
    expect(parseMixedNumber('1,234.5')).toBe(1234.5);
    expect(parseMixedNumber('x')).toBeNull();
    expect(parseSize('1-1/2"')).toBe(1.5);
    expect(parseSize('3/4 in')).toBe(0.75);
    expect(parseSize('0')).toBeNull();
  });
});

describe('dates', () => {
  const now = new Date('2026-10-21T15:00:00Z');

  it('treats naive API datetimes as UTC', () => {
    expect(parseApiDate('2026-10-21T12:00:00')?.toISOString()).toBe('2026-10-21T12:00:00.000Z');
    expect(parseApiDate('2026-10-21 12:00:00')?.toISOString()).toBe('2026-10-21T12:00:00.000Z');
    expect(parseApiDate('2026-10-21T12:00:00+02:00')?.toISOString()).toBe(
      '2026-10-21T10:00:00.000Z',
    );
    expect(parseApiDate('garbage')).toBeNull();
    expect(parseApiDate(null)).toBeNull();
  });

  it('formats relative dates', () => {
    expect(formatRelativeDate('2026-10-21T14:59:40Z', now)).toBe('just now');
    expect(formatRelativeDate('2026-10-21T14:55:00Z', now)).toBe('5 min ago');
    expect(formatRelativeDate(new Date(now.getTime() - 3 * 3600_000), now)).toMatch(
      /hr ago|Yesterday/,
    );
    expect(formatRelativeDate(new Date(now.getTime() - 4 * 86400_000), now)).toBe('4 days ago');
    expect(formatRelativeDate('2025-03-04T12:00:00Z', now)).toBe('Mar 4, 2025');
    expect(formatRelativeDate('2026-03-04T12:00:00Z', now)).toBe('Mar 4');
    expect(formatRelativeDate(undefined, now)).toBe(EMPTY);
  });

  it('formats absolute dates', () => {
    expect(formatDateTime('2026-10-21T12:00:00Z')).toMatch(/Oct 21, 2026/);
    expect(formatDateTime('nope')).toBe(EMPTY);
  });
});

describe('misc', () => {
  it('formats bytes and humanizes codes', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(8_564_825)).toBe('8.2 MB');
    expect(humanize('water_closet')).toBe('Water closet');
    expect(humanize(null)).toBe(EMPTY);
  });
});
