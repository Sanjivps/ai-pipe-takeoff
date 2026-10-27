/**
 * TypeScript mirror of the backend API contract (`backend/app/schemas.py`) plus the
 * `/api/meta` vocabularies (`backend/app/systems.py::meta_payload`) and `/api/health`.
 *
 * Conventions
 * - Field names are identical to the Python models (snake_case on the wire).
 * - Response models (`*Out`, `SheetDetail`, `Takeoff`, ...) list every field as present:
 *   Pydantic serializes defaults, so a field with a default is never missing — it may be `null`.
 * - Request models (`*Create`, `*Update`, ...) mark defaulted fields optional (`?`).
 * - Geometry is in display-space PDF points (origin top-left, y down, 1 pt = 1/72 in).
 * - Lengths are feet, sizes are nominal inches. Datetimes are ISO-8601 strings
 *   (see `parseApiDate` in `lib/format.ts`).
 *
 * Keep this file in sync with `schemas.py`.
 */

import type {
  CouplingRule,
  HangerRule,
  LevelOut,
  LevelSetting,
  RiserInfo,
  VerticalHeights,
} from './typesRisers';

export type {
  CouplingRule,
  HangerRule,
  LevelOut,
  LevelSetting,
  RiserInfo,
  RiserReport,
  RiserRunOut,
  RoughIn,
  VerticalHeights,
} from './typesRisers';

/** ISO-8601 datetime string as serialized by the backend. */
export type IsoDateTime = string;

/** `[x, y]` in display-space PDF points. */
export type Point = [number, number];

/** `[x0, y0, x1, y1]` with x0 <= x1 and y0 <= y1, display-space PDF points. */
export type BBox = [number, number, number, number];

/**
 * `detector` = a suggestion of the symbol detector on a scanned sheet: flagged for review and
 * not counted in the takeoff until the estimator accepts it (marks it verified or edits it).
 */
export type ItemSource = 'auto' | 'manual' | 'detector';
/** `auto` = untouched detection, `verified` = confirmed by the estimator, `edited` = changed. */
export type ItemStatus = 'auto' | 'verified' | 'edited';
export type JobStatus = 'queued' | 'running' | 'done' | 'error';
export type DocStatus = 'queued' | 'processing' | 'ready' | 'error';
export type SheetStatus = 'pending' | 'analyzing' | 'ready' | 'skipped' | 'error';
export type DocumentKind = 'vector' | 'raster' | 'mixed';
export type JobKind = 'analyze_document' | 'reanalyze_sheet' | 'find_similar';
/** `measured` = derived from dimension strings on the drawing. */
/**
 * text: scale note; measured: from dimension strings; inferred: estimated from the lettering
 * height (a half-size print with nothing to measure); calibrated: set by the estimator.
 */
export type ScaleSource =
  'text' | 'measured' | 'inferred' | 'calibrated' | 'llm' | 'default' | 'none';
export type ViewKind = 'plan' | 'riser' | 'detail' | 'other';

/** Disciplines produced by the sheet classifier (`pipeline/types.py::Discipline`). */
export type Discipline =
  | 'plumbing'
  | 'mechanical'
  | 'mep'
  | 'architectural'
  | 'electrical'
  | 'fire'
  | 'civil'
  | 'structural'
  | 'other'
  | 'unknown';

/** Sheet types produced by the sheet classifier (`pipeline/types.py::SheetType`). */
export type SheetType =
  | 'plan'
  | 'enlarged_plan'
  | 'riser'
  | 'detail'
  | 'schedule'
  | 'legend'
  | 'specs'
  | 'cover'
  | 'other';

/** System codes defined in `systems.py`. API fields stay `string` (unknown codes may appear). */
export type KnownSystemCode =
  | 'SAN'
  | 'VENT'
  | 'STORM'
  | 'CW'
  | 'HW'
  | 'HWR'
  | 'GAS'
  | 'CD'
  | 'HHW'
  | 'CHW'
  | 'CNDW'
  | 'RL'
  | 'UNKNOWN';

/** The three kinds of takeoff items an estimator edits on a sheet. */
export type ItemKind = 'pipe' | 'fitting' | 'fixture';

// ------------------------------------------------------------------ settings

export interface MaterialRule {
  /** SYSTEMS code */
  system: string;
  min_size_in: number;
  max_size_in: number;
  /** e.g. "PVC DWV Sch 40", "Copper Type L" */
  material: string;
  stick_length_ft: number;
  /** Optional pricing; 0 = not priced. */
  unit_cost_per_ft: number;
}

/**
 * Project settings. `PUT /projects/{pid}/settings` replaces the whole object, so always
 * send a complete value (load it, change fields, send it back).
 */
export interface ProjectSettings {
  /** Applied to pipe LF. */
  waste_factor_pct: number;
  /** Include "(E)" existing pipe in material totals. */
  include_existing: boolean;
  /** Use vision-LLM assists when an API key is configured. */
  use_llm: boolean;
  /** Spacing for pipe no hanger rule covers; 0 disables hanger line items altogether. */
  hanger_spacing_ft: number;
  /**
   * Hanger spacing per material and size (first match wins). null / absent = the defaults
   * (`DEFAULT_HANGER_RULES`); [] = `hanger_spacing_ft` for all pipe.
   */
  hanger_rules?: HangerRule[] | null;
  /** Count hangers on pipe below the slab (default off: buried pipe is bedded, not hung). */
  hangers_below_slab?: boolean;
  /** fitting type -> $/ea */
  fitting_unit_cost: Record<string, number>;
  /** fixture type -> $/ea */
  fixture_unit_cost: Record<string, number>;
  /** Empty -> catalog defaults (the GET fills defaults in). */
  materials: MaterialRule[];
  /** Project-wide style key -> system code, or null to mark a style as "not a pipe". */
  style_overrides: Record<string, string | null>;
  /**
   * Pricing is outside the takeoff scope. Off (default): the takeoff's cost fields are null
   * and the exports have no cost columns.
   */
  show_pricing: boolean;
  /**
   * The project's client Excel template, if one was uploaded. Managed by
   * `/projects/{pid}/export-template`; `PUT /settings` keeps the stored value.
   */
  export_template: ExportTemplate | null;
  /**
   * Estimator edits of the material rules read from the specifications, by rule key. Managed
   * by `/projects/{pid}/material-rules`; `PUT /settings` keeps the stored value.
   */
  spec_rule_edits?: Record<
    string,
    { material?: string | null; stick_length_ft?: number | null; enabled?: boolean | null }
  > | null;
  /** Floor elevations entered by the estimator (win over the drawings); see typesRisers.ts. */
  levels?: LevelSetting[];
  /** Typical floor-to-floor height for levels neither the drawings nor `levels` give. */
  typical_floor_height_ft?: number | null;
  /** Single-storey heights (piping elevation, roof deck, below slab, rough-in); null = not entered. */
  vertical_heights?: VerticalHeights | null;
  /** Count couplings per material rule (default on). */
  couplings?: boolean;
  /** Empty -> the default rules (`DEFAULT_COUPLING_RULES`). */
  coupling_rules?: CouplingRule[];
}

/** Where the takeoff goes in the client's Excel template (`backend/app/schemas_exports.py`). */
export interface ExportTemplate {
  /** The name the template was uploaded as. */
  filename: string;
  /** Worksheet the takeoff rows are written to. */
  sheet: string;
  header_row: number;
  /** First data row; its style is copied to rows added below it. */
  start_row: number;
  /** Takeoff field key -> template column letter, e.g. `{ description: 'B', quantity: 'E' }`. */
  columns: Record<string, string>;
  categories: TakeoffCategory[];
  /** Append a "Takeoff Items" tab with the source of every quantity. */
  add_items_sheet: boolean;
  uploaded_at: IsoDateTime | null;
}

// ------------------------------------------------------------------ projects

export interface ProjectCreate {
  name: string;
  client?: string | null;
  notes?: string | null;
}

export interface ProjectUpdate {
  name?: string | null;
  client?: string | null;
  notes?: string | null;
}

export interface ProjectStats {
  documents: number;
  sheets: number;
  sheets_analyzed: number;
  /** Sheets marked reviewed, included or not (kept for compatibility). */
  sheets_reviewed: number;
  /** Sheets counted in the takeoff: the base for review progress. */
  sheets_included: number;
  /** Reviewed sheets among the included ones. */
  sheets_included_reviewed: number;
  pipes: number;
  fittings: number;
  fixtures: number;
  /**
   * Plan pipe: new pipe on included sheets that the takeoff counts. Excludes existing pipe,
   * reference-only pipe (`reference_pipe_ft`) and the vertical riser pipe the takeoff
   * computes, so the takeoff's measured total is higher by that riser LF.
   */
  total_pipe_ft: number;
  /** Counted existing ("(E)") pipe. */
  existing_pipe_ft: number;
  /** New auto pipe shown in reference-only views, riser diagrams or details: not counted. */
  reference_pipe_ft?: number;
  /**
   * Counted vertical pipe on included sheets: exactly the vertical part of the takeoff
   * summary. Absent on older servers.
   */
  vertical_pipe_ft?: number;
  /**
   * Measured pipe (plan + vertical) for the project's default takeoff filters: the takeoff
   * summary's `total_pipe_ft`, so it matches the project header and the Takeoff tab. Absent
   * on older servers; read it with `measuredPipeFt` (`lib/projectStats`), which falls back
   * to `total_pipe_ft`.
   */
  measured_pipe_ft?: number;
  /**
   * The default takeoff's `summary.items_to_review`: counted items the viewer still flags,
   * kept live. With the sheets not reviewed it decides "Approved, review open". Absent on
   * older servers.
   */
  items_to_review?: number;
  /** True while any analysis job for the project is queued or running. Absent on older servers. */
  analyzing?: boolean;
  /** Drawing sets whose analysis failed (stopped ones not counted). Absent on older servers. */
  documents_failed?: number;
  /** Drawing sets whose analysis someone stopped. */
  documents_stopped?: number;
  /** Sheets that couldn't be read or traced (status `error`). */
  sheets_failed?: number;
}

export interface ProjectOut {
  id: string;
  name: string;
  client: string | null;
  notes: string | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  stats: ProjectStats;
  /** Current takeoff approval; `null` when the takeoff is not approved. */
  approval: ApprovalInfo | null;
}

/** A takeoff approval (`backend/app/schemas_audit.py`). */
export interface ApprovalInfo {
  approved: boolean;
  /** The takeoff changed after it was approved (quantities differ from the approved ones). */
  stale: boolean;
  approved_by: string | null;
  approved_at: IsoDateTime | null;
  note: string | null;
  takeoff_hash: string | null;
  /** Review work open when it was approved (sheets not reviewed, items to review); 0 before kept. */
  open_sheets?: number;
  open_items?: number;
}

// ------------------------------------------------------------- docs / jobs

export interface DocumentOut {
  id: string;
  project_id: string;
  filename: string;
  page_count: number;
  status: DocStatus;
  kind: DocumentKind | null;
  error: string | null;
  created_at: IsoDateTime;
  /** Uploaded format: a PDF set, or a CAD drawing (DXF, or DWG converted to DXF). */
  source_format?: DocumentSourceFormat;
  /** Status `error` because someone pressed Stop: shown as stopped, not failed. */
  stopped?: boolean;
}

export type DocumentSourceFormat = 'pdf' | 'dxf' | 'dwg';

export interface JobOut {
  id: string;
  project_id: string;
  document_id: string | null;
  sheet_id: string | null;
  kind: JobKind;
  status: JobStatus;
  /** 0..1 */
  progress: number;
  /**
   * A short full sentence about the current step ("Reading sheet 3 of 7"); when the job
   * finishes, its summary ("Analysis finished: 7 sheets, 1,445 LF of pipe"). Show it as is.
   */
  message: string | null;
  error: string | null;
  /**
   * 1-based step of a multi-step job, when the server reports it. `jobStepLabel`
   * (`lib/projectStats`) turns `step` and `steps` into "Step 2 of 3".
   */
  step?: number | null;
  /** Number of steps in a multi-step job, when the server reports it. */
  steps?: number | null;
  created_at: IsoDateTime;
  finished_at: IsoDateTime | null;
  /** A finished drawing-set analysis: seconds per step and per sheet (diagnostics). */
  timings?: JobTimings | null;
  /** Ended because someone pressed Stop (status `error`). */
  stopped?: boolean;
}

export interface JobTimings {
  /** extract, title_blocks, legend, detect */
  stages: Record<string, number>;
  sheets: { sheet: string; page: number; seconds: number; stages: Record<string, number> }[];
  seconds?: number;
}

export interface UploadResult {
  document: DocumentOut;
  job: JobOut;
}

// ------------------------------------------------------------------- sheets

/** A print size the estimator can pick for a sheet whose print size is not known. */
export interface PrintSizeOut {
  /** "Half size (22 × 34)", "24 × 36 (ARCH D) fitted to the page". */
  label: string;
  /** The printed scale × factor = the scale on this page. */
  factor: number;
}

export interface ScaleOut {
  pts_per_ft: number | null;
  text: string | null;
  source: ScaleSource;
  nts: boolean;
  confidence: number;
  warning: string | null;
  /**
   * The print size is not known: `pts_per_ft` is a provisional guess, and the lengths measured
   * with it are provisional until the estimator calibrates or picks the print size.
   */
  needs_calibration?: boolean;
  /** The scale as printed (the note at full size) where the value in use depends on the print size. */
  printed_pts_per_ft?: number | null;
  /** Print sizes to pick from, largest factor first (with `printed_pts_per_ft`). */
  print_sizes?: PrintSizeOut[];
}

export interface ViewOut {
  id: number;
  bbox: BBox;
  title: string | null;
  number: string | null;
  kind: ViewKind;
  scale: ScaleOut;
  /** Reference-only view: its auto-detected items are counted elsewhere (backend app/schemas_views.py). */
  reference?: ViewReference | null;
}

export interface ViewReference {
  kind: 'enlarged' | 'duplicate' | 'matchline';
  /**
   * enlarged: the enlarged plan's sheet number; items count there while it is in the takeoff.
   * matchline: the sheet that continues the plan, when the matchline names it.
   */
  sheet: string | null;
  /** duplicate: the view on the same sheet whose items count */
  view: number | null;
  items: 'all' | 'fixtures';
  /** items 'fixtures': tags drawn on both plans (null = every fixture repeats) */
  tags?: string[] | null;
  note: string;
}

export interface SheetCounts {
  pipes: number;
  fittings: number;
  fixtures: number;
  /** New pipe the takeoff counts on this sheet (without computed risers). */
  pipe_ft: number;
  /** Existing ("(E)") pipe, left out of the takeoff by default. */
  existing_pipe_ft: number;
  /**
   * New auto pipe shown for reference (an enlarged-plan area counted on another sheet, a
   * repeated plan, riser diagrams and details): not counted on this sheet.
   */
  reference_pipe_ft?: number;
  /** Of `fixtures`, those shown for reference and counted on another sheet. */
  reference_fixtures?: number;
  /** Items the viewer flags for review (same rule as the viewer's Needs review). */
  needs_review?: number;
}

export interface SheetOut {
  id: string;
  project_id: string;
  document_id: string;
  page_index: number;
  sheet_number: string | null;
  title: string | null;
  /** A `Discipline` value; typed loosely because the server may add values. */
  discipline: string;
  /** A `SheetType` value; typed loosely because the server may add values. */
  sheet_type: string;
  /** Display-space width in points. */
  width: number;
  height: number;
  rotation: number;
  image_url: string;
  thumb_url: string;
  image_dpi: number;
  has_vector: boolean;
  is_raster: boolean;
  status: SheetStatus;
  /** Counted in the takeoff. */
  included: boolean;
  /** Estimator marked the sheet as reviewed. */
  reviewed: boolean;
  scale: ScaleOut;
  views: ViewOut[];
  warnings: string[];
  counts: SheetCounts;
  /** Floor elevations printed on the sheet (riser diagrams, sections). */
  levels?: LevelOut[];
  /** Riser diagram: riser tag -> its pipe label ('WS-1' -> '4"S CI'). */
  riser_labels?: Record<string, string>;
  /** Why the sheet started out of the takeoff (a FOR REFERENCE ONLY stamp, a "work by the
   *  landlord" note), as read on it; null when nothing was read. */
  reference_note?: string | null;
}

/** `''` clears `sheet_number` / `title`. */
export interface SheetUpdate {
  sheet_number?: string | null;
  title?: string | null;
  discipline?: string | null;
  sheet_type?: string | null;
  included?: boolean | null;
  reviewed?: boolean | null;
}

/**
 * Set a sheet's (or one view's) scale. Provide exactly one of:
 * `pts_per_ft`, `preset` (e.g. `1/4" = 1'-0"`), or `p1` + `p2` + `distance_ft` (calibration).
 */
export interface ScaleSet {
  /** null/omitted = whole sheet (all views without explicit NTS). */
  view_id?: number | null;
  pts_per_ft?: number | null;
  p1?: Point | null;
  p2?: Point | null;
  /** Real distance between p1 and p2, in feet. */
  distance_ft?: number | null;
  preset?: string | null;
  /**
   * The print size as a share of full size (0.5 = half size): every view whose scale depends
   * on the print size takes its printed scale × this factor.
   */
  print_factor?: number | null;
}

/** One view's scale in a {@link ScaleRestore}. */
export interface ViewScale {
  id: number;
  scale: ScaleOut;
}

/**
 * Put a sheet's scales back as an earlier response showed them (undo of a scale change):
 * the sheet scale, the listed views' scales and the sheet warnings the change cleared (only
 * scale warnings come back).
 */
export interface ScaleRestore {
  scale: ScaleOut;
  views: ViewScale[];
  warnings: string[];
}

// -------------------------------------------------------------------- items

export interface PipeOut {
  id: string;
  sheet_id: string;
  points: Point[];
  system: string;
  size_in: number | null;
  size_label: string | null;
  existing: boolean;
  material: string | null;
  /** null when no scale applies (NTS view / uncalibrated). */
  length_ft: number | null;
  view_id: number | null;
  style: string | null;
  confidence: number;
  source: ItemSource;
  status: ItemStatus;
  notes: string | null;
  /**
   * Basis of the material: "Estimator", 'Label "4"S PVC"', "Spec 22 13 16 2.2 (P3.0)",
   * "Default catalog". Filled on takeoff pipes; "Estimator" or null in a sheet's detail.
   */
  material_source?: string | null;
  /** The pipe's own label when it names a material, e.g. '4"S PVC' (`app.pipeline.materials`). */
  material_label?: string | null;
  /** Takeoff pipes: above or below grade (drawing level + system). */
  location?: 'above_grade' | 'below_grade' | null;
}

export interface PipeCreate {
  /** At least two points. */
  points: Point[];
  system?: string;
  size_in?: number | null;
  existing?: boolean;
  material?: string | null;
  notes?: string | null;
}

export interface PipeUpdate {
  points?: Point[] | null;
  system?: string | null;
  size_in?: number | null;
  existing?: boolean | null;
  material?: string | null;
  /** Omit to let the server mark the pipe `edited`. */
  status?: ItemStatus | null;
  notes?: string | null;
}

export interface FittingOut {
  id: string;
  sheet_id: string;
  x: number;
  y: number;
  type: string;
  system: string;
  size_in: number | null;
  size2_in: number | null;
  size_label: string | null;
  /** Existing ("(E)") fitting, excluded from purchase totals by default. */
  existing: boolean;
  view_id: number | null;
  confidence: number;
  source: ItemSource;
  status: ItemStatus;
  /** In-line components: the plan tag ('BV-1'); risers: the riser tag ('WS-1'). */
  tag?: string | null;
  /** Type `riser` only: the riser mark's facts. */
  riser?: RiserInfo | null;
}

export interface FittingCreate {
  x: number;
  y: number;
  type: string;
  system?: string;
  size_in?: number | null;
  size2_in?: number | null;
  existing?: boolean;
  tag?: string | null;
  riser?: RiserInfo | null;
}

export interface FittingUpdate {
  x?: number | null;
  y?: number | null;
  type?: string | null;
  system?: string | null;
  size_in?: number | null;
  size2_in?: number | null;
  existing?: boolean | null;
  status?: ItemStatus | null;
  tag?: string | null;
  riser?: RiserInfo | null;
}

export interface FixtureOut {
  id: string;
  sheet_id: string;
  bbox: BBox;
  type: string;
  tag: string | null;
  system: string | null;
  view_id: number | null;
  confidence: number;
  source: ItemSource;
  status: ItemStatus;
}

export interface FixtureCreate {
  bbox: BBox;
  type: string;
  tag?: string | null;
}

export interface FixtureUpdate {
  bbox?: BBox | null;
  type?: string | null;
  tag?: string | null;
  status?: ItemStatus | null;
}

/** Count-by-example: the estimator boxes one symbol, the server finds the rest. */
export interface FindSimilarRequest {
  bbox: BBox;
  /** Fixture type to assign to matches. */
  type: string;
  tag?: string | null;
  scope?: 'sheet' | 'project';
  /** Similarity 0..1 (default 0.8). */
  threshold?: number;
}

export interface FindSimilarResult {
  /** New manual fixtures, one per match nothing counted yet. */
  created: FixtureOut[];
  matched_sheets: number;
  /**
   * Matches an existing fixture already stands for (same box, or a detected fixture placed
   * at its tag next to the symbol); not created again. Read with `?? 0`: older servers omit it.
   */
  already_counted: number;
}

export type BulkOp = 'update' | 'delete' | 'verify';

export interface BulkItems {
  op: BulkOp;
  pipe_ids?: string[];
  fitting_ids?: string[];
  fixture_ids?: string[];
  /** For op=update: applied to every selected item where applicable. */
  system?: string | null;
  size_in?: number | null;
  existing?: boolean | null;
  type?: string | null;
}

/**
 * Undo of a delete (`POST /sheets/{id}/items/restore`): the deleted items as the API returned
 * them. They come back with the same ids, source, confidence and status; items the history
 * does not show deleted from the sheet are skipped (the caller recreates those).
 */
export interface ItemsRestore {
  pipes?: PipeOut[];
  fittings?: FittingOut[];
  fixtures?: FixtureOut[];
}

export interface StyleStatOut {
  style: string;
  width: number;
  color: string;
  dashes: string;
  layer: string;
  n_segments: number;
  total_length: number;
  ortho_ratio: number;
  label_hits: number;
  classification: string | null;
  score: number;
  sample: BBox | null;
  /** The estimator set this style's reading on this sheet or project-wide (older servers: absent). */
  overridden?: 'sheet' | 'project' | null;
}

export interface SheetDetail {
  sheet: SheetOut;
  pipes: PipeOut[];
  fittings: FittingOut[];
  fixtures: FixtureOut[];
  style_stats: StyleStatOut[];
  /**
   * Ids of items in the sheet's riser diagrams that the takeoff counts although those views
   * repeat the plans (a single-storey job: the drop marks behind its vertical pipe and the
   * riser-only fittings). Their review flags are items to review (backend
   * `ReviewScope.diagram_items`). Empty on older servers.
   */
  diagram_items: string[];
}

export interface ReanalyzeRequest {
  /** Merged into the sheet's overrides: style key -> system code, or null = not a pipe. */
  style_overrides?: Record<string, string | null>;
  /** Keep manual / verified / edited items (default true). */
  keep_reviewed?: boolean;
}

// ------------------------------------------------------------------ takeoff

export type TakeoffCategory = 'pipe' | 'fitting' | 'fixture' | 'hanger';
export type TakeoffUnit = 'LF' | 'EA';

export interface TakeoffLine {
  category: TakeoffCategory;
  system: string | null;
  system_name: string | null;
  /** e.g. '2" PVC DWV Sch 40 — Sanitary / Waste' */
  description: string;
  /** Fitting / fixture type code. */
  item_type: string | null;
  size_in: number | null;
  size_label: string | null;
  size2_label: string | null;
  material: string | null;
  /** LF for pipe (before waste), EA otherwise. */
  quantity: number;
  unit: TakeoffUnit;
  waste_pct: number;
  quantity_with_waste: number;
  /** Pipe only: ceil(LF with waste / stick length). */
  sticks: number | null;
  unit_cost: number | null;
  extended_cost: number | null;
  existing: boolean;
  /** Sheet numbers contributing to this line. */
  sheets: string[];
  /** Sheet number -> quantity contributed by that sheet. */
  by_sheet: Record<string, number>;
  /** Fixture tag (e.g. `WC-1`) when the line is a tagged fixture. */
  tag: string | null;
  /** The drawing items counted in this line (hanger lines: the pipes they come from). */
  item_refs: ItemRef[];
  /**
   * How a derived quantity was worked out: couplings ("ceil(23.80 LF / 10 ft) = 3 sticks + 14
   * fitting ends"), vertical riser pipe ("WS-1: LEVEL 1 0'-0\" to LEVEL 2 14'-0\" = 14 LF").
   */
  basis?: string | null;
  /** The list an estimator puts the line in when not its category's: valves and specialties. */
  group?: TakeoffGroup | null;
  /** Fixture lines: fixture, equipment, specialty or a connection to equipment by others. */
  subcategory?: FixtureSubcategory | null;
  /** Why the quantity is not confirmed yet ("no system", "no size", "height assumed"). */
  needs_data?: string | null;
}

export type TakeoffGroup = 'valves_specialties';
export type FixtureSubcategory = 'fixture' | 'equipment' | 'specialty' | 'by_others';

/** One drawing item behind a takeoff line (traceability). */
export interface ItemRef {
  sheet_id: string;
  /** Same label as the `by_sheet` keys. */
  sheet_label: string;
  kind: ItemKind;
  id: string;
}

export interface TakeoffSummary {
  total_pipe_ft: number;
  total_pipe_ft_with_waste: number;
  /** Counted fittings and components; computed couplings are counted apart (`couplings`). */
  fittings: number;
  fixtures: number;
  /** Couplings worked out per material rule (coupling lines with a basis). */
  couplings: number;
  by_system_ft: Record<string, number>;
  total_cost: number | null;
  /** Counted items the viewer still flags (the "items still need review" warning). */
  items_to_review?: number;
  /** Valves and specialties (lines of group `valves_specialties`), within fittings / fixtures. */
  valves_specialties?: number;
  /** Measured pipe on lines that need no more data, and the rest. */
  confirmed_pipe_ft?: number;
  needs_data_pipe_ft?: number;
  /** Lines of any category with `needs_data`. */
  needs_data_lines?: number;
}

export interface Takeoff {
  project_id: string;
  generated_at: IsoDateTime;
  lines: TakeoffLine[];
  summary: TakeoffSummary;
  /** e.g. "P1.0B has no scale — pipe lengths excluded" */
  warnings: string[];
  sheets_included: string[];
  /** Current takeoff approval; `null` when the takeoff is not approved. */
  approval: ApprovalInfo | null;
}

/** Query options shared by the takeoff endpoint and the CSV / XLSX exports. */
export interface TakeoffQuery {
  /** Overrides the project setting when given. */
  includeExisting?: boolean;
  /** Restrict to these sheets (ids). Omitted or empty = all included sheets. */
  sheetIds?: string[];
}

// ------------------------------------------------------------- meta / health

export type SystemCategory = 'drainage' | 'vent' | 'water' | 'gas' | 'hydronic' | 'other';

export interface SystemMeta {
  code: string;
  name: string;
  category: SystemCategory;
  /** Hex color used for overlays and exports. */
  color: string;
  /** Upper-case label tokens. */
  aliases: string[];
}

export interface FixtureTypeMeta {
  code: string;
  name: string;
  /** Typical plan tag abbreviations, upper-case. */
  tags: string[];
  /** Systems usually connected. */
  systems: string[];
}

export interface FittingTypeMeta {
  code: string;
  name: string;
}

export interface NominalSizeMeta {
  /** Nominal inches. */
  value: number;
  /** Estimator notation, e.g. `1-1/2"`. */
  label: string;
}

export type LlmUnavailableReason = 'no_key' | 'disabled_by_server' | 'key_rejected' | (string & {});

/** `GET /api/meta` */
export interface Meta {
  systems: SystemMeta[];
  fixture_types: FixtureTypeMeta[];
  fitting_types: FittingTypeMeta[];
  nominal_sizes: NominalSizeMeta[];
  llm_available: boolean;
  /**
   * Why AI assist is unavailable, when it is: no API key, turned off with LLM_DISABLED, or the
   * key was rejected. Absent on servers that don't report it.
   */
  llm_reason?: LlmUnavailableReason | null;
  /** Upload size limit in MB. */
  max_upload_mb: number;
  /** Page limit per uploaded PDF. Absent on servers that don't report it. */
  max_pages?: number | null;
}

/** `GET /api/health` */
export interface Health {
  status: 'ok' | (string & {});
  llm_available: boolean;
  version: string;
}

/** FastAPI error body. `detail` is a string, or a list for 422 validation errors. */
export interface ApiErrorBody {
  /** `string`, or `ValidationErrorItem[]` for 422s; anything else is treated as unknown. */
  detail?: unknown;
}

export interface ValidationErrorItem {
  loc: (string | number)[];
  msg: string;
  type: string;
}
