/**
 * Pure helpers for the project settings form: change detection, validation (mirrors the
 * server's `project_settings.validate`) and the size-range options of the materials table.
 */
import type { MaterialRule, NominalSizeMeta, ProjectSettings } from '@/api/types';
import { formatSize } from '@/lib/format';

/** `min_size_in` meaning "no lower bound" and `max_size_in` meaning "no upper bound". */
export const ANY_MIN_SIZE = 0;
export const ANY_MAX_SIZE = 99;

/** Structural equality for JSON-like values (key order does not matter). */
export function deepEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, i) => deepEqual(item, b[i]));
  }
  const ra = a as Record<string, unknown>;
  const rb = b as Record<string, unknown>;
  const keys = new Set([...Object.keys(ra), ...Object.keys(rb)]);
  for (const key of keys) {
    if (!deepEqual(ra[key], rb[key])) return false;
  }
  return true;
}

export interface MaterialRuleErrors {
  material?: string;
  size?: string;
  stick?: string;
  cost?: string;
}

export interface SettingsErrors {
  waste?: string;
  hanger?: string;
  /** Same length as `materials`; `null` for a valid row. */
  materials: (MaterialRuleErrors | null)[];
}

const isFiniteNumber = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n);

export function validateMaterialRule(rule: MaterialRule): MaterialRuleErrors | null {
  const errors: MaterialRuleErrors = {};
  if (!rule.material.trim()) errors.material = 'Enter a material.';
  if (!isFiniteNumber(rule.min_size_in) || !isFiniteNumber(rule.max_size_in)) {
    errors.size = 'Choose a size range.';
  } else if (rule.min_size_in > rule.max_size_in) {
    errors.size = 'The smallest size is larger than the largest.';
  }
  if (!isFiniteNumber(rule.stick_length_ft) || rule.stick_length_ft <= 0) {
    errors.stick = 'Stick length must be more than 0 ft.';
  }
  if (!isFiniteNumber(rule.unit_cost_per_ft) || rule.unit_cost_per_ft < 0) {
    errors.cost = 'Price can’t be negative.';
  }
  return Object.keys(errors).length > 0 ? errors : null;
}

export function validateSettings(settings: ProjectSettings): SettingsErrors {
  const errors: SettingsErrors = { materials: settings.materials.map(validateMaterialRule) };
  const waste = settings.waste_factor_pct;
  if (!isFiniteNumber(waste) || waste < 0 || waste > 100) {
    errors.waste = 'Enter a waste factor from 0 to 100%.';
  }
  const hanger = settings.hanger_spacing_ft;
  if (!isFiniteNumber(hanger) || hanger < 0) {
    errors.hanger = 'Enter 0 or more feet.';
  }
  return errors;
}

export function hasErrors(errors: SettingsErrors): boolean {
  return Boolean(errors.waste || errors.hanger || errors.materials.some(Boolean));
}

/** Number of rows with an error, for the save bar. */
export function errorCount(errors: SettingsErrors): number {
  return (errors.waste ? 1 : 0) + (errors.hanger ? 1 : 0) + errors.materials.filter(Boolean).length;
}

export interface SizeOption {
  /** Select value: the number as a string. */
  value: string;
  label: string;
}

/**
 * Options for a size-range bound: "Any size" first (min) or last (max), then the nominal
 * sizes, plus any off-list value already in use so it stays selectable.
 */
export function sizeOptions(
  bound: 'min' | 'max',
  sizes: readonly NominalSizeMeta[],
  inUse: readonly number[] = [],
): SizeOption[] {
  const any = bound === 'min' ? ANY_MIN_SIZE : ANY_MAX_SIZE;
  const labels = new Map<number, string>(sizes.map((s) => [s.value, s.label]));
  for (const value of inUse) {
    if (isFiniteNumber(value) && value !== any && !labels.has(value)) {
      labels.set(value, formatSize(value));
    }
  }
  const nominal = [...labels.entries()]
    .filter(([value]) => value !== any)
    .sort(([a], [b]) => a - b)
    .map(([value, label]) => ({ value: String(value), label }));
  const anyOption = { value: String(any), label: 'Any size' };
  return bound === 'min' ? [anyOption, ...nominal] : [...nominal, anyOption];
}

/** "2-1/2\" to 4\"", "Up to 2\"", "2\" and up", "All sizes". */
export function describeSizeRange(rule: Pick<MaterialRule, 'min_size_in' | 'max_size_in'>): string {
  const hasMin = rule.min_size_in > ANY_MIN_SIZE;
  const hasMax = rule.max_size_in < ANY_MAX_SIZE;
  if (hasMin && hasMax) return `${formatSize(rule.min_size_in)} to ${formatSize(rule.max_size_in)}`;
  if (hasMax) return `Up to ${formatSize(rule.max_size_in)}`;
  if (hasMin) return `${formatSize(rule.min_size_in)} and up`;
  return 'All sizes';
}

/** A blank rule for "Add material". */
export function newMaterialRule(system = 'SAN'): MaterialRule {
  return {
    system,
    min_size_in: ANY_MIN_SIZE,
    max_size_in: ANY_MAX_SIZE,
    material: '',
    stick_length_ft: 20,
    unit_cost_per_ft: 0,
  };
}

/** Copy of `items` with the element at `from` moved to `to` (clamped). */
export function moveItem<T>(items: readonly T[], from: number, to: number): T[] {
  const next = [...items];
  if (from < 0 || from >= next.length) return next;
  const target = Math.max(0, Math.min(next.length - 1, to));
  const [item] = next.splice(from, 1);
  if (item !== undefined) next.splice(target, 0, item);
  return next;
}

/**
 * Why AI assist is off, for whoever runs the server (shown to admins behind "Details"). An
 * unknown or missing reason (older server) names both settings rather than guessing.
 */
export function llmOffMessage(reason: string | null | undefined): string {
  switch (reason) {
    case 'no_key':
      return 'No Anthropic API key is configured. Set ANTHROPIC_API_KEY on the server and restart it.';
    case 'disabled_by_server':
      // LLM_DISABLED=1 (with or without a key), or the AI library isn't installed.
      return 'It is turned off on this server (LLM_DISABLED). Remove that setting and restart the server to turn it on.';
    case 'key_rejected':
      return 'The server’s Anthropic API key was rejected. Check ANTHROPIC_API_KEY on the server and restart it.';
    default:
      return 'Either no Anthropic API key is set (ANTHROPIC_API_KEY) or AI assist is turned off (LLM_DISABLED). Check both on the server and restart it.';
  }
}


/**
 * Headers over the controls start where the controls' text starts (cell padding + border +
 * the small control's own padding), so a column reads with one left edge. Numeric headers
 * end where the value ends: at the "ft" suffix, or the input's own padding.
 */
export const CONTROL_INSET = 'group-data-[dense]/table:pl-[17px]';
export const SUFFIX_INSET_END = 'group-data-[dense]/table:pr-[19px]';
export const CONTROL_INSET_END = 'group-data-[dense]/table:pr-[17px]';
