/**
 * Formatting and parsing for quantities, sizes and dates, in estimator notation.
 *
 * Every formatter accepts `null`/`undefined`/non-finite input and returns `EMPTY` ('—'),
 * so table cells never show "NaN" or "null". Render numbers with the `.num` (or Tailwind
 * `tabular-nums`) class so columns align.
 */

/** Placeholder for missing values. */
export const EMPTY = '—';

type Maybe<T> = T | null | undefined;

const isNum = (value: Maybe<number>): value is number =>
  typeof value === 'number' && Number.isFinite(value);

const numberFormats = new Map<string, Intl.NumberFormat>();
function nf(min: number, max: number): Intl.NumberFormat {
  const key = `${min}:${max}`;
  let fmt = numberFormats.get(key);
  if (!fmt) {
    fmt = new Intl.NumberFormat('en-US', {
      minimumFractionDigits: min,
      maximumFractionDigits: max,
    });
    numberFormats.set(key, fmt);
  }
  return fmt;
}

// ------------------------------------------------------------------ numbers

export interface NumberFormatOptions {
  /** Max fraction digits (default 1). */
  digits?: number;
  /** Min fraction digits (default 0; set equal to `digits` for fixed decimals). */
  minDigits?: number;
}

/** `1234.56` -> `1,234.6`. */
export function formatNumber(
  value: Maybe<number>,
  { digits = 1, minDigits = 0 }: NumberFormatOptions = {},
): string {
  if (!isNum(value)) return EMPTY;
  const out = nf(Math.min(minDigits, digits), digits).format(value);
  return out === '-0' ? '0' : out;
}

/** `1234.4` -> `1,234`. */
export function formatInteger(value: Maybe<number>): string {
  return formatNumber(value, { digits: 0 });
}

/** `1234.5` -> `$1,234.50`; whole dollars when `cents` is false. */
export function formatCurrency(
  value: Maybe<number>,
  { cents = true }: { cents?: boolean } = {},
): string {
  if (!isNum(value)) return EMPTY;
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: cents ? 2 : 0,
    maximumFractionDigits: cents ? 2 : 0,
  }).format(value);
}

/** Percent given in percent units: `10` -> `10%`, `12.5` -> `12.5%`. */
export function formatPercent(value: Maybe<number>, digits = 1): string {
  if (!isNum(value)) return EMPTY;
  return `${formatNumber(value, { digits })}%`;
}

/** Fraction 0..1 as percent: `0.42` -> `42%`. */
export function formatFraction(value: Maybe<number>, digits = 0): string {
  if (!isNum(value)) return EMPTY;
  return `${formatNumber(value * 100, { digits })}%`;
}

/** `1234.56, 'LF'` -> `1,234.6 LF`; `12, 'EA'` -> `12 EA`. */
export function formatQuantity(value: Maybe<number>, unit: 'LF' | 'EA' | (string & {})): string {
  if (!isNum(value)) return EMPTY;
  const digits = unit === 'EA' ? 0 : 1;
  return `${formatNumber(value, { digits, minDigits: digits })} ${unit}`;
}

/** Singular/plural with count: `pluralize(1, 'sheet')` -> `1 sheet`, `(3, 'sheet')` -> `3 sheets`. */
export function pluralize(count: number, singular: string, plural = `${singular}s`): string {
  return `${formatInteger(count)} ${count === 1 ? singular : plural}`;
}

// ------------------------------------------------------------------ lengths

/**
 * Feet as feet-inches, rounded to the nearest inch: `123.333` -> `123'-4"`, `0.5` -> `0'-6"`,
 * `11.999` -> `12'-0"`. Thousands are grouped: `1,234'-5"`.
 */
export function formatFeetInches(feet: Maybe<number>): string {
  if (!isNum(feet)) return EMPTY;
  const totalInches = Math.round(Math.abs(feet) * 12);
  const ft = Math.floor(totalInches / 12);
  const inches = totalInches % 12;
  const sign = feet < 0 && totalInches > 0 ? '-' : '';
  return `${sign}${nf(0, 0).format(ft)}'-${inches}"`;
}

/** Feet as decimal: `123.44` -> `123.4 ft` (set `unit: false` to omit the unit). */
export function formatFeet(
  feet: Maybe<number>,
  { digits = 1, unit = true }: { digits?: number; unit?: boolean } = {},
): string {
  if (!isNum(feet)) return EMPTY;
  const text = formatNumber(feet, { digits, minDigits: digits });
  return unit ? `${text} ft` : text;
}

export type LengthFormat = 'ftin' | 'decimal';

/** Format a length in feet in the user's preferred notation. */
export function formatLength(feet: Maybe<number>, mode: LengthFormat = 'decimal'): string {
  return mode === 'ftin' ? formatFeetInches(feet) : formatFeet(feet);
}

// ------------------------------------------------------------------ sizes

const FRACTIONS: ReadonlyArray<[number, string]> = [
  [0.125, '1/8'],
  [0.25, '1/4'],
  [0.375, '3/8'],
  [0.5, '1/2'],
  [0.625, '5/8'],
  [0.75, '3/4'],
  [0.875, '7/8'],
];

/**
 * Nominal pipe size as estimators write it (mirrors `systems.size_label`):
 * `0.75` -> `3/4"`, `1.5` -> `1-1/2"`, `4` -> `4"`.
 */
export function formatSize(sizeIn: Maybe<number>): string {
  if (!isNum(sizeIn)) return EMPTY;
  const whole = Math.trunc(sizeIn);
  const frac = Math.round((sizeIn - whole) * 1000) / 1000;
  if (frac === 0) return `${whole}"`;
  const match = FRACTIONS.find(([value]) => Math.abs(value - frac) < 1e-3);
  if (!match) return `${Number(sizeIn.toFixed(3))}"`;
  return whole === 0 ? `${match[1]}"` : `${whole}-${match[1]}"`;
}

/** Reducer-style size pair: `(2, 1.5)` -> `2" x 1-1/2"`; a single size when `b` is missing. */
export function formatSizePair(a: Maybe<number>, b: Maybe<number>): string {
  if (!isNum(b)) return formatSize(a);
  return `${formatSize(a)} x ${formatSize(b)}`;
}

// ------------------------------------------------------------------ parsing

const UNICODE_FRACTIONS: Record<string, string> = {
  '¼': ' 1/4',
  '½': ' 1/2',
  '¾': ' 3/4',
  '⅛': ' 1/8',
  '⅜': ' 3/8',
  '⅝': ' 5/8',
  '⅞': ' 7/8',
};

/**
 * Parse a mixed number: `1.5`, `1 1/2`, `1-1/2`, `1/2`, `1½`, `1,234.5`.
 * Returns `null` when the text is not a number.
 */
export function parseMixedNumber(input: string): number | null {
  let text = input.trim();
  for (const [glyph, replacement] of Object.entries(UNICODE_FRACTIONS)) {
    text = text.split(glyph).join(replacement);
  }
  text = text.replace(/,/g, '').trim();
  if (!text) return null;

  const negative = text.startsWith('-');
  if (negative) text = text.slice(1).trim();

  let value: number | null = null;
  let m: RegExpExecArray | null;
  if ((m = /^(\d+(?:\.\d+)?)$/.exec(text)) || (m = /^(\.\d+)$/.exec(text))) {
    value = Number(m[1]);
  } else if ((m = /^(\d+)\s*\/\s*(\d+)$/.exec(text))) {
    const den = Number(m[2]);
    value = den === 0 ? null : Number(m[1]) / den;
  } else if ((m = /^(\d+)(?:\s+|\s*-\s*)(\d+)\s*\/\s*(\d+)$/.exec(text))) {
    const den = Number(m[3]);
    value = den === 0 ? null : Number(m[1]) + Number(m[2]) / den;
  }
  if (value === null || !Number.isFinite(value)) return null;
  return negative ? -value : value;
}

/**
 * Parse a user-typed number field: plain numbers with optional thousands separators,
 * fractions and mixed numbers. Returns `null` when empty or invalid.
 */
export function parseNumberInput(input: string): number | null {
  return parseMixedNumber(input);
}

/**
 * Parse a length typed by an estimator into feet. Accepts:
 * `12'-6"`, `12' 6"`, `12'6"`, `12'`, `6"`, `12'-6 1/2"`, `12.5`, `12.5 ft`, `12 ft 6 in`,
 * `6 in`, `1,250'`. Plain numbers are feet. Returns `null` when the text is not a length.
 */
export function parseLength(input: string): number | null {
  let text = input
    .trim()
    .toLowerCase()
    .replace(/[’‘′`]/g, "'")
    .replace(/[”“″]/g, '"')
    .replace(/''/g, '"');
  if (!text) return null;
  text = text
    .replace(/\b(?:feet|foot|ft)\b\.?/g, "'")
    .replace(/\b(?:inches|inch|in)\b\.?/g, '"')
    .trim();

  const footIdx = text.indexOf("'");
  const hasInchMark = text.includes('"');

  if (footIdx === -1 && !hasInchMark) return parseMixedNumber(text);

  let feet = 0;
  let rest = text;
  if (footIdx !== -1) {
    const feetPart = text.slice(0, footIdx).trim();
    const parsedFeet = parseMixedNumber(feetPart);
    if (parsedFeet === null) return null;
    feet = parsedFeet;
    rest = text.slice(footIdx + 1).trim();
    if (rest.includes("'")) return null;
  }

  rest = rest.replace(/^-\s*/, '').trim();
  let inches = 0;
  if (rest) {
    if (!rest.endsWith('"') && footIdx === -1) return null;
    const inchText = rest.replace(/"$/, '').trim();
    if (inchText.includes('"')) return null;
    if (inchText) {
      const parsedInches = parseMixedNumber(inchText);
      if (parsedInches === null || parsedInches < 0) return null;
      inches = parsedInches;
    }
  }
  const sign = feet < 0 ? -1 : 1;
  return feet + (sign * inches) / 12;
}

/** Parse a pipe size typed by a user: `1-1/2"`, `1 1/2`, `0.75`, `3/4"` -> inches. */
export function parseSize(input: string): number | null {
  const text = input
    .trim()
    .replace(/[”“″]/g, '"')
    .replace(/(?:"|in\.?|inch(?:es)?)$/i, '');
  const value = parseMixedNumber(text);
  return value !== null && value > 0 ? value : null;
}

// ------------------------------------------------------------------ dates

/**
 * Parse an API datetime. Naive ISO strings (no `Z`/offset, as SQLite datetimes often are)
 * are treated as UTC. Returns `null` for invalid input.
 */
export function parseApiDate(value: Maybe<string | Date>): Date | null {
  if (!value) return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  const hasZone = /(?:z|[+-]\d{2}:?\d{2})$/i.test(value.trim());
  const isDateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value.trim());
  const normalized = hasZone || isDateOnly ? value : `${value.trim().replace(' ', 'T')}Z`;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/**
 * Short relative date for lists: `just now`, `5 min ago`, `3 hr ago`, `Yesterday`,
 * `4 days ago`, `Mar 4`, `Mar 4, 2025`.
 */
export function formatRelativeDate(value: Maybe<string | Date>, now: Date = new Date()): string {
  const date = parseApiDate(value);
  if (!date) return EMPTY;
  const diff = now.getTime() - date.getTime();
  if (diff < 45_000) return 'just now';
  if (diff < HOUR) return `${Math.max(1, Math.round(diff / MINUTE))} min ago`;

  const dayDiff = Math.round((startOfDay(now) - startOfDay(date)) / DAY);
  if (dayDiff === 0) return `${Math.floor(diff / HOUR)} hr ago`;
  if (dayDiff === 1) return 'Yesterday';
  if (dayDiff < 7) return `${dayDiff} days ago`;

  const sameYear = date.getFullYear() === now.getFullYear();
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    ...(sameYear ? {} : { year: 'numeric' }),
  });
}

/** `Oct 21, 2026, 3:04 PM`. */
export function formatDateTime(value: Maybe<string | Date>): string {
  const date = parseApiDate(value);
  if (!date) return EMPTY;
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

/** `Oct 21, 2026`. */
export function formatDate(value: Maybe<string | Date>): string {
  const date = parseApiDate(value);
  if (!date) return EMPTY;
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

// ------------------------------------------------------------------ misc

/** `1536` -> `1.5 KB`, `8_564_825` -> `8.2 MB`. */
export function formatBytes(bytes: Maybe<number>): string {
  if (!isNum(bytes) || bytes < 0) return EMPTY;
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${formatNumber(value, { digits: value < 10 ? 1 : 0 })} ${units[unit]}`;
}

/** `water_closet` -> `Water closet` (fallback label for unknown codes). */
export function humanize(code: Maybe<string>): string {
  if (!code) return EMPTY;
  const text = code.replace(/[_-]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1).toLowerCase();
}
