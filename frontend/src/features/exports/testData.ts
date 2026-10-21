/** Test data for the export features (imported only by tests). */
import type { ExportTemplate } from '@/api/types';

import type { ExportTemplateInfo, TemplateFieldInfo } from './types';

export const TEMPLATE_FIELDS: TemplateFieldInfo[] = [
  { key: 'line_no', label: 'Line number', description: '1, 2, 3 … in takeoff order' },
  { key: 'description', label: 'Description', description: 'e.g. 4" PVC DWV Sch 40' },
  { key: 'size_label', label: 'Size', description: 'e.g. 4"' },
  { key: 'material', label: 'Material', description: 'e.g. PVC DWV Sch 40' },
  {
    key: 'quantity',
    label: 'Quantity',
    description: 'LF for pipe (before waste), EA for the rest',
  },
  { key: 'unit', label: 'Unit', description: 'LF or EA' },
  {
    key: 'quantity_with_waste',
    label: 'Quantity with waste',
    description: 'Pipe LF plus the waste factor',
  },
  {
    key: 'sheets',
    label: 'Sheets',
    description: 'Sheets the quantity comes from, e.g. P1.0, P1.1',
  },
  { key: 'notes', label: 'Notes', description: 'Existing work and source sheets in words' },
];

export function makeTemplate(overrides: Partial<ExportTemplate> = {}): ExportTemplate {
  return {
    filename: 'ACME takeoff form.xlsx',
    sheet: 'Material Takeoff',
    header_row: 7,
    start_row: 8,
    columns: {
      line_no: 'A',
      description: 'B',
      size_label: 'C',
      quantity: 'E',
      unit: 'F',
      notes: 'G',
    },
    categories: ['pipe', 'fitting', 'fixture', 'hanger'],
    add_items_sheet: true,
    uploaded_at: '2026-10-21T12:00:00Z',
    ...overrides,
  };
}

export function makeTemplateInfo(overrides: Partial<ExportTemplateInfo> = {}): ExportTemplateInfo {
  const template = overrides.template ?? makeTemplate();
  const headers: Record<string, string> = {
    A: 'Item',
    B: 'Description',
    C: 'Size',
    D: 'Material',
    E: 'Qty',
    F: 'UOM',
    G: 'Notes',
  };
  const byLetter = Object.fromEntries(Object.entries(template.columns).map(([f, l]) => [l, f]));
  return {
    template,
    sheets: ['Material Takeoff', 'Notes'],
    columns: Object.entries(headers).map(([column, header]) => ({
      column,
      header,
      field: byLetter[column] ?? null,
    })),
    fields: TEMPLATE_FIELDS,
    rows_available: 21,
    footer_row: 29,
    line_count: 3,
    preview: [
      {
        A: 1,
        B: '4" PVC DWV Sch 40 — Sanitary / Waste',
        C: '4"',
        E: 120.5,
        F: 'LF',
        G: 'Sheet P1.0A',
      },
      { A: 2, B: '4" x 2" Tee — Sanitary / Waste', C: '4"', E: 3, F: 'EA', G: 'Sheet P1.0A' },
      { A: 3, B: 'Water Closet (WC)', C: null, E: 6, F: 'EA', G: 'Sheets P1.0A, P1.0B' },
    ],
    warnings: [],
    ...overrides,
  };
}
