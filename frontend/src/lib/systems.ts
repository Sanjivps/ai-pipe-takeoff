/**
 * Vocabulary lookups (systems, fixture types, fitting types, sizes, sheet labels).
 *
 * The source of truth is `GET /api/meta` (backend `app/systems.py`). Everything here falls
 * back gracefully: before meta loads, or for a code the server doesn't know, you still get a
 * sensible name and a neutral color — never `undefined`.
 *
 *   const vocab = useVocabulary();
 *   vocab.systemColor(pipe.system)   // '#624230'
 *   vocab.systemName(pipe.system)    // 'Sanitary / Waste'
 */
import { useMemo } from 'react';

import { useMeta } from '@/api/hooks';
import type {
  FittingTypeMeta,
  FixtureTypeMeta,
  ItemStatus,
  Meta,
  NominalSizeMeta,
  SheetStatus,
  SystemMeta,
} from '@/api/types';

import { formatSize, humanize } from './format';

export const UNKNOWN_SYSTEM = 'UNKNOWN';
export const FALLBACK_SYSTEM_COLOR = '#6B7280';

/**
 * Static copy of the backend system list (codes, names, colors) used until `/api/meta`
 * loads. Keep in sync with `backend/app/systems.py`.
 */
export const FALLBACK_SYSTEMS: readonly SystemMeta[] = [
  { code: 'SAN', name: 'Sanitary / Waste', category: 'drainage', color: '#624230', aliases: [] },
  { code: 'VENT', name: 'Vent', category: 'vent', color: '#15803D', aliases: [] },
  {
    code: 'STORM',
    name: 'Storm / Roof Drain',
    category: 'drainage',
    color: '#4F46E5',
    aliases: [],
  },
  { code: 'CW', name: 'Domestic Cold Water', category: 'water', color: '#2563EB', aliases: [] },
  { code: 'HW', name: 'Domestic Hot Water', category: 'water', color: '#DC2626', aliases: [] },
  { code: 'HWR', name: 'Hot Water Return', category: 'water', color: '#DB2777', aliases: [] },
  { code: 'GAS', name: 'Natural Gas', category: 'gas', color: '#A28E42', aliases: [] },
  { code: 'CD', name: 'Condensate Drain', category: 'drainage', color: '#0F766E', aliases: [] },
  { code: 'ID', name: 'Indirect Drain', category: 'drainage', color: '#4D7C0F', aliases: [] },
  { code: 'NPW', name: 'Non-Potable Water', category: 'water', color: '#9D174D', aliases: [] },
  { code: 'HHW', name: 'Heating Hot Water', category: 'hydronic', color: '#EA580C', aliases: [] },
  { code: 'CHW', name: 'Chilled Water', category: 'hydronic', color: '#0891B2', aliases: [] },
  { code: 'CNDW', name: 'Condenser Water', category: 'hydronic', color: '#164E63', aliases: [] },
  { code: 'RL', name: 'Refrigerant', category: 'hydronic', color: '#9333EA', aliases: [] },
  { code: 'STEAM', name: 'Steam', category: 'hydronic', color: '#991B1B', aliases: [] },
  { code: 'STEAMC', name: 'Steam Condensate', category: 'hydronic', color: '#86198F', aliases: [] },
  {
    code: UNKNOWN_SYSTEM,
    name: 'No system',
    category: 'other',
    color: FALLBACK_SYSTEM_COLOR,
    aliases: [],
  },
];

/** Standard nominal sizes (inches), used until `/api/meta` loads. */
export const FALLBACK_SIZES: readonly number[] = [
  0.25, 0.375, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 8, 10, 12, 14, 15, 16, 18, 24,
];

// ------------------------------------------------------------------ sheet vocab

export const DISCIPLINE_LABELS: Record<string, string> = {
  plumbing: 'Plumbing',
  mechanical: 'Mechanical',
  mep: 'MEP',
  architectural: 'Architectural',
  electrical: 'Electrical',
  fire: 'Fire protection',
  civil: 'Civil',
  structural: 'Structural',
  other: 'Other',
  unknown: 'Unclassified',
};

export const SHEET_TYPE_LABELS: Record<string, string> = {
  plan: 'Plan',
  enlarged_plan: 'Enlarged plan',
  riser: 'Riser diagram',
  detail: 'Details',
  schedule: 'Schedule',
  legend: 'Legend',
  specs: 'Specifications',
  cover: 'Cover',
  other: 'Other',
};

export type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger';

export const SHEET_STATUS: Record<SheetStatus, { label: string; tone: Tone }> = {
  pending: { label: 'Queued', tone: 'neutral' },
  analyzing: { label: 'Analyzing', tone: 'accent' },
  ready: { label: 'Ready', tone: 'success' },
  skipped: { label: 'Not analyzed', tone: 'neutral' },
  error: { label: 'Failed', tone: 'danger' },
};

export const ITEM_STATUS: Record<ItemStatus, { label: string; tone: Tone }> = {
  auto: { label: 'Detected', tone: 'neutral' },
  verified: { label: 'Verified', tone: 'success' },
  edited: { label: 'Edited', tone: 'accent' },
};

export const disciplineLabel = (code: string | null | undefined): string =>
  (code && DISCIPLINE_LABELS[code]) || humanize(code);

export const sheetTypeLabel = (code: string | null | undefined): string =>
  (code && SHEET_TYPE_LABELS[code]) || humanize(code);

/** "Plumbing plan", "Plan", or null when neither discipline nor type is known. */
export function sheetKindText(discipline: string, sheetType: string): string | null {
  const knownDiscipline = discipline && discipline !== 'unknown' && discipline !== 'other';
  const knownType = sheetType && sheetType !== 'other';
  if (knownDiscipline && knownType) {
    return `${disciplineLabel(discipline)} ${sheetTypeLabel(sheetType).toLowerCase()}`;
  }
  if (knownDiscipline) return disciplineLabel(discipline);
  if (knownType) return sheetTypeLabel(sheetType);
  return null;
}

// ------------------------------------------------------------------ vocabulary

export interface Vocabulary {
  /** True once `/api/meta` has loaded (otherwise fallbacks are in use). */
  loaded: boolean;
  /** Vision-LLM assists are configured on the server. */
  llmAvailable: boolean;
  systems: readonly SystemMeta[];
  fixtureTypes: readonly FixtureTypeMeta[];
  fittingTypes: readonly FittingTypeMeta[];
  sizes: readonly NominalSizeMeta[];
  /** Always returns a system (synthesized for unknown codes). */
  system: (code: string | null | undefined) => SystemMeta;
  systemName: (code: string | null | undefined) => string;
  systemColor: (code: string | null | undefined) => string;
  fixtureTypeName: (code: string | null | undefined) => string;
  fittingTypeName: (code: string | null | undefined) => string;
  sizeLabel: (sizeIn: number | null | undefined) => string;
}

/** Build lookups from `/api/meta` (or fallbacks when `meta` is undefined). Pure. */
export function buildVocabulary(meta: Meta | undefined): Vocabulary {
  const systems = meta?.systems.length ? meta.systems : FALLBACK_SYSTEMS;
  const fixtureTypes = meta?.fixture_types ?? [];
  const fittingTypes = meta?.fitting_types ?? [];
  const sizes = meta?.nominal_sizes.length
    ? meta.nominal_sizes
    : FALLBACK_SIZES.map((value) => ({ value, label: formatSize(value) }));

  const systemByCode = new Map(systems.map((s) => [s.code.toUpperCase(), s]));
  const fixtureByCode = new Map(fixtureTypes.map((f) => [f.code, f]));
  const fittingByCode = new Map(fittingTypes.map((f) => [f.code, f]));
  const sizeByValue = new Map(sizes.map((s) => [s.value, s.label]));

  const system = (code: string | null | undefined): SystemMeta => {
    const key = (code || UNKNOWN_SYSTEM).toUpperCase();
    const found = systemByCode.get(key);
    if (found) return found;
    const unknown = systemByCode.get(UNKNOWN_SYSTEM);
    return {
      code: key,
      name: code ? key : (unknown?.name ?? 'No system'),
      category: 'other',
      color: unknown?.color ?? FALLBACK_SYSTEM_COLOR,
      aliases: [],
    };
  };

  return {
    loaded: Boolean(meta),
    llmAvailable: meta?.llm_available ?? false,
    systems,
    fixtureTypes,
    fittingTypes,
    sizes,
    system,
    systemName: (code) => system(code).name,
    systemColor: (code) => system(code).color,
    fixtureTypeName: (code) => (code && fixtureByCode.get(code)?.name) || humanize(code),
    fittingTypeName: (code) => (code && fittingByCode.get(code)?.name) || humanize(code),
    sizeLabel: (sizeIn) => (sizeIn != null && sizeByValue.get(sizeIn)) || formatSize(sizeIn),
  };
}

/** Vocabulary lookups backed by `useMeta()`, with fallbacks while loading. */
export function useVocabulary(): Vocabulary {
  const { data } = useMeta();
  return useMemo(() => buildVocabulary(data), [data]);
}

/**
 * Pick black or white text for a label drawn on `hex` (WCAG relative luminance).
 * Accepts `#rgb` or `#rrggbb`; unknown input returns dark text.
 */
export function readableTextColor(hex: string): '#0F172A' | '#FFFFFF' {
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex.trim());
  if (!m?.[1]) return '#0F172A';
  const raw = m[1].length === 3 ? [...m[1]].map((c) => c + c).join('') : m[1];
  const [r, g, b] = [0, 2, 4].map((i) => {
    const c = parseInt(raw.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return luminance > 0.4 ? '#0F172A' : '#FFFFFF';
}
