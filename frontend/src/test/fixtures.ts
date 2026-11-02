/**
 * Factories for API objects in tests. Every field is filled with a realistic default;
 * pass overrides for what the test cares about.
 *
 *   const sheet = makeSheet({ status: 'analyzing' });
 *   const detail = makeSheetDetail({ pipes: [makePipe({ system: 'SAN' })] });
 */
import type {
  DocumentOut,
  FittingOut,
  FixtureOut,
  Health,
  JobOut,
  Meta,
  PipeOut,
  ProjectOut,
  ProjectSettings,
  SheetDetail,
  SheetOut,
  Takeoff,
} from '@/api/types';
import { FALLBACK_SYSTEMS } from '@/lib/systems';

let seq = 0;
const nextId = (prefix: string) => `${prefix}${(++seq).toString(16).padStart(8, '0')}`;
const NOW = '2026-10-21T12:00:00Z';

export function makeProject(overrides: Partial<ProjectOut> = {}): ProjectOut {
  return {
    id: nextId('proj'),
    name: 'Redwood Elementary Renovation',
    client: 'Acme Mechanical',
    notes: null,
    created_at: NOW,
    updated_at: NOW,
    stats: {
      documents: 1,
      sheets: 18,
      sheets_analyzed: 18,
      sheets_reviewed: 3,
      sheets_included: 18,
      sheets_included_reviewed: 3,
      pipes: 412,
      fittings: 230,
      fixtures: 64,
      total_pipe_ft: 2875.5,
      existing_pipe_ft: 0,
      // Pass-2 fields (a current server). No vertical pipe, so measured equals plan pipe;
      // override `stats` to test the difference or an older server without them.
      vertical_pipe_ft: 0,
      measured_pipe_ft: 2875.5,
      analyzing: false,
    },
    approval: null,
    ...overrides,
  };
}

export function makeSettings(overrides: Partial<ProjectSettings> = {}): ProjectSettings {
  return {
    waste_factor_pct: 10,
    include_existing: false,
    use_llm: true,
    hanger_spacing_ft: 8,
    fitting_unit_cost: {},
    fixture_unit_cost: {},
    materials: [
      {
        system: 'SAN',
        min_size_in: 0,
        max_size_in: 99,
        material: 'PVC DWV Sch 40',
        stick_length_ft: 20,
        unit_cost_per_ft: 0,
      },
    ],
    style_overrides: {},
    show_pricing: false,
    export_template: null,
    ...overrides,
  };
}

export function makeDocument(overrides: Partial<DocumentOut> = {}): DocumentOut {
  return {
    id: nextId('doc'),
    project_id: 'proj',
    filename: 'plumbing-set.pdf',
    page_count: 18,
    status: 'ready',
    kind: 'vector',
    error: null,
    created_at: NOW,
    ...overrides,
  };
}

export function makeJob(overrides: Partial<JobOut> = {}): JobOut {
  return {
    id: nextId('job'),
    project_id: 'proj',
    document_id: null,
    sheet_id: null,
    kind: 'analyze_document',
    status: 'running',
    progress: 0.4,
    message: 'Tracing pipes on P1.0A',
    error: null,
    created_at: NOW,
    finished_at: null,
    ...overrides,
  };
}

export function makeSheet(overrides: Partial<SheetOut> = {}): SheetOut {
  const id = overrides.id ?? nextId('sheet');
  return {
    id,
    project_id: 'proj',
    document_id: 'doc',
    page_index: 0,
    sheet_number: 'P1.0A',
    title: 'PLUMBING FLOOR PLAN - AREA A',
    discipline: 'plumbing',
    sheet_type: 'plan',
    width: 2592,
    height: 1728,
    rotation: 0,
    image_url: `/api/sheets/${id}/image`,
    thumb_url: `/api/sheets/${id}/thumb`,
    image_dpi: 150,
    has_vector: true,
    is_raster: false,
    status: 'ready',
    included: true,
    reviewed: false,
    scale: {
      pts_per_ft: 18,
      text: '1/4" = 1\'-0"',
      source: 'text',
      nts: false,
      confidence: 0.95,
      warning: null,
    },
    views: [],
    warnings: [],
    counts: { pipes: 42, fittings: 30, fixtures: 12, pipe_ft: 318.25, existing_pipe_ft: 0 },
    ...overrides,
  };
}

export function makePipe(overrides: Partial<PipeOut> = {}): PipeOut {
  return {
    id: nextId('pipe'),
    sheet_id: 'sheet',
    points: [
      [100, 100],
      [280, 100],
    ],
    system: 'SAN',
    size_in: 4,
    size_label: '4"',
    existing: false,
    material: null,
    length_ft: 10,
    view_id: null,
    style: 'w1.40|#000000||P-SANR-PIPE',
    confidence: 0.9,
    source: 'auto',
    status: 'auto',
    notes: null,
    ...overrides,
  };
}

export function makeFitting(overrides: Partial<FittingOut> = {}): FittingOut {
  return {
    id: nextId('fit'),
    sheet_id: 'sheet',
    x: 280,
    y: 100,
    type: 'elbow_90',
    system: 'SAN',
    size_in: 4,
    size2_in: null,
    size_label: '4"',
    existing: false,
    view_id: null,
    confidence: 0.8,
    source: 'auto',
    status: 'auto',
    ...overrides,
  };
}

export function makeFixture(overrides: Partial<FixtureOut> = {}): FixtureOut {
  return {
    id: nextId('fix'),
    sheet_id: 'sheet',
    bbox: [300, 300, 330, 320],
    type: 'water_closet',
    tag: 'WC',
    system: null,
    view_id: null,
    confidence: 0.85,
    source: 'auto',
    status: 'auto',
    ...overrides,
  };
}

export function makeSheetDetail(overrides: Partial<SheetDetail> = {}): SheetDetail {
  return {
    sheet: makeSheet({ id: 'sheet' }),
    pipes: [],
    fittings: [],
    fixtures: [],
    style_stats: [],
    diagram_items: [],
    ...overrides,
  };
}

export function makeMeta(overrides: Partial<Meta> = {}): Meta {
  return {
    systems: FALLBACK_SYSTEMS.map((s) => ({ ...s })),
    fixture_types: [
      { code: 'water_closet', name: 'Water Closet', tags: ['WC'], systems: ['SAN', 'VENT', 'CW'] },
      { code: 'floor_drain', name: 'Floor Drain', tags: ['FD'], systems: ['SAN', 'VENT'] },
    ],
    fitting_types: [
      { code: 'elbow_90', name: '90° Elbow' },
      { code: 'tee', name: 'Tee' },
    ],
    nominal_sizes: [
      { value: 0.5, label: '1/2"' },
      { value: 1.5, label: '1-1/2"' },
      { value: 4, label: '4"' },
    ],
    llm_available: false,
    max_upload_mb: 200,
    ...overrides,
  };
}

export function makeHealth(overrides: Partial<Health> = {}): Health {
  return { status: 'ok', llm_available: false, version: '0.1.0', ...overrides };
}

export function makeTakeoff(overrides: Partial<Takeoff> = {}): Takeoff {
  return {
    project_id: 'proj',
    generated_at: NOW,
    lines: [
      {
        category: 'pipe',
        system: 'SAN',
        system_name: 'Sanitary / Waste',
        description: '4" PVC DWV Sch 40 — Sanitary / Waste',
        item_type: null,
        size_in: 4,
        size_label: '4"',
        size2_label: null,
        material: 'PVC DWV Sch 40',
        quantity: 120.5,
        unit: 'LF',
        waste_pct: 10,
        quantity_with_waste: 132.55,
        sticks: 7,
        unit_cost: null,
        extended_cost: null,
        existing: false,
        sheets: ['P1.0A'],
        by_sheet: { 'P1.0A': 120.5 },
        tag: null,
        item_refs: [],
      },
    ],
    summary: {
      total_pipe_ft: 120.5,
      total_pipe_ft_with_waste: 132.55,
      fittings: 0,
      fixtures: 0,
      couplings: 0,
      by_system_ft: { SAN: 120.5 },
      total_cost: null,
    },
    warnings: [],
    sheets_included: ['P1.0A'],
    approval: null,
    ...overrides,
  };
}
