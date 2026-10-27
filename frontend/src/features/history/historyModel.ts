/**
 * Pure helpers for showing the change history: type filters, day groups, before → after
 * rows written for estimators, and which items an entry can show on the drawing.
 */
import type { ItemKind } from '@/api/types';
import { VERTICAL_DEFAULTS } from '@/api/typesRisers';
import { ROLE_LABELS, type Role } from '@/features/auth/api';
import { formatNumber, formatSize, humanize, parseApiDate } from '@/lib/format';
import { disciplineLabel, ITEM_STATUS, sheetTypeLabel } from '@/lib/systems';

import type { AuditEventOut, AuditEntityType } from './types';

// ------------------------------------------------------------------ type filter

export interface TypeFilter {
  value: string;
  label: string;
  /** Comma list sent as `entity_type`, or null for everything. */
  types: string | null;
}

export const TYPE_FILTERS: readonly TypeFilter[] = [
  { value: 'all', label: 'All changes', types: null },
  { value: 'pipe', label: 'Pipes', types: 'pipe' },
  { value: 'fitting', label: 'Fittings', types: 'fitting' },
  { value: 'fixture', label: 'Fixtures', types: 'fixture' },
  { value: 'sheet', label: 'Sheets and scales', types: 'sheet,scale' },
  { value: 'document', label: 'Drawing sets and analysis', types: 'document,benchmark' },
  { value: 'approval', label: 'Approvals', types: 'approval' },
  { value: 'project', label: 'Project and settings', types: 'project,settings' },
];

export function typeFilter(value: string | null | undefined): TypeFilter {
  return TYPE_FILTERS.find((f) => f.value === value) ?? TYPE_FILTERS[0]!;
}

// ------------------------------------------------------------------ day groups

export interface DayGroup {
  key: string;
  label: string;
  events: AuditEventOut[];
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}

/** Events (newest first) grouped by local day: Today, Yesterday, then `Mon, Oct 19`. */
export function groupByDay(events: readonly AuditEventOut[], now: Date = new Date()): DayGroup[] {
  const today = dayKey(now);
  const yesterday = dayKey(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1));
  const groups: DayGroup[] = [];
  for (const event of events) {
    const date = parseApiDate(event.created_at) ?? now;
    const key = dayKey(date);
    let group = groups[groups.length - 1];
    if (!group || group.key !== key) {
      const label =
        key === today
          ? 'Today'
          : key === yesterday
            ? 'Yesterday'
            : date.toLocaleDateString('en-US', {
                weekday: 'short',
                month: 'short',
                day: 'numeric',
                ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
              });
      group = { key, label, events: [] };
      groups.push(group);
    }
    group.events.push(event);
  }
  return groups;
}

// ------------------------------------------------------------------ before -> after

export interface NameLookups {
  systemName: (code: string | null | undefined) => string;
  fittingName: (code: string | null | undefined) => string;
  fixtureName: (code: string | null | undefined) => string;
}

export interface ChangeRow {
  label: string;
  before: string | null;
  after: string | null;
}

type Formatter = (value: unknown, names: NameLookups, kind: AuditEntityType) => string;

const str = (v: unknown): string =>
  typeof v === 'string'
    ? v
    : typeof v === 'number' || typeof v === 'boolean'
      ? String(v)
      : JSON.stringify(v);
const text = (v: unknown) => (v == null || v === '' ? '—' : str(v));
const num = (v: unknown) => (typeof v === 'number' ? v : null);
const yesNo = (yes: string, no: string) => (v: unknown) => (v ? yes : no);

const FIELDS: Record<string, { label: string; format: Formatter }> = {
  size_in: { label: 'Size', format: (v) => (num(v) != null ? formatSize(num(v)) : 'None') },
  size2_in: { label: 'Branch size', format: (v) => (num(v) != null ? formatSize(num(v)) : 'None') },
  system: { label: 'System', format: (v, n) => n.systemName(v as string) },
  type: {
    label: 'Type',
    format: (v, n, kind) =>
      kind === 'fixture' ? n.fixtureName(v as string) : n.fittingName(v as string),
  },
  tag: { label: 'Tag', format: text },
  existing: { label: 'Work', format: yesNo('Existing', 'New') },
  material: { label: 'Material', format: (v) => (v ? str(v) : 'From the material list') },
  notes: { label: 'Note', format: text },
  status: {
    label: 'Status',
    format: (v) => ITEM_STATUS[v as keyof typeof ITEM_STATUS]?.label ?? humanize(v as string),
  },
  length_ft: {
    label: 'Length',
    // LF, as the entry's own headline says it ("Drew … pipe (39.2 LF)").
    format: (v) =>
      num(v) != null ? `${formatNumber(num(v), { digits: 1, minDigits: 1 })} LF` : 'Not measured',
  },
  included: { label: 'Takeoff', format: yesNo('Included', 'Excluded') },
  reviewed: { label: 'Review', format: yesNo('Reviewed', 'Not reviewed') },
  sheet_number: { label: 'Sheet number', format: text },
  title: { label: 'Title', format: text },
  discipline: { label: 'Discipline', format: (v) => disciplineLabel(v as string) },
  sheet_type: { label: 'Sheet type', format: (v) => sheetTypeLabel(v as string) },
  scale: { label: 'Scale', format: text },
  name: { label: 'Name', format: text },
  client: { label: 'Client', format: text },
  waste_factor_pct: { label: 'Waste factor', format: (v) => `${formatNumber(num(v))}%` },
  hanger_spacing_ft: {
    label: 'Hanger spacing',
    format: (v) => ((num(v) ?? 0) > 0 ? `${formatNumber(num(v))} ft` : 'Off'),
  },
  include_existing: { label: 'Existing work', format: yesNo('Included', 'Left out') },
  use_llm: { label: 'AI assist', format: yesNo('On', 'Off') },
  show_pricing: { label: 'Pricing', format: yesNo('Shown', 'Hidden') },
  note: { label: 'Note', format: text },
  pipe_ft: { label: 'Pipe', format: (v) => `${formatNumber(num(v))} LF` },
  pipes: { label: 'Pipes', format: (v) => formatNumber(num(v)) },
  fittings: { label: 'Fittings', format: (v) => formatNumber(num(v)) },
  fixtures: { label: 'Fixtures', format: (v) => formatNumber(num(v)) },
  filename: { label: 'File name', format: text },
  sheet: { label: 'Worksheet', format: text },
  header_row: { label: 'Header row', format: text },
  start_row: { label: 'First data row', format: text },
  columns_mapped: { label: 'Columns matched', format: (v) => formatNumber(num(v)) },
  add_items_sheet: { label: 'Items tab', format: yesNo('Added', 'Left out') },
  lines_compared: { label: 'Lines compared', format: (v) => formatNumber(num(v)) },
  email: { label: 'Email', format: text },
  role: {
    label: 'Role',
    format: (v) => ROLE_LABELS[v as Role] ?? humanize(v as string),
  },
  active: { label: 'Access', format: yesNo('Active', 'Deactivated') },
  password_reset: { label: 'Password', format: yesNo('Reset', '—') },
  // Sign-in activity
  ip: { label: 'Address', format: text },
  user_agent: { label: 'Browser', format: text },
};

const feetOr = (fallback: string) => (v: unknown) =>
  num(v) != null ? `${formatNumber(num(v))} ft` : fallback;

/** Settings › Vertical pipe › Single-storey heights, flattened to `vh.<field>` by flattenSettings. */
const HEIGHT_LABELS: Record<keyof typeof VERTICAL_DEFAULTS, string> = {
  piping_elevation_ft: 'Overhead piping',
  roof_deck_ft: 'Roof deck',
  below_slab_ft: 'Below the slab',
  vtr_above_roof_ft: 'Vent above the roof',
  drop_end_ft: 'Drop to no fixture',
};
for (const [key, label] of Object.entries(HEIGHT_LABELS)) {
  const fallback = `Default (${VERTICAL_DEFAULTS[key as keyof typeof VERTICAL_DEFAULTS]} ft)`;
  FIELDS[`vh.${key}`] = { label, format: feetOr(fallback) };
}
Object.assign(FIELDS, {
  typical_floor_height_ft: { label: 'Typical floor height', format: feetOr('Not set') },
  couplings: { label: 'Couplings', format: yesNo('Counted', 'Not counted') },
  levels: {
    label: 'Floor elevations',
    format: (v: unknown) =>
      Array.isArray(v) && v.length > 0
        ? v
            .filter(isRecord)
            .map((l) => `${str(l.name)} ${formatNumber(num(l.elevation_ft))} ft`)
            .join(', ')
        : 'From the drawings',
  },
  coupling_rules: {
    label: 'Coupling rules',
    format: (v: unknown) =>
      Array.isArray(v)
        ? v
            .filter(isRecord)
            .map((r) => {
              const how = [
                r.per_stick
                  ? `per ${num(r.stick_length_ft) ?? 'stick'}${num(r.stick_length_ft) ? ' ft' : ''}`
                  : null,
                r.per_fitting_end ? 'per fitting end' : null,
              ].filter(Boolean);
              return `${str(r.name)}${r.enabled === false ? ' (off)' : ''}: ${how.length ? how.join(' + ') : 'none'}`;
            })
            .join('; ')
        : '—',
  },
} satisfies Record<string, { label: string; format: Formatter }>);

const ROUGH_IN_PARTS: [string, string][] = [
  ['supply_ft', 'supply'],
  ['drain_ft', 'drain'],
  ['rim_ft', 'rim'],
];

/** The label and formatter of a field, including the per-fixture rough-in rows of the settings. */
function fieldFor(
  key: string,
  names: NameLookups,
): { label: string; format: Formatter } | undefined {
  if (key.startsWith('rough_in.')) {
    return {
      label: `Rough-in, ${names.fixtureName(key.slice('rough_in.'.length)).toLowerCase()}`,
      format: (v) => {
        if (!isRecord(v)) return 'Built-in heights';
        const parts = ROUGH_IN_PARTS.filter(([k]) => num(v[k]) != null).map(
          ([k, word]) => `${word} ${formatNumber(num(v[k]))} ft`,
        );
        return parts.length ? parts.join(', ') : 'Built-in heights';
      },
    };
  }
  return FIELDS[key];
}

/**
 * Settings events store the vertical-pipe heights as one nested object: flatten it into one
 * field per height and one per rough-in row, so the Details list names what changed.
 */
function flattenSettings(values: Record<string, unknown>): Record<string, unknown> {
  if (!('vertical_heights' in values)) return values;
  const { vertical_heights: vh, ...rest } = values;
  const heights = isRecord(vh) ? vh : {};
  const out: Record<string, unknown> = { ...rest };
  for (const key of Object.keys(HEIGHT_LABELS)) out[`vh.${key}`] = heights[key] ?? null;
  for (const row of Array.isArray(heights.rough_in) ? heights.rough_in : []) {
    if (isRecord(row) && typeof row.fixture_type === 'string') {
      out[`rough_in.${row.fixture_type}`] = row;
    }
  }
  return out;
}

/** A riser mark's facts the estimator edits, flattened to `riser.<field>` by flattenRiser. */
const RISER_FIELDS: Record<string, { label: string; format: Formatter }> = {
  'riser.length_ft': { label: 'Vertical length', format: feetOr('From the job’s heights') },
  'riser.direction': {
    label: 'Direction',
    format: (v) =>
      v === 'up' ? 'Up' : v === 'down' ? 'Down' : v === 'both' ? 'Up and down' : 'Not stated',
  },
  'riser.level': { label: 'Level of this plan', format: (v) => (v ? str(v) : 'Not set') },
  'riser.bottom_level': { label: 'From level', format: (v) => (v ? str(v) : 'Automatic') },
  'riser.top_level': { label: 'To level', format: (v) => (v ? str(v) : 'Automatic') },
};
Object.assign(FIELDS, RISER_FIELDS);

/** A fitting's riser facts are one nested object: one field per fact, so Details names them. */
function flattenRiser(values: Record<string, unknown>): Record<string, unknown> {
  if (!('riser' in values)) return values;
  const { riser, ...rest } = values;
  const info = isRecord(riser) ? riser : {};
  const out: Record<string, unknown> = { ...rest };
  for (const key of Object.keys(RISER_FIELDS)) out[key] = info[key.slice('riser.'.length)] ?? null;
  return out;
}

/** Geometry is described by the summary ("Moved", "Redrew"); it has no readable value. */
const GEOMETRY = new Set(['points', 'bbox', 'x', 'y']);

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** The per-item before values of a bulk edit, or the event's own before values. */
function beforeFor(event: AuditEventOut, itemId: string | null): Record<string, unknown> {
  const before = event.before ?? {};
  const own = itemId ? before[itemId] : undefined;
  return isRecord(own) ? own : before;
}

/**
 * Readable before → after rows for one event (optionally for one item of a bulk edit).
 * Fields without a readable value (geometry, ids, internal flags) are left out.
 */
export function changeRows(
  event: AuditEventOut,
  names: NameLookups,
  itemId: string | null = null,
): ChangeRow[] {
  const isSettings = event.entity_type === 'settings';
  // A bulk edit keeps its before values per item id; a fitting's own `riser` facts are not that.
  const isBulk =
    !isSettings &&
    (event.item_count > 1 ||
      (event.before != null &&
        Object.entries(event.before).some(([k, v]) => k !== 'riser' && isRecord(v))));
  if (isBulk && !itemId) return [];
  const before = isSettings
    ? flattenSettings(event.before ?? {})
    : flattenRiser(beforeFor(event, itemId));
  const after = isSettings ? flattenSettings(event.after ?? {}) : flattenRiser(event.after ?? {});
  const kind: AuditEntityType =
    (typeof before.kind === 'string' ? (before.kind as AuditEntityType) : null) ??
    event.entity_type;
  const keys = [...new Set([...Object.keys(after), ...Object.keys(before)])].filter(
    (k) => fieldFor(k, names) != null && !GEOMETRY.has(k),
  );
  const rows: ChangeRow[] = [];
  for (const key of keys) {
    const field = fieldFor(key, names)!;
    const hasBefore = key in before;
    const hasAfter = key in after;
    const added = event.action === 'create' || event.action === 'restore';
    if (added && !hasAfter) continue;
    const b = hasBefore && !added ? field.format(before[key], names, kind) : null;
    const a = hasAfter && event.action !== 'delete' ? field.format(after[key], names, kind) : null;
    if (b === a || (b === null && a === '—')) continue;
    rows.push({ label: field.label, before: b, after: a });
  }
  // Creation / deletion snapshots: keep them short and useful.
  const shown =
    event.action === 'create' || event.action === 'delete' || event.action === 'restore'
      ? rows.filter((r) => r.label !== 'Status' && r.label !== 'Note')
      : rows;
  return restatesSummary(shown, keys, event.summary) ? [] : shown;
}

/** Yes/no fields: the summary's word for the new value implies the old one. */
const TOGGLES = new Set([
  'existing',
  'included',
  'reviewed',
  'include_existing',
  'use_llm',
  'show_pricing',
  'add_items_sheet',
  'active',
  'password_reset',
]);

/**
 * One change the headline already says ("Marked P1.1 as reviewed" over Review: Not reviewed →
 * Reviewed; "Uploaded set_basic.pdf" over File name set_basic.pdf): the line under it would
 * only repeat it. Kept when it adds the old value the summary leaves out (a rename's old
 * title), and for edits of several fields.
 */
function restatesSummary(
  rows: readonly ChangeRow[],
  keys: readonly string[],
  summary: string | null | undefined,
): boolean {
  if (rows.length !== 1 || !summary) return false;
  const row = rows[0]!;
  const said = summary.toLowerCase();
  const after = row.after?.toLowerCase();
  if (!after || !said.includes(after)) return false;
  if (row.before == null) return true;
  const key = keys.find((k) => FIELDS[k]?.label === row.label);
  if (key != null && TOGGLES.has(key)) return true;
  // The old value said elsewhere in the summary (not just inside the new one).
  return said.replace(after, ' ').includes(row.before.toLowerCase());
}

// ------------------------------------------------------------------ wording

/** What the server records for changes made before sign-in was turned on (no account). */
const UNKNOWN_ACTOR = 'Unknown user';

/**
 * Who made a change, in plain words. Changes made before sign-in was turned on have no
 * account behind them: "Someone (before sign-in)" instead of "Unknown user".
 */
export function actorLabel(event: { actor_id?: string | null; actor_name: string }): string {
  const name = event.actor_name?.trim();
  if (!name || (event.actor_id == null && name === UNKNOWN_ACTOR)) {
    return 'Someone (before sign-in)';
  }
  return name;
}

const OPENS_QUOTE = /[\s([{‘“—–-]/;
const ENDS_QUOTE = /[\s.,;:!?)\]}’”—–-]/;

/**
 * Typographic quotes for text recorded with straight ones (DESIGN_SYSTEM.md §7.1): “name”,
 * Dana’s, ‘tag’. A double quote after a digit that doesn't close a quotation is an inch
 * mark (2" Vent pipe) and stays as it is.
 */
export function smartQuotes(text: string): string {
  let out = '';
  let openDouble = false;
  let openSingle = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]!;
    const prev = i > 0 ? text[i - 1]! : ' ';
    const next = i + 1 < text.length ? text[i + 1]! : ' ';
    const atStart = OPENS_QUOTE.test(prev);
    const atEnd = ENDS_QUOTE.test(next);
    if (ch === '"') {
      if (atStart && !/\s/.test(next)) {
        out += '“';
        openDouble = true;
      } else if (openDouble && atEnd) {
        out += '”';
        openDouble = false;
      } else {
        out += ch; // inch mark
      }
    } else if (ch === "'") {
      if (/[\p{L}\p{N}]/u.test(prev) && /[\p{L}]/u.test(next)) {
        out += '’'; // Dana’s, can’t
      } else if (atStart && !/\s/.test(next)) {
        out += '‘';
        openSingle = true;
      } else if (openSingle && atEnd) {
        out += '’';
        openSingle = false;
      } else {
        out += /[\p{N}]/u.test(prev) ? ch : '’'; // 12' (feet) stays; users’ etc.
      }
    } else {
      out += ch;
    }
  }
  return out;
}

/** An entry's summary as shown: typographic quotes, nothing else changed. */
export function eventSummary(event: { summary: string }): string {
  return smartQuotes(event.summary);
}

// ------------------------------------------------------------------ drawing links

const ITEM_TYPES = new Set<AuditEntityType>(['pipe', 'fitting', 'fixture']);

/** Item ids an entry can show on its sheet (nothing for deletions and non-item entries). */
export function eventItemIds(event: AuditEventOut): string[] {
  if (event.action === 'delete' || !event.sheet_id) return [];
  if (event.item_ids.length > 0) return event.item_ids;
  if (ITEM_TYPES.has(event.entity_type) && event.entity_id) return [event.entity_id];
  return [];
}

export function isItemEntity(type: AuditEntityType): type is ItemKind {
  return ITEM_TYPES.has(type);
}

/** Group label of an entry, e.g. for screen readers: "Pipe change". */
export function entityLabel(type: AuditEntityType): string {
  switch (type) {
    case 'pipe':
      return 'Pipe';
    case 'fitting':
      return 'Fitting';
    case 'fixture':
      return 'Fixture';
    case 'sheet':
      return 'Sheet';
    case 'scale':
      return 'Scale';
    case 'project':
      return 'Project';
    case 'settings':
      return 'Settings';
    case 'document':
      return 'Drawing set';
    case 'approval':
      return 'Approval';
    case 'benchmark':
      return 'Manual takeoff';
    case 'user':
      return 'Account';
  }
}
