/**
 * TypeScript mirror of `backend/app/schemas_benchmark.py` (validation against a manual
 * takeoff). Same conventions as `@/api/types`: snake_case fields, response fields always
 * present (may be `null`), request fields with defaults optional.
 */
import type { IsoDateTime, ItemRef } from '@/api/types';

/** What a spreadsheet column holds. `length` is LF, `count` is EA, `quantity` takes the Unit column. */
export type ColumnRole =
  | 'description'
  | 'size'
  | 'system'
  | 'material'
  | 'quantity'
  | 'length'
  | 'count'
  | 'unit'
  | 'category'
  | 'sheet'
  | 'tag'
  | 'notes';

export type LineCategory = 'pipe' | 'fitting' | 'valve' | 'fixture' | 'other';
export type CompareCategory = 'pipe' | 'fitting' | 'valve' | 'fixture';
/** `missing` = only in the manual takeoff; `extra` = only in the takeoff. */
export type RowStatus = 'match' | 'over' | 'under' | 'missing' | 'extra';

export interface WorksheetMapping {
  name: string;
  included: boolean;
  /** 1-based; null = no header row. */
  header_row: number | null;
  /** Role -> 0-based column index. */
  columns: Partial<Record<ColumnRole, number>>;
  detected: boolean;
  note: string | null;
}

export interface WorksheetPreview {
  name: string;
  /** From row 1, as text. */
  rows: string[][];
  n_rows: number;
  n_cols: number;
}

export interface ManualLine {
  worksheet: string;
  row: number;
  text: string;
  category: LineCategory | null;
  system: string | null;
  size_in: number | null;
  size2_in: number | null;
  size_label: string | null;
  item_type: string | null;
  material: string | null;
  quantity: number | null;
  unit: 'LF' | 'EA' | null;
  existing: boolean;
  sheet_ref: string | null;
  tag: string | null;
  compared: boolean;
  reason_code: string | null;
  reason: string | null;
  notes: string[];
}

export interface BenchmarkStats {
  rows_read: number;
  lines: number;
  compared: number;
  not_compared: number;
  by_category: Record<string, number>;
  not_compared_by_reason: Record<string, number>;
}

export interface BenchmarkSettings {
  pipe_tolerance_pct: number;
  pipe_tolerance_lf: number;
  fitting_tolerance_pct: number;
  valve_tolerance_pct: number;
  fixture_tolerance_pct: number;
  /** null = automatic (on when the manual takeoff lists existing work). */
  include_existing: boolean | null;
  accept_total_lf_pct: number;
  accept_system_lf_pct: number;
  accept_size_lf_pct: number;
  accept_size_min_lf: number;
  accept_fitting_type_pct: number;
  accept_review_minutes_per_sheet: number;
}

export interface BenchmarkOut {
  id: string;
  project_id: string;
  name: string;
  filename: string;
  size_bytes: number;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  stats: BenchmarkStats;
  warnings: string[];
}

export interface BenchmarkDetail extends BenchmarkOut {
  mapping: WorksheetMapping[];
  settings: BenchmarkSettings;
  lines: ManualLine[];
  previews: WorksheetPreview[];
}

export interface BenchmarkUpdate {
  name?: string;
  mapping?: WorksheetMapping[];
  settings?: BenchmarkSettings;
  redetect?: boolean;
}

export interface ManualRef {
  worksheet: string;
  row: number;
  text: string;
  quantity: number;
  sheet_ref: string | null;
}

export interface ComparisonRow {
  key: string;
  category: CompareCategory;
  /** null: compared across systems (or a fixture). */
  system: string | null;
  system_name: string | null;
  size_in: number | null;
  size_label: string | null;
  item_type: string | null;
  item_name: string | null;
  existing: boolean;
  label: string;
  unit: 'LF' | 'EA';
  ours: number;
  theirs: number;
  difference: number;
  difference_pct: number | null;
  status: RowStatus;
  our_sheets: string[];
  our_by_sheet: Record<string, number>;
  our_descriptions: string[];
  our_items: ItemRef[];
  manual_refs: ManualRef[];
  manual_materials: string[];
  our_material: string | null;
}

export interface ComparisonTotal {
  key: string;
  label: string;
  unit: 'LF' | 'EA';
  ours: number;
  theirs: number;
  difference: number;
  difference_pct: number | null;
  status: RowStatus;
  rows: number;
  rows_matched: number;
}

export interface SheetEffort {
  sheet_id: string | null;
  sheet: string;
  additions: number;
  edits: number;
  deletions: number;
  verified: number;
  other: number;
  active_minutes: number | null;
}

export interface CorrectionEffort {
  source: 'history' | 'items';
  note: string;
  sheets: SheetEffort[];
  additions: number;
  edits: number;
  deletions: number | null;
  verified: number;
  active_minutes: number | null;
  events: number;
}

export interface AcceptanceCheck {
  id: string;
  criterion: string;
  threshold: string;
  method: string;
  measured: string;
  /** null: to be measured / confirmed. */
  passed: boolean | null;
}

export interface Comparison {
  benchmark_id: string;
  project_id: string;
  generated_at: IsoDateTime;
  settings: BenchmarkSettings;
  include_existing: boolean;
  granularity: Record<string, 'system' | 'all'>;
  notes: string[];
  rows: ComparisonRow[];
  systems: ComparisonTotal[];
  categories: ComparisonTotal[];
  status_counts: Record<RowStatus, number>;
  pipe_agreement_pct: number | null;
  count_agreement_pct: number | null;
  not_compared: ManualLine[];
  /** Vertical pipe (LF) read from riser diagrams, left out: the manual takeoff lists none. */
  left_out_vertical_ft?: number;
  /** Fittings and VTRs of those riser diagrams, left out likewise. */
  left_out_vertical_items?: number;
  /** Calculated couplings left out: the manual takeoff lists none. */
  left_out_couplings?: number;
  takeoff_warnings: string[];
  correction: CorrectionEffort | null;
  acceptance: AcceptanceCheck[];
}
