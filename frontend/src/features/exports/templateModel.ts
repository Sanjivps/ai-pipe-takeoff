/**
 * Pure helpers for the Excel template card: column <-> field mapping, select options and
 * the wording of the summary line.
 */
import type { TakeoffCategory } from '@/api/types';
import type { SelectOption } from '@/components/ui';
import { formatInteger } from '@/lib/format';

import type { ExportTemplateInfo, PreviewValue, TemplateColumn, TemplateFieldInfo } from './types';

/** Select value for "nothing is written to this column". */
export const NO_FIELD = '__none__';

export const CATEGORY_OPTIONS: { value: TakeoffCategory; label: string }[] = [
  { value: 'pipe', label: 'Pipe' },
  { value: 'fitting', label: 'Fittings' },
  { value: 'fixture', label: 'Fixtures' },
  { value: 'hanger', label: 'Hangers' },
];

/** Column letter -> 1-based index (A = 1, AA = 27); 0 for anything else. */
export function columnIndex(letter: string): number {
  const s = letter.trim().toUpperCase();
  if (!/^[A-Z]{1,3}$/.test(s)) return 0;
  let n = 0;
  for (const ch of s) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n;
}

/**
 * Write `field` to column `letter` (or nothing when `field` is null). A field lives in one
 * column only, and a column holds one field: whatever was there before is unmapped.
 */
export function assignField(
  columns: Readonly<Record<string, string>>,
  letter: string,
  field: string | null,
): Record<string, string> {
  const next: Record<string, string> = {};
  for (const [key, col] of Object.entries(columns)) {
    if (col === letter || key === field) continue;
    next[key] = col;
  }
  if (field) next[field] = letter;
  return next;
}

/** Field options for one template column; fields used by another column say where. */
export function fieldOptions(
  fields: readonly TemplateFieldInfo[],
  columns: Readonly<Record<string, string>>,
  letter: string,
): SelectOption[] {
  return [
    { value: NO_FIELD, label: 'Leave empty' },
    ...fields.map((f) => {
      const usedIn = columns[f.key];
      return {
        value: f.key,
        label: f.label,
        textValue: f.label,
        description:
          usedIn && usedIn !== letter
            ? `Now in column ${usedIn}. Choosing it here moves it.`
            : f.description,
      };
    }),
  ];
}

/** Columns of the preview table: the mapped ones, in sheet order. */
export function mappedColumns(info: ExportTemplateInfo): TemplateColumn[] {
  return info.columns
    .filter((c) => c.field)
    .sort((a, b) => columnIndex(a.column) - columnIndex(b.column));
}

export function fieldLabel(info: ExportTemplateInfo, key: string | null): string | null {
  if (!key) return null;
  return info.fields.find((f) => f.key === key)?.label ?? key;
}

/** How a preview value reads in a cell. */
export function previewText(value: PreviewValue | undefined): string {
  if (value === null || value === undefined || value === '') return '';
  if (typeof value === 'number') {
    return Number.isInteger(value)
      ? value.toLocaleString('en-US')
      : value.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }
  return value;
}

/**
 * "18 lines will be written to the “Material Takeoff” worksheet, rows 8–25." / "… Your template
 * has 21 blank rows; 96 more are inserted above the totals."
 */
export function placementText(info: ExportTemplateInfo): string {
  const { template, line_count: n, rows_available: room, footer_row: footer } = info;
  if (n === 0) return 'Nothing to write yet: the takeoff has no lines of the kinds chosen below.';
  const lines = `${formatInteger(n)} ${n === 1 ? 'line' : 'lines'} will be written to the “${template.sheet}” worksheet`;
  const last = template.start_row + n - 1;
  const rows =
    n === 1
      ? `row ${formatInteger(template.start_row)}`
      : `rows ${formatInteger(template.start_row)}–${formatInteger(last)}`;
  if (room !== null && footer !== null && n > room) {
    const extra = n - room;
    return `${lines}. Your template has ${formatInteger(room)} blank ${room === 1 ? 'row' : 'rows'}; ${formatInteger(extra)} more ${
      extra === 1 ? 'is' : 'are'
    } inserted above the totals.`;
  }
  return `${lines}, ${rows}.`;
}
