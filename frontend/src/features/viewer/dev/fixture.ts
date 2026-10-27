/**
 * DEV ONLY — a realistic, deterministic plumbing sheet set for the `/dev/viewer` route.
 *
 * Imitates the client's drawing conventions (see docs/ARCHITECTURE.md): a 1224×792 pt sheet
 * with a 1/8" = 1'-0" floor plan and an NTS riser view, two restroom cores, a janitor closet,
 * a break room and a mechanical room. Sanitary, vent, cold/hot water, hot water return, gas,
 * storm and condensate runs with inline labels (`4"S`, `(E)1"G`), fittings at junctions and
 * fixtures with tags. A few detections are deliberately imperfect (one unsized pipe,
 * unclassified runs, low confidence) so the review loop has work to do.
 *
 * The sheet image is an SVG drawn from the same geometry (walls, symbols, linework, labels),
 * so overlays line up exactly and "Dim drawing" / count-by-example behave like the real thing.
 */
import type {
  BBox,
  FittingOut,
  FixtureOut,
  Meta,
  PipeOut,
  Point,
  ProjectOut,
  SheetDetail,
  SheetOut,
  StyleStatOut,
  ViewOut,
} from '@/api/types';
import { FALLBACK_SYSTEMS } from '@/lib/systems';
import { formatSize } from '@/lib/format';

import { FALLBACK_FITTING_TYPES, FALLBACK_FIXTURE_TYPES } from '../vocabulary';

export const DEV_PROJECT_ID = 'dev-project';
export const DEV_SHEET_IDS = {
  legend: 'dev-sheet-legend',
  plan: 'dev-sheet-plan',
  raster: 'dev-sheet-raster',
  stress: 'dev-sheet-stress',
} as const;

const W = 1224;
const H = 792;
/** 1/8" = 1'-0" */
const PTS_PER_FT = 9;
/** Plan tiles on the stress-test sheet. */
const STRESS_COLS = 6;
const STRESS_ROWS = 5;

// ------------------------------------------------------------------ seeded randomness

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ------------------------------------------------------------------ styles

interface PenStyle {
  key: string;
  width: number;
  dashes: string;
  layer: string;
  system: string | null;
}

/** Project-default material per system (the server's catalog, abridged). */
const DEFAULT_MATERIAL: Partial<Record<string, string>> = {
  SAN: 'PVC DWV Sch 40',
  VENT: 'PVC DWV Sch 40',
  STORM: 'PVC DWV Sch 40',
  CW: 'Copper Type L',
  HW: 'Copper Type L',
  HWR: 'Copper Type L',
};

const PEN: Record<string, PenStyle> = {
  SAN: {
    key: 'w1.40|#000000||P-SANR-PIPE',
    width: 1.4,
    dashes: '',
    layer: 'P-SANR-PIPE',
    system: 'SAN',
  },
  VENT: {
    key: 'w1.00|#000000|6 3|P-SANR-VENT',
    width: 1,
    dashes: '6 3',
    layer: 'P-SANR-VENT',
    system: 'VENT',
  },
  CW: {
    key: 'w1.00|#000000||P-DOMW-CWTR',
    width: 1,
    dashes: '',
    layer: 'P-DOMW-CWTR',
    system: 'CW',
  },
  HW: {
    key: 'w1.00|#000000|12 3 3 3|P-DOMW-HOTW',
    width: 1,
    dashes: '12 3 3 3',
    layer: 'P-DOMW-HOTW',
    system: 'HW',
  },
  HWR: {
    key: 'w0.80|#000000|12 3 3 3 3 3|P-DOMW-HWRT',
    width: 0.8,
    dashes: '12 3 3 3 3 3',
    layer: 'P-DOMW-HWRT',
    system: 'HWR',
  },
  GAS: {
    key: 'w1.00|#000000|10 3 2 3|P-GAS-PIPE',
    width: 1,
    dashes: '10 3 2 3',
    layer: 'P-GAS-PIPE',
    system: 'GAS',
  },
  STORM: {
    key: 'w1.40|#000000||P-STRM-PIPE',
    width: 1.4,
    dashes: '',
    layer: 'P-STRM-PIPE',
    system: 'STORM',
  },
  CD: {
    key: 'w0.70|#000000|4 2|P-COND-PIPE',
    width: 0.7,
    dashes: '4 2',
    layer: 'P-COND-PIPE',
    system: 'CD',
  },
  UNKNOWN: { key: 'w0.70|#000000||0', width: 0.7, dashes: '', layer: '', system: 'UNKNOWN' },
};

const NON_PIPE_STYLES: StyleStatOut[] = [
  styleStat('w0.50|#000000||A-WALL', 0.5, '', 'A-WALL', null, 412, 0.97),
  styleStat('w0.25|#808080|8 4|A-GRID', 0.25, '8 4', 'A-GRID', null, 18, 1),
  styleStat('w0.70|#000000||P-FIXT', 0.7, '', 'P-FIXT', null, 655, 0.41),
  styleStat('w0.35|#000000||A-DOOR', 0.35, '', 'A-DOOR', null, 230, 0.22),
];

function styleStat(
  style: string,
  width: number,
  dashes: string,
  layer: string,
  classification: string | null,
  segments: number,
  ortho: number,
): StyleStatOut {
  return {
    style,
    width,
    color: style.includes('#808080') ? '#808080' : '#000000',
    dashes,
    layer,
    n_segments: segments,
    total_length: segments * 22,
    ortho_ratio: ortho,
    label_hits: classification ? Math.round(segments / 6) : 0,
    classification,
    score: classification ? 0.9 : 0.1,
    sample: null,
  };
}

// ------------------------------------------------------------------ builder

interface Label {
  at: Point;
  text: string;
  vertical?: boolean;
}

interface Symbol {
  type: string;
  bbox: BBox;
  /** Drawn in the image but deliberately NOT detected (count-by-example finds it). */
  undetected?: boolean;
}

class PlanBuilder {
  pipes: PipeOut[] = [];
  fittings: FittingOut[] = [];
  fixtures: FixtureOut[] = [];
  symbols: Symbol[] = [];
  labels: Label[] = [];
  private n = 0;
  private readonly rand: () => number;

  constructor(
    readonly sheetId: string,
    readonly seed: number,
    readonly offset: Point = [0, 0],
  ) {
    this.rand = mulberry32(seed);
  }

  private id(prefix: string) {
    this.n += 1;
    // The seed keeps ids unique across the stress sheet's tiles (React keys depend on it).
    return `dev-${prefix}-${this.sheetId.slice(10)}-${this.seed}-${this.n}`;
  }

  private t = (p: Point): Point => [p[0] + this.offset[0], p[1] + this.offset[1]];

  pipe(
    system: keyof typeof PEN,
    size: number | null,
    points: Point[],
    opts: { existing?: boolean; confidence?: number; label?: boolean; view?: number } = {},
  ): PipeOut {
    const pts = points.map(this.t);
    let len = 0;
    for (let i = 1; i < pts.length; i += 1)
      len += Math.hypot(pts[i]![0] - pts[i - 1]![0], pts[i]![1] - pts[i - 1]![1]);
    const pen = PEN[system]!;
    const pipe: PipeOut = {
      id: this.id('p'),
      sheet_id: this.sheetId,
      points: pts,
      system: pen.system ?? 'UNKNOWN',
      size_in: size,
      size_label: size == null ? null : formatSize(size),
      existing: Boolean(opts.existing),
      // As the server sends it: the material the takeoff orders and its basis.
      material: pen.system ? (DEFAULT_MATERIAL[pen.system] ?? null) : null,
      material_source: pen.system && DEFAULT_MATERIAL[pen.system] ? 'Default catalog' : null,
      length_ft: len / PTS_PER_FT,
      view_id: opts.view ?? 1,
      style: pen.key,
      confidence: opts.confidence ?? 0.82 + this.rand() * 0.17,
      source: 'auto',
      status: 'auto',
      notes: null,
    };
    this.pipes.push(pipe);
    if (opts.label && size != null && pts.length >= 2) {
      const a = pts[0]!;
      const b = pts[pts.length - 1]!;
      const code =
        system === 'SAN'
          ? 'S'
          : system === 'VENT'
            ? 'V'
            : system === 'STORM'
              ? 'ST'
              : system === 'GAS'
                ? 'G'
                : system;
      this.labels.push({
        at: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2],
        text: `${opts.existing ? '(E)' : ''}${formatSize(size)}${code}`,
        vertical: Math.abs(b[0] - a[0]) < Math.abs(b[1] - a[1]),
      });
    }
    return pipe;
  }

  /** A run split into separate pipes at the given break points (junctions). */
  run(
    system: keyof typeof PEN,
    size: number | null,
    points: Point[],
    opts: Parameters<PlanBuilder['pipe']>[3] = {},
  ) {
    for (let i = 0; i < points.length - 1; i += 1) {
      this.pipe(system, size, [points[i]!, points[i + 1]!], {
        ...opts,
        label: opts.label && i % 2 === 0,
      });
    }
  }

  fitting(type: string, at: Point, system: string, size: number | null, confidence?: number) {
    const [x, y] = this.t(at);
    this.fittings.push({
      id: this.id('f'),
      sheet_id: this.sheetId,
      x,
      y,
      type,
      system,
      size_in: size,
      size2_in: null,
      size_label: size == null ? null : formatSize(size),
      existing: false,
      view_id: 1,
      confidence: confidence ?? 0.78 + this.rand() * 0.2,
      source: 'auto',
      status: 'auto',
    });
  }

  fixture(
    type: string,
    tag: string,
    center: Point,
    size = 14,
    opts: { undetected?: boolean; confidence?: number } = {},
  ) {
    const [cx, cy] = this.t(center);
    const bbox: BBox = [cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2];
    this.symbols.push({ type, bbox, undetected: opts.undetected });
    if (opts.undetected) return;
    this.fixtures.push({
      id: this.id('x'),
      sheet_id: this.sheetId,
      bbox,
      type,
      tag,
      system: null,
      view_id: 1,
      confidence: opts.confidence ?? 0.85 + this.rand() * 0.14,
      source: 'auto',
      status: 'auto',
    });
  }
}

/** One restroom core: fixtures along the top wall and lavatories on the corridor side. */
function restroomCore(
  b: PlanBuilder,
  x0: number,
  wcs: number,
  urinals: number,
  lavs: number,
  dropX: number,
) {
  const wcY = 124;
  const lavY = 350;
  const step = 28;
  const fixtureXs: { x: number; kind: 'wc' | 'ur' }[] = [];
  for (let i = 0; i < wcs; i += 1) fixtureXs.push({ x: x0 + 22 + i * step, kind: 'wc' });
  for (let i = 0; i < urinals; i += 1)
    fixtureXs.push({ x: x0 + 22 + (wcs + i) * step, kind: 'ur' });
  const lastX = fixtureXs.at(-1)!.x;

  // Fixtures.
  for (const f of fixtureXs) {
    if (f.kind === 'wc') b.fixture('water_closet', 'WC', [f.x, wcY], 15);
    else b.fixture('urinal', 'UR', [f.x, wcY - 2], 12);
  }
  const lavXs = Array.from({ length: lavs }, (_, i) => x0 + 26 + i * 30);
  for (const x of lavXs) b.fixture('lavatory', 'LV', [x, lavY], 14);
  b.fixture('floor_drain', 'FD', [x0 + 60, 250], 10);

  // Sanitary: 4" header behind the WCs, drop to the corridor main; lav header joins the drop.
  const sanY = 150;
  b.run(
    'SAN',
    4,
    [
      [lastX, sanY],
      ...fixtureXs
        .slice(0, -1)
        .reverse()
        .map((f) => [f.x, sanY] as Point),
      [dropX, sanY],
    ],
    {
      label: true,
    },
  );
  b.fitting('elbow_90', [dropX, sanY], 'SAN', 4);
  for (const f of fixtureXs) {
    const size = f.kind === 'wc' ? 3 : 2;
    b.pipe('SAN', size, [
      [f.x, wcY + 8],
      [f.x, sanY],
    ]);
    b.fitting(f === fixtureXs.at(-1) ? 'elbow_90' : 'wye', [f.x, sanY], 'SAN', size);
  }
  b.run(
    'SAN',
    4,
    [
      [dropX, sanY],
      [dropX, 250],
      [dropX, 330],
      [dropX, 405],
    ],
    { label: true },
  );
  // Floor drain branch.
  b.pipe('SAN', 3, [
    [x0 + 60, 250],
    [dropX, 250],
  ]);
  b.fitting('wye', [dropX, 250], 'SAN', 3);
  // Lavatory header.
  const lavHeadY = 330;
  b.run(
    'SAN',
    2,
    [
      [lavXs.at(-1)!, lavHeadY],
      ...lavXs
        .slice(0, -1)
        .reverse()
        .map((x) => [x, lavHeadY] as Point),
      [dropX, lavHeadY],
    ],
    {
      label: true,
    },
  );
  b.fitting('wye', [dropX, lavHeadY], 'SAN', 2);
  for (const x of lavXs) {
    b.pipe('SAN', 1.5, [
      [x, lavY - 7],
      [x, lavHeadY],
    ]);
    b.fitting('tee', [x, lavHeadY], 'SAN', 1.5);
  }

  // Vent: dashed 2" header just above the sanitary header, up through the roof (VTR).
  const ventY = 142;
  b.run(
    'VENT',
    2,
    [
      [lastX, ventY],
      ...fixtureXs
        .slice(0, -1)
        .reverse()
        .map((f) => [f.x + 6, ventY] as Point),
      [dropX + 8, ventY],
    ],
    {
      label: true,
    },
  );
  for (const f of fixtureXs)
    b.pipe('VENT', 1.5, [
      [f.x + 6, wcY + 8],
      [f.x + 6, ventY],
    ]);
  b.pipe(
    'VENT',
    3,
    [
      [dropX + 8, ventY],
      [dropX + 8, 108],
    ],
    { label: true },
  );
  b.fitting('tee', [dropX + 8, ventY], 'VENT', 3);
  b.run('VENT', 1.5, [
    [lavXs.at(-1)! + 6, 318],
    ...lavXs
      .slice(0, -1)
      .reverse()
      .map((x) => [x + 6, 318] as Point),
    [dropX + 8, 318],
    [dropX + 8, ventY],
  ]);

  // Cold water: 1-1/4" header behind fixtures, branches 1" (flush valves) and 1/2" (lavs).
  const cwY = 164;
  b.run(
    'CW',
    1.25,
    [[dropX - 10, 392], [dropX - 10, cwY], ...fixtureXs.map((f) => [f.x - 6, cwY] as Point)],
    { label: true },
  );
  b.fitting('valve', [dropX - 10, 380], 'CW', 1.25);
  for (const f of fixtureXs) {
    b.pipe('CW', f.kind === 'wc' ? 1 : 0.75, [
      [f.x - 6, cwY],
      [f.x - 6, wcY + 8],
    ]);
    b.fitting('tee', [f.x - 6, cwY], 'CW', f.kind === 'wc' ? 1 : 0.75);
  }
  b.run('CW', 0.75, [[dropX - 10, 340], ...lavXs.map((x) => [x - 5, 340] as Point)]);
  b.fitting('tee', [dropX - 10, 340], 'CW', 0.75);
  for (const x of lavXs)
    b.pipe('CW', 0.5, [
      [x - 5, 340],
      [x - 5, lavY - 7],
    ]);

  // Hot water + return to the lavatories.
  b.run(
    'HW',
    0.75,
    [[dropX - 18, 386], [dropX - 18, 346], ...lavXs.map((x) => [x + 2, 346] as Point)],
    { label: true },
  );
  for (const x of lavXs)
    b.pipe('HW', 0.5, [
      [x + 2, 346],
      [x + 2, lavY - 7],
    ]);
  b.pipe(
    'HWR',
    0.5,
    [
      [lavXs.at(-1)! + 2, 346],
      [lavXs.at(-1)! + 2, 368],
      [dropX - 24, 368],
      [dropX - 24, 384],
    ],
    {
      label: true,
    },
  );
}

function buildPlan(sheetId: string, seed: number, offset: Point = [0, 0]): PlanBuilder {
  const b = new PlanBuilder(sheetId, seed, offset);

  restroomCore(b, 300, 5, 0, 4, 470);
  restroomCore(b, 492, 3, 3, 4, 662);

  // Sanitary main in the corridor, flowing west to the building sewer.
  const mainY = 405;
  const breaks = [870, 760, 662, 560, 470, 380, 250, 150, 60];
  b.run(
    'SAN',
    4,
    breaks.map((x) => [x, mainY] as Point),
    { label: true },
  );
  for (const x of [662, 470]) b.fitting('wye', [x, mainY], 'SAN', 4);
  b.fixture('cleanout', 'CO', [62, mainY], 9);
  b.fixture('cleanout', 'WCO', [870, mainY], 9);
  b.pipe(
    'SAN',
    6,
    [
      [60, mainY],
      [44, mainY],
    ],
    { label: false },
  );
  b.fitting('reducer', [60, mainY], 'SAN', 6);

  // Janitor closet: mop sink + floor drain.
  b.fixture('mop_sink', 'MS', [520, 470], 18);
  b.fixture('floor_drain', 'FD', [545, 500], 10);
  b.pipe('SAN', 3, [
    [520, 470],
    [520, mainY],
  ]);
  b.fitting('wye', [520, mainY], 'SAN', 3);
  b.pipe('SAN', 2, [
    [545, 500],
    [545, 470],
    [520, 470],
  ]);
  b.fitting('elbow_90', [545, 470], 'SAN', 2);
  // Undetected second floor drain: count-by-example can find it.
  b.fixture('floor_drain', 'FD', [610, 520], 10, { undetected: true });
  b.fixture('floor_drain', 'FD', [760, 640], 10, { undetected: true });

  // Break room sink.
  b.fixture('sink', 'SK', [760, 460], 16);
  b.pipe(
    'SAN',
    2,
    [
      [760, 466],
      [760, mainY],
    ],
    { label: true },
  );
  b.fitting('wye', [760, mainY], 'SAN', 2);
  b.pipe('VENT', 1.5, [
    [768, 466],
    [768, 440],
    [800, 440],
    [800, 380],
  ]);
  b.pipe('CW', 0.5, [
    [752, 452],
    [752, 430],
    [700, 430],
  ]);
  // The one pipe the detector couldn't size: label hidden under a dimension string.
  b.pipe(
    'HW',
    null,
    [
      [756, 452],
      [756, 436],
      [700, 436],
    ],
    { confidence: 0.71 },
  );

  // Water main: enters at the mechanical room, runs along the corridor.
  b.run(
    'CW',
    2,
    [
      [40, 392],
      [120, 392],
      [250, 392],
      [380, 392],
      [460, 392],
      [652, 392],
      [700, 392],
    ],
    { label: true },
  );
  b.fitting('valve', [120, 392], 'CW', 2);
  b.fixture('backflow_preventer', 'RP', [96, 392], 12);
  b.run('CW', 1, [
    [700, 392],
    [700, 430],
  ]);
  b.fitting('reducer', [700, 392], 'CW', 1);

  // Mechanical room: water heater, expansion tank, recirculation pump.
  b.fixture('water_heater', 'WH', [160, 560], 26);
  b.fixture('expansion_tank', 'ET', [210, 540], 12);
  b.fixture('pump', 'RCP', [210, 610], 12);
  b.pipe(
    'CW',
    1,
    [
      [250, 392],
      [250, 520],
      [172, 520],
      [172, 547],
    ],
    { label: true },
  );
  b.fitting('tee', [250, 392], 'CW', 1);
  b.fitting('elbow_90', [250, 520], 'CW', 1);
  b.pipe('CW', 0.75, [
    [210, 520],
    [210, 534],
  ]);
  b.run(
    'HW',
    1,
    [
      [148, 547],
      [148, 386],
      [460, 386],
      [652, 386],
      [680, 386],
    ],
    { label: true },
  );
  b.fitting('elbow_90', [148, 386], 'HW', 1);
  b.pipe(
    'HWR',
    0.75,
    [
      [640, 384],
      [640, 378],
      [200, 378],
      [200, 604],
    ],
    { label: true },
  );
  b.fitting('elbow_90', [200, 378], 'HWR', 0.75);

  // Gas: new 1" to the water heater; existing 1" to rooftop units (dashed, existing).
  b.run(
    'GAS',
    1,
    [
      [40, 650],
      [140, 650],
      [140, 573],
    ],
    { label: true },
  );
  b.fitting('elbow_90', [140, 650], 'GAS', 1);
  b.fitting('valve', [140, 600], 'GAS', 1);
  b.run(
    'GAS',
    1,
    [
      [40, 670],
      [300, 670],
      [520, 670],
      [700, 670],
    ],
    { existing: true, label: true },
  );

  // Storm: roof drains on the east side to a 4" storm main.
  for (const [x, y] of [
    [820, 150],
    [820, 300],
    [820, 560],
  ] as Point[]) {
    b.fixture('roof_drain', 'RD', [x, y], 14);
  }
  b.run(
    'STORM',
    4,
    [
      [820, 150],
      [820, 300],
      [820, 560],
      [820, 676],
      [870, 676],
      [880, 676],
    ],
    { label: true },
  );
  b.fitting('tee', [820, 300], 'STORM', 4);
  b.fitting('tee', [820, 560], 'STORM', 4);
  b.fitting('elbow_90', [820, 676], 'STORM', 4);

  // Existing condensate from the rooftop units.
  b.run(
    'CD',
    0.75,
    [
      [640, 600],
      [690, 600],
      [690, 660],
      [720, 660],
    ],
    { existing: true, label: true },
  );

  // Hose bibbs on the exterior.
  b.fixture('hose_bibb', 'HB', [90, 300], 10);
  b.pipe(
    'CW',
    0.75,
    [
      [90, 300],
      [110, 300],
      [110, 392],
    ],
    { label: true },
  );

  // Lines the detector couldn't classify (layer "0"), some with low confidence.
  b.pipe(
    'UNKNOWN',
    1.5,
    [
      [580, 560],
      [640, 560],
      [640, 600],
    ],
    { confidence: 0.45 },
  );
  b.pipe(
    'UNKNOWN',
    2,
    [
      [300, 560],
      [420, 560],
    ],
    { confidence: 0.52 },
  );
  b.fitting('elbow_other', [640, 560], 'UNKNOWN', 1.5, 0.4);
  // A sanitary branch with weak evidence.
  b.pipe(
    'SAN',
    2,
    [
      [380, 405],
      [380, 470],
      [420, 470],
    ],
    { confidence: 0.55, label: true },
  );

  return b;
}

// ------------------------------------------------------------------ the drawing image (SVG)

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

function fixtureSymbol(s: Symbol): string {
  const [x0, y0, x1, y1] = s.bbox;
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  const w = x1 - x0;
  const h = y1 - y0;
  switch (s.type) {
    case 'water_closet':
      return `<rect x="${x0 + w * 0.2}" y="${y0}" width="${w * 0.6}" height="${h * 0.3}"/><ellipse cx="${cx}" cy="${y0 + h * 0.62}" rx="${w * 0.32}" ry="${h * 0.36}"/>`;
    case 'urinal':
      return `<path d="M ${x0} ${y0} L ${x1} ${y0} L ${x1 - w * 0.15} ${y1} L ${x0 + w * 0.15} ${y1} Z"/>`;
    case 'lavatory':
    case 'sink':
      return `<rect x="${x0}" y="${y0}" width="${w}" height="${h}" rx="1.5"/><ellipse cx="${cx}" cy="${cy + 1}" rx="${w * 0.32}" ry="${h * 0.26}"/>`;
    case 'mop_sink':
      return `<rect x="${x0}" y="${y0}" width="${w}" height="${h}"/><path d="M ${x0} ${y0} L ${x1} ${y1} M ${x1} ${y0} L ${x0} ${y1}"/>`;
    case 'floor_drain':
    case 'roof_drain':
      return `<circle cx="${cx}" cy="${cy}" r="${w / 2}"/><path d="M ${x0 + 2} ${cy} H ${x1 - 2} M ${cx} ${y0 + 2} V ${y1 - 2}"/>`;
    case 'cleanout':
      return `<circle cx="${cx}" cy="${cy}" r="${w / 2}"/><circle cx="${cx}" cy="${cy}" r="${w / 5}" fill="#000"/>`;
    case 'water_heater':
      return `<circle cx="${cx}" cy="${cy}" r="${w / 2}"/><text x="${cx}" y="${cy + 3}" font-size="8" text-anchor="middle" stroke="none" fill="#000">WH</text>`;
    default:
      return `<rect x="${x0}" y="${y0}" width="${w}" height="${h}" rx="2"/>`;
  }
}

function planImage(
  b: PlanBuilder,
  opts: { title: string; number: string; raster?: boolean },
): string {
  const parts: string[] = [];
  const line = (pts: Point[]) => pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');

  // Sheet border and title block.
  parts.push(
    `<rect x="18" y="18" width="${W - 36}" height="${H - 36}" fill="none" stroke="#000" stroke-width="1.6"/>`,
  );
  parts.push(
    `<rect x="920" y="560" width="286" height="214" fill="none" stroke="#000" stroke-width="1"/>`,
  );
  parts.push(
    `<text x="932" y="590" font-size="11" font-weight="700">CORNERSTONE MEDICAL OFFICES</text>`,
  );
  parts.push(`<text x="932" y="606" font-size="8">1420 PRAIRIE AVENUE</text>`);
  parts.push(`<line x1="920" y1="680" x2="1206" y2="680" stroke="#000" stroke-width="0.8"/>`);
  parts.push(`<text x="932" y="702" font-size="10" font-weight="700">${esc(opts.title)}</text>`);
  parts.push(
    `<text x="1180" y="760" font-size="26" font-weight="700" text-anchor="end">${esc(opts.number)}</text>`,
  );

  // Grid.
  const grid = [90, 300, 480, 660, 870];
  grid.forEach((x, i) => {
    parts.push(
      `<line x1="${x}" y1="60" x2="${x}" y2="720" stroke="#999" stroke-width="0.3" stroke-dasharray="8 4"/>`,
    );
    parts.push(
      `<circle cx="${x}" cy="52" r="9" fill="#fff" stroke="#555" stroke-width="0.6"/><text x="${x}" y="55.5" font-size="9" text-anchor="middle">${i + 1}</text>`,
    );
  });

  // Walls and rooms.
  const wall = 'fill="none" stroke="#333" stroke-width="2.2"';
  parts.push(`<rect x="90" y="100" width="780" height="590" ${wall}/>`);
  parts.push(
    `<path d="M 90 380 H 870 M 90 430 H 870 M 300 100 V 380 M 480 100 V 380 M 660 100 V 380 M 250 430 V 690 M 480 430 V 690 M 560 430 V 540 H 480 M 660 430 V 690" ${wall}/>`,
  );
  const rooms: [number, number, string][] = [
    [385, 210, 'WOMEN'],
    [570, 210, 'MEN'],
    [190, 240, 'OFFICE'],
    [760, 240, 'STORAGE'],
    [170, 500, 'MECH.'],
    [520, 560, 'JAN.'],
    [370, 600, 'EXAM 1'],
    [600, 620, 'EXAM 2'],
    [765, 520, 'BREAK'],
    [480, 418, 'CORRIDOR'],
  ];
  for (const [x, y, name] of rooms)
    parts.push(
      `<text x="${x}" y="${y}" font-size="8" fill="#555" text-anchor="middle" letter-spacing="0.6">${name}</text>`,
    );

  // Plumbing linework under the overlay (as a CAD export would draw it).
  const byStyle = new Map<string, PipeOut[]>();
  for (const p of b.pipes) {
    const list = byStyle.get(p.style ?? '') ?? [];
    list.push(p);
    byStyle.set(p.style ?? '', list);
  }
  for (const pen of Object.values(PEN)) {
    const list = byStyle.get(pen.key);
    if (!list) continue;
    parts.push(
      `<g fill="none" stroke="#000" stroke-width="${pen.width * 0.7}"${pen.dashes ? ` stroke-dasharray="${pen.dashes}"` : ''}>`,
    );
    for (const p of list)
      parts.push(`<polyline points="${line(p.points)}"${p.existing ? ' stroke="#666"' : ''}/>`);
    parts.push('</g>');
  }
  // Pipe labels.
  for (const l of b.labels) {
    const [x, y] = l.at;
    parts.push(
      l.vertical
        ? `<text x="${x - 3}" y="${y}" font-size="6.5" transform="rotate(-90 ${x - 3} ${y})" text-anchor="middle">${esc(l.text)}</text>`
        : `<text x="${x}" y="${y - 3}" font-size="6.5" text-anchor="middle">${esc(l.text)}</text>`,
    );
  }
  // Fixture symbols.
  parts.push('<g fill="#fff" stroke="#000" stroke-width="0.7">');
  for (const s of b.symbols) parts.push(fixtureSymbol(s));
  parts.push('</g>');

  // View titles + scale text.
  parts.push(
    `<text x="90" y="742" font-size="10" font-weight="700">1  ${esc(opts.title.replace(' - AREA A', ''))}</text>`,
  );
  parts.push(`<text x="90" y="755" font-size="8">SCALE: 1/8" = 1'-0"</text>`);
  parts.push(
    `<rect x="920" y="40" width="286" height="500" fill="none" stroke="#000" stroke-width="0.6"/>`,
  );
  parts.push(
    `<text x="932" y="528" font-size="9" font-weight="700">2  DOMESTIC WATER RISER</text>`,
  );
  parts.push(`<text x="932" y="538" font-size="7">SCALE: NONE</text>`);
  // A simple isometric riser.
  parts.push('<g fill="none" stroke="#000" stroke-width="0.8">');
  parts.push(
    '<path d="M 960 480 L 960 120 M 960 420 L 1060 362 L 1060 140 M 960 300 L 1140 196 L 1140 90 M 1060 260 L 1120 225"/>',
  );
  parts.push('</g>');
  parts.push(
    '<text x="968" y="470" font-size="6.5">2"CW</text><text x="1066" y="300" font-size="6.5">1-1/4"CW</text>',
  );

  let svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W * 2}" height="${H * 2}" viewBox="0 0 ${W} ${H}" font-family="Arial, Helvetica, sans-serif"><rect width="${W}" height="${H}" fill="#fff"/>${parts.join('')}</svg>`;
  if (opts.raster) {
    // A "scanned" look for the flattened sheet: grey tone and slight skew-free blur.
    svg = svg
      .replace(
        '<rect width',
        '<filter id="scan"><feGaussianBlur stdDeviation="0.35"/></filter><rect width',
      )
      .replace(
        `font-family="Arial, Helvetica, sans-serif">`,
        `font-family="Arial, Helvetica, sans-serif" filter="url(#scan)" opacity="0.92">`,
      );
  }
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

function legendImage(): string {
  const rows = FALLBACK_FIXTURE_TYPES.slice(0, 16)
    .map(
      (f, i) =>
        `<text x="80" y="${140 + i * 20}" font-size="9">${f.tags[0] ?? ''}</text><text x="160" y="${140 + i * 20}" font-size="9">${esc(f.name.toUpperCase())}</text>`,
    )
    .join('');
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W * 2}" height="${H * 2}" viewBox="0 0 ${W} ${H}" font-family="Arial, Helvetica, sans-serif"><rect width="${W}" height="${H}" fill="#fff"/><rect x="18" y="18" width="${W - 36}" height="${H - 36}" fill="none" stroke="#000" stroke-width="1.6"/><text x="80" y="100" font-size="14" font-weight="700">PLUMBING SYMBOLS &amp; ABBREVIATIONS</text>${rows}<text x="1180" y="760" font-size="26" font-weight="700" text-anchor="end">P0.0</text></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

// ------------------------------------------------------------------ assembly

const NOW = '2026-10-20T15:04:00';

function scale(
  ptsPerFt: number | null,
  text: string | null,
  extra: Partial<SheetOut['scale']> = {},
): SheetOut['scale'] {
  return {
    pts_per_ft: ptsPerFt,
    text,
    source: ptsPerFt ? 'text' : 'none',
    nts: false,
    confidence: ptsPerFt ? 0.93 : 0,
    warning: null,
    ...extra,
  };
}

const PLAN_VIEWS: ViewOut[] = [
  {
    id: 1,
    bbox: [30, 30, 905, 765],
    title: 'FIRST FLOOR PLUMBING PLAN',
    number: '1',
    kind: 'plan',
    scale: scale(PTS_PER_FT, '1/8" = 1\'-0"'),
  },
  {
    id: 2,
    bbox: [920, 40, 1206, 545],
    title: 'DOMESTIC WATER RISER',
    number: '2',
    kind: 'riser',
    scale: { ...scale(null, 'SCALE: NONE'), nts: true, source: 'text', confidence: 0.9 },
  },
];

function sheetOut(id: string, pageIndex: number, overrides: Partial<SheetOut>): SheetOut {
  return {
    id,
    project_id: DEV_PROJECT_ID,
    document_id: 'dev-document',
    page_index: pageIndex,
    sheet_number: null,
    title: null,
    discipline: 'plumbing',
    sheet_type: 'plan',
    width: W,
    height: H,
    rotation: 0,
    image_url: '',
    thumb_url: '',
    image_dpi: 150,
    has_vector: true,
    is_raster: false,
    status: 'ready',
    included: true,
    reviewed: false,
    scale: scale(null, null),
    views: [],
    warnings: [],
    counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
    ...overrides,
  };
}

function styleStatsFor(pipes: readonly PipeOut[]): StyleStatOut[] {
  const by = new Map<string, number>();
  for (const p of pipes) by.set(p.style ?? '', (by.get(p.style ?? '') ?? 0) + p.points.length - 1);
  const pipeStats = Object.values(PEN)
    .filter((pen) => by.has(pen.key))
    .map((pen) =>
      styleStat(pen.key, pen.width, pen.dashes, pen.layer, pen.system, by.get(pen.key) ?? 0, 0.96),
    );
  return [...pipeStats, ...NON_PIPE_STYLES];
}

export interface DevDataset {
  project: ProjectOut;
  sheets: SheetOut[];
  details: Map<string, SheetDetail>;
  /**
   * Every fixture symbol drawn in each sheet image, detected or not. Count-by-example matches
   * against these (the mock stands in for the server's symbol matcher).
   */
  symbols: Map<string, { type: string; bbox: BBox }[]>;
  meta: Meta;
}

export function buildDevDataset({ stress = false }: { stress?: boolean } = {}): DevDataset {
  const plan = buildPlan(DEV_SHEET_IDS.plan, 7);
  const raster = buildPlan(DEV_SHEET_IDS.raster, 11);

  const planSheet = sheetOut(DEV_SHEET_IDS.plan, 1, {
    sheet_number: 'P1.0A',
    title: 'FIRST FLOOR PLUMBING PLAN - AREA A',
    image_url: planImage(plan, { title: 'FIRST FLOOR PLUMBING PLAN - AREA A', number: 'P1.0A' }),
    scale: scale(PTS_PER_FT, '1/8" = 1\'-0"'),
    views: PLAN_VIEWS,
  });
  const rasterSheet = sheetOut(DEV_SHEET_IDS.raster, 2, {
    sheet_number: 'P1.0B',
    title: 'FIRST FLOOR PLUMBING PLAN - AREA B',
    image_url: planImage(raster, {
      title: 'FIRST FLOOR PLUMBING PLAN - AREA B',
      number: 'P1.0B',
      raster: true,
    }),
    has_vector: false,
    is_raster: true,
    status: 'skipped',
    scale: {
      ...scale(null, null),
      warning: 'No drawing scale was found on this sheet. Calibrate it to measure pipe lengths.',
    },
    warnings: [
      'This is an image-only (scanned) sheet, so it can’t be analyzed automatically. Calibrate the scale and take it off with the manual tools.',
    ],
  });
  const legendSheet = sheetOut(DEV_SHEET_IDS.legend, 0, {
    sheet_number: 'P0.0',
    title: 'PLUMBING LEGEND, SCHEDULES & NOTES',
    sheet_type: 'legend',
    image_url: legendImage(),
    status: 'skipped',
    scale: { ...scale(null, null), nts: true, source: 'text' },
    included: false,
  });

  const sheets = [legendSheet, planSheet, rasterSheet];
  const details = new Map<string, SheetDetail>();
  details.set(planSheet.id, {
    sheet: planSheet,
    pipes: plan.pipes,
    fittings: plan.fittings,
    fixtures: plan.fixtures,
    style_stats: styleStatsFor(plan.pipes),
    diagram_items: [],
  });
  details.set(rasterSheet.id, {
    sheet: rasterSheet,
    pipes: [],
    fittings: [],
    fixtures: [],
    style_stats: [],
    diagram_items: [],
  });
  details.set(legendSheet.id, {
    sheet: legendSheet,
    pipes: [],
    fittings: [],
    fixtures: [],
    style_stats: [],
    diagram_items: [],
  });

  const symbols = new Map<string, { type: string; bbox: BBox }[]>();
  symbols.set(
    planSheet.id,
    plan.symbols.map(({ type, bbox }) => ({ type, bbox })),
  );
  // On the raster sheet nothing was detected; count-by-example finds symbols in the image.
  symbols.set(
    rasterSheet.id,
    raster.symbols.map(({ type, bbox }) => ({ type, bbox })),
  );

  if (stress) {
    // 6 x 5 copies of the plan on one large sheet: 5,500+ pipes and ~9,000 items in all.
    const tiles: PlanBuilder[] = [];
    let seed = 100;
    for (let r = 0; r < STRESS_ROWS; r += 1)
      for (let c = 0; c < STRESS_COLS; c += 1)
        tiles.push(buildPlan(DEV_SHEET_IDS.stress, (seed += 1), [c * W, r * H]));
    const stressSheet = sheetOut(DEV_SHEET_IDS.stress, 3, {
      sheet_number: 'P9.9',
      title: `STRESS TEST - ${STRESS_ROWS * STRESS_COLS} PLAN TILES`,
      width: W * STRESS_COLS,
      height: H * STRESS_ROWS,
      image_url: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
        `<svg xmlns="http://www.w3.org/2000/svg" width="${W * 2}" height="${H * 2}" viewBox="0 0 ${W * STRESS_COLS} ${H * STRESS_ROWS}"><rect width="100%" height="100%" fill="#fff"/></svg>`,
      )}`,
      scale: scale(PTS_PER_FT, '1/8" = 1\'-0"'),
    });
    sheets.push(stressSheet);
    details.set(stressSheet.id, {
      sheet: stressSheet,
      pipes: tiles.flatMap((t) => t.pipes).map((p) => ({ ...p, view_id: null })),
      fittings: tiles.flatMap((t) => t.fittings),
      fixtures: tiles.flatMap((t) => t.fixtures),
      style_stats: styleStatsFor(tiles.flatMap((t) => t.pipes)),
      diagram_items: [],
    });
  }

  for (const sheet of sheets) {
    const d = details.get(sheet.id)!;
    sheet.counts = countsOf(d);
    d.sheet = sheet;
  }

  const meta: Meta = {
    systems: FALLBACK_SYSTEMS.map((s) => ({ ...s })),
    fixture_types: FALLBACK_FIXTURE_TYPES.map((f) => ({ ...f })),
    fitting_types: FALLBACK_FITTING_TYPES.map((f) => ({ ...f })),
    nominal_sizes: [0.25, 0.375, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 8, 10, 12].map(
      (v) => ({
        value: v,
        label: formatSize(v),
      }),
    ),
    llm_available: false,
    max_upload_mb: 200,
  };

  const project: ProjectOut = {
    id: DEV_PROJECT_ID,
    name: 'Cornerstone Medical Offices (demo data)',
    client: 'Demo',
    notes: null,
    created_at: NOW,
    updated_at: NOW,
    stats: {
      documents: 1,
      sheets: sheets.length,
      sheets_analyzed: 1,
      sheets_reviewed: 0,
      sheets_included: sheets.filter((s) => s.included).length,
      sheets_included_reviewed: 0,
      pipes: plan.pipes.length,
      fittings: plan.fittings.length,
      fixtures: plan.fixtures.length,
      total_pipe_ft: plan.pipes.reduce((s, p) => s + (p.existing ? 0 : (p.length_ft ?? 0)), 0),
      existing_pipe_ft: plan.pipes.reduce((s, p) => s + (p.existing ? (p.length_ft ?? 0) : 0), 0),
    },
    approval: null,
  };

  return { project, sheets, details, symbols, meta };
}

export function countsOf(
  d: Pick<SheetDetail, 'pipes' | 'fittings' | 'fixtures'>,
): SheetOut['counts'] {
  return {
    pipes: d.pipes.length,
    fittings: d.fittings.length,
    fixtures: d.fixtures.length,
    pipe_ft: d.pipes.reduce((s, p) => s + (p.existing ? 0 : (p.length_ft ?? 0)), 0),
    existing_pipe_ft: d.pipes.reduce((s, p) => s + (p.existing ? (p.length_ft ?? 0) : 0), 0),
  };
}
