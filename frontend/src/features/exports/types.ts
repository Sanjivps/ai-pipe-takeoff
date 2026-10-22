/**
 * Client Excel template API models (mirror of `backend/app/schemas_exports.py`).
 * `ExportTemplate` itself lives in `@/api/types` because `ProjectSettings` carries it.
 */
import type { ExportTemplate, TakeoffCategory } from '@/api/types';

/** Our takeoff-line fields a template column can be filled with. */
export type TemplateFieldKey =
  | 'line_no'
  | 'category'
  | 'description'
  | 'system'
  | 'system_name'
  | 'size_label'
  | 'size2_label'
  | 'material'
  | 'item_type'
  | 'quantity'
  | 'unit'
  | 'quantity_with_waste'
  | 'sticks'
  | 'existing'
  | 'sheets'
  | 'tag'
  | 'notes';

/** One column of the template's header row. */
export interface TemplateColumn {
  /** Column letter, e.g. `E`. */
  column: string;
  /** Header text in the template (`''` when blank). */
  header: string;
  /** The field written to it, if any. */
  field: string | null;
}

export interface TemplateFieldInfo {
  key: string;
  label: string;
  description: string;
}

export type PreviewValue = string | number | null;

/** `GET /projects/{pid}/export-template`: the mapping plus what it will produce. */
export interface ExportTemplateInfo {
  template: ExportTemplate;
  /** Worksheet names in workbook order. */
  sheets: string[];
  columns: TemplateColumn[];
  fields: TemplateFieldInfo[];
  /** Data rows before the template's totals / footer; `null` = no limit. */
  rows_available: number | null;
  /** First row below the data block (totals, notes), if any. */
  footer_row: number | null;
  /** Takeoff lines that will be written. */
  line_count: number;
  /** First rows as they will be written: column letter -> value. */
  preview: Record<string, PreviewValue>[];
  /** Plain sentences about what may not carry over or still needs a choice. */
  warnings: string[];
}

/** `PUT /projects/{pid}/export-template`. A new sheet or header row without `columns` re-detects them. */
export interface ExportTemplateUpdate {
  sheet?: string;
  header_row?: number;
  start_row?: number;
  columns?: Record<string, string>;
  categories?: TakeoffCategory[];
  add_items_sheet?: boolean;
}

/** `GET /projects/{pid}/export-template/sources`: another project's template, offered to reuse. */
export interface ExportTemplateSource {
  project_id: string;
  project_name: string;
  filename: string;
  uploaded_at: string | null;
}
