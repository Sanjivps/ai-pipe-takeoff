/**
 * DEV ONLY — an in-memory stand-in for the API endpoints the viewer uses, so `/dev/viewer`
 * runs without the backend. It wraps `window.fetch` and answers only requests for the demo
 * project (ids starting with `dev-`); everything else goes to the real network. `/api/meta`
 * is answered by the real server when it is up, and by bundled vocabularies otherwise.
 *
 * Behaviour mirrors docs/API.md closely enough to exercise every viewer flow: item CRUD,
 * bulk edits, scale presets and calibration (lengths recomputed), re-analysis jobs with
 * progress and style overrides, and count-by-example.
 */
import { API_BASE } from '@/api/client';
import type {
  BBox,
  BulkItems,
  FindSimilarRequest,
  FittingCreate,
  FittingOut,
  FixtureCreate,
  FixtureOut,
  ItemsRestore,
  JobOut,
  PipeCreate,
  PipeOut,
  ReanalyzeRequest,
  ScaleSet,
  SheetDetail,
  SheetOut,
  SheetUpdate,
} from '@/api/types';
import { formatSize } from '@/lib/format';
import { bboxIntersects, distance, polylineLength } from '@/lib/geometry';

import { SCALE_PRESETS, scaleAt } from '../lib/measure';
import { buildDevDataset, countsOf, DEV_PROJECT_ID, type DevDataset } from './fixture';

const JOB_MS = 2600;

interface MockJob {
  job: JobOut;
  startedAt: number;
  request: ReanalyzeRequest;
  applied: boolean;
}

interface Installed {
  data: DevDataset;
  stress: boolean;
}

let installed: Installed | null = null;
let counter = 0;
const jobs = new Map<string, MockJob>();

const nowIso = () => new Date().toISOString().replace('Z', '');
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function json(body: unknown, status = 200): Response {
  if (status === 204) return new Response(null, { status });
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

const notFound = (what: string) => json({ detail: `${what} not found` }, 404);

/** Install (once) and return the dataset. Re-installing with another `stress` rebuilds it. */
export function installDevBackend({ stress = false }: { stress?: boolean } = {}): DevDataset {
  if (installed && installed.stress === stress) return installed.data;
  const first = !installed;
  installed = { data: buildDevDataset({ stress }), stress };
  if (first) {
    const realFetch = window.fetch.bind(window);
    window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await handle(input, init, realFetch);
      return response ?? realFetch(input, init);
    };
  }
  return installed.data;
}

// ------------------------------------------------------------------ helpers

function data(): DevDataset {
  if (!installed) throw new Error('dev backend not installed');
  return installed.data;
}

function findItem(
  id: string,
): { detail: SheetDetail; kind: 'pipes' | 'fittings' | 'fixtures'; index: number } | null {
  for (const detail of data().details.values()) {
    for (const kind of ['pipes', 'fittings', 'fixtures'] as const) {
      const index = (detail[kind] as { id: string }[]).findIndex((i) => i.id === id);
      if (index >= 0) return { detail, kind, index };
    }
  }
  return null;
}

function touch(detail: SheetDetail): void {
  // New array identities so consumers see changes, and fresh counts.
  detail.sheet = { ...detail.sheet, counts: countsOf(detail) };
  const list = data().sheets;
  const i = list.findIndex((s) => s.id === detail.sheet.id);
  if (i >= 0) list[i] = detail.sheet;
}

function pipeLength(sheet: SheetOut, points: PipeOut['points']): number | null {
  const first = points[0];
  if (!first) return null;
  const { ptsPerFt } = scaleAt(sheet, first);
  return ptsPerFt ? polylineLength(points) / ptsPerFt : null;
}

function recomputeLengths(detail: SheetDetail): void {
  detail.pipes = detail.pipes.map((p) => ({ ...p, length_ft: pipeLength(detail.sheet, p.points) }));
}

const newId = (prefix: string) => `dev-${prefix}-new-${(counter += 1)}`;

// ------------------------------------------------------------------ router

async function handle(
  input: RequestInfo | URL,
  init: RequestInit | undefined,
  realFetch: typeof fetch,
): Promise<Response | null> {
  const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  const url = new URL(raw, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith(`${API_BASE}/`))
    return null;
  const path = url.pathname.slice(API_BASE.length);
  const method = (init?.method ?? 'GET').toUpperCase();
  const body: unknown = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;

  if (path === '/meta' && method === 'GET') {
    try {
      const real = await realFetch(input, init);
      if (real.ok) return real;
    } catch {
      // Backend offline: use the bundled vocabularies.
    }
    return json(data().meta);
  }
  if (!path.includes('/dev-')) return null;

  await sleep(60 + Math.random() * 90);
  try {
    return route(method, path, body);
  } catch (error) {
    return json({ detail: error instanceof Error ? error.message : 'Mock backend error' }, 500);
  }
}

function route(method: string, path: string, body: unknown): Response {
  const d = data();
  const seg = path.split('/').filter(Boolean);

  // /projects/dev-project[...]
  if (seg[0] === 'projects' && seg[1] === DEV_PROJECT_ID) {
    if (seg.length === 2) return json(d.project);
    if (seg[2] === 'sheets') return json(d.sheets);
    if (seg[2] === 'jobs')
      return json(
        [...jobs.values()]
          .map((j) => refreshJob(j))
          .filter((j) => j.status === 'queued' || j.status === 'running'),
      );
    if (seg[2] === 'documents') return json([]);
    return notFound('Resource');
  }

  if (seg[0] === 'jobs' && seg[1]) {
    const job = jobs.get(seg[1]);
    return job ? json(refreshJob(job)) : notFound('Job');
  }

  if (seg[0] === 'sheets' && seg[1]) {
    const detail = d.details.get(seg[1]);
    if (!detail) return notFound('Sheet');
    const sub = seg.slice(2).join('/');
    if (sub === '' && method === 'GET') return json(detail);
    if (sub === '' && method === 'PATCH') {
      const patch = body as SheetUpdate;
      const values = Object.fromEntries(Object.entries(patch).filter(([, v]) => v != null));
      detail.sheet = { ...detail.sheet, ...values };
      touch(detail);
      return json(detail.sheet);
    }
    if (sub === 'scale' && method === 'POST') return json(setScale(detail, body as ScaleSet));
    if (sub === 'reanalyze' && method === 'POST')
      return json(startJob(detail, body as ReanalyzeRequest), 202);
    if (sub === 'pipes' && method === 'POST')
      return json(createPipe(detail, body as PipeCreate), 201);
    if (sub === 'fittings' && method === 'POST')
      return json(createFitting(detail, body as FittingCreate), 201);
    if (sub === 'fixtures' && method === 'POST')
      return json(createFixture(detail, body as FixtureCreate), 201);
    if (sub === 'items/bulk' && method === 'POST') return json(bulk(detail, body as BulkItems));
    if (sub === 'items/restore' && method === 'POST')
      return json(restore(detail, body as ItemsRestore));
    if (sub === 'fixtures/find-similar' && method === 'POST')
      return json(findSimilar(detail, body as FindSimilarRequest));
    return notFound('Endpoint');
  }

  if ((seg[0] === 'pipes' || seg[0] === 'fittings' || seg[0] === 'fixtures') && seg[1]) {
    const found = findItem(seg[1]);
    if (!found) return notFound('Item');
    const { detail, kind, index } = found;
    if (method === 'DELETE') {
      detail[kind] = (detail[kind] as { id: string }[]).filter((_, i) => i !== index) as never;
      touch(detail);
      return json(null, 204);
    }
    if (method === 'PATCH') {
      const item = updateItem(detail, kind, index, body as Record<string, unknown>);
      touch(detail);
      return json(item);
    }
  }
  return notFound('Endpoint');
}

// ------------------------------------------------------------------ items

function createPipe(detail: SheetDetail, body: PipeCreate): PipeOut | Response {
  if (!body.points || body.points.length < 2) throw new Error('A pipe needs at least two points');
  const pipe: PipeOut = {
    id: newId('p'),
    sheet_id: detail.sheet.id,
    points: body.points,
    system: body.system ?? 'UNKNOWN',
    size_in: body.size_in ?? null,
    size_label: body.size_in == null ? null : formatSize(body.size_in),
    existing: body.existing ?? false,
    material: body.material ?? null,
    material_source: body.material ? 'Estimator' : null,
    length_ft: pipeLength(detail.sheet, body.points),
    view_id: null,
    style: null,
    confidence: 1,
    source: 'manual',
    status: 'edited',
    notes: body.notes ?? null,
  };
  detail.pipes = [...detail.pipes, pipe];
  touch(detail);
  return pipe;
}

function createFitting(detail: SheetDetail, body: FittingCreate): FittingOut {
  const fitting: FittingOut = {
    id: newId('f'),
    sheet_id: detail.sheet.id,
    x: body.x,
    y: body.y,
    type: body.type,
    system: body.system ?? 'UNKNOWN',
    size_in: body.size_in ?? null,
    size2_in: body.size2_in ?? null,
    size_label: body.size_in == null ? null : formatSize(body.size_in),
    existing: body.existing ?? false,
    view_id: null,
    confidence: 1,
    source: 'manual',
    status: 'edited',
  };
  detail.fittings = [...detail.fittings, fitting];
  touch(detail);
  return fitting;
}

function createFixture(detail: SheetDetail, body: FixtureCreate): FixtureOut {
  const fixture: FixtureOut = {
    id: newId('x'),
    sheet_id: detail.sheet.id,
    bbox: body.bbox,
    type: body.type,
    tag: body.tag ?? null,
    system: null,
    view_id: null,
    confidence: 1,
    source: 'manual',
    status: 'edited',
  };
  detail.fixtures = [...detail.fixtures, fixture];
  touch(detail);
  return fixture;
}

function updateItem(
  detail: SheetDetail,
  kind: 'pipes' | 'fittings' | 'fixtures',
  index: number,
  patch: Record<string, unknown>,
) {
  const list = [...(detail[kind] as unknown as Record<string, unknown>[])];
  const values = Object.fromEntries(Object.entries(patch).filter(([, v]) => v !== undefined));
  const next: Record<string, unknown> = { ...list[index], ...values };
  if (patch.status == null) next.status = 'edited';
  if ('size_in' in values && 'size_label' in next)
    next.size_label = values.size_in == null ? null : formatSize(values.size_in as number);
  if (kind === 'pipes' && values.points)
    next.length_ft = pipeLength(detail.sheet, values.points as PipeOut['points']);
  list[index] = next;
  (detail as unknown as Record<string, unknown>)[kind] = list;
  return next;
}

/** Undo of a delete: the items back as they were (ids not on the sheet already). */
function restore(detail: SheetDetail, body: ItemsRestore): SheetDetail {
  const taken = new Set([...detail.pipes, ...detail.fittings, ...detail.fixtures].map((i) => i.id));
  const fresh = <T extends { id: string }>(items: T[] | undefined): T[] =>
    (items ?? []).filter((i) => !taken.has(i.id)).map((i) => ({ ...i, sheet_id: detail.sheet.id }));
  detail.pipes = [...detail.pipes, ...fresh(body.pipes)];
  detail.fittings = [...detail.fittings, ...fresh(body.fittings)];
  detail.fixtures = [...detail.fixtures, ...fresh(body.fixtures)];
  touch(detail);
  return detail;
}

function bulk(detail: SheetDetail, body: BulkItems): SheetDetail {
  const ids = new Set([
    ...(body.pipe_ids ?? []),
    ...(body.fitting_ids ?? []),
    ...(body.fixture_ids ?? []),
  ]);
  const apply = <T extends { id: string; status: string }>(
    items: T[],
    fields: (keyof BulkItems)[],
  ): T[] => {
    if (body.op === 'delete') return items.filter((i) => !ids.has(i.id));
    return items.map((i) => {
      if (!ids.has(i.id)) return i;
      if (body.op === 'verify') return { ...i, status: 'verified' };
      const patch: Record<string, unknown> = {};
      for (const f of fields) if (body[f] != null) patch[f] = body[f];
      const next = { ...i, ...patch, status: 'edited' } as T & { size_label?: string | null };
      if (patch.size_in != null && 'size_label' in next)
        next.size_label = formatSize(patch.size_in as number);
      return next;
    });
  };
  detail.pipes = apply(detail.pipes, ['system', 'size_in', 'existing']);
  detail.fittings = apply(detail.fittings, ['system', 'size_in', 'type']);
  detail.fixtures = apply(detail.fixtures, ['type']);
  touch(detail);
  return { ...detail };
}

// ------------------------------------------------------------------ scale

/** A picked print size: every scale that depends on it takes its printed scale × the factor. */
function setPrintSize(detail: SheetDetail, factor: number, viewId: number | null): SheetOut {
  const at = (s: SheetOut['scale']): SheetOut['scale'] =>
    s.printed_pts_per_ft && !s.nts
      ? {
          ...s,
          pts_per_ft: s.printed_pts_per_ft * factor,
          text: null,
          source: 'calibrated',
          confidence: 1,
          warning: null,
          needs_calibration: false,
        }
      : s;
  const sheet = detail.sheet;
  sheet.views = sheet.views.map((v) =>
    viewId == null || v.id === viewId ? { ...v, scale: at(v.scale) } : v,
  );
  if (viewId == null) sheet.scale = at(sheet.scale);
  detail.sheet = { ...sheet };
  recomputeLengths(detail);
  touch(detail);
  return detail.sheet;
}

function setScale(detail: SheetDetail, body: ScaleSet): SheetOut {
  if (body.print_factor) return setPrintSize(detail, body.print_factor, body.view_id ?? null);
  let ptsPerFt: number | null = null;
  let source: SheetOut['scale']['source'] = 'calibrated';
  if (body.preset) {
    const preset = SCALE_PRESETS.find((p) => p.label === body.preset);
    if (!preset) throw new Error(`Unknown scale “${body.preset}”`);
    ptsPerFt = preset.ptsPerFt;
    source = 'text';
  } else if (body.pts_per_ft) {
    ptsPerFt = body.pts_per_ft;
  } else if (body.p1 && body.p2 && body.distance_ft) {
    ptsPerFt = distance(body.p1, body.p2) / body.distance_ft;
  }
  if (!ptsPerFt || !Number.isFinite(ptsPerFt) || ptsPerFt <= 0) throw new Error('Invalid scale');
  const scale = {
    pts_per_ft: ptsPerFt,
    text: body.preset ?? null,
    source,
    nts: false,
    confidence: 1,
    warning: null,
  };
  const sheet = detail.sheet;
  if (body.view_id != null) {
    sheet.views = sheet.views.map((v) => (v.id === body.view_id ? { ...v, scale } : v));
  } else {
    sheet.scale = scale;
    sheet.views = sheet.views.map((v) => (v.scale.nts ? v : { ...v, scale }));
  }
  detail.sheet = { ...sheet };
  recomputeLengths(detail);
  touch(detail);
  return detail.sheet;
}

// ------------------------------------------------------------------ jobs

function startJob(detail: SheetDetail, request: ReanalyzeRequest): JobOut {
  const job: JobOut = {
    id: newId('job'),
    project_id: DEV_PROJECT_ID,
    document_id: detail.sheet.document_id,
    sheet_id: detail.sheet.id,
    kind: 'reanalyze_sheet',
    status: 'queued',
    progress: 0,
    message: 'Queued',
    error: null,
    created_at: nowIso(),
    finished_at: null,
  };
  jobs.set(job.id, { job, startedAt: Date.now(), request, applied: false });
  detail.sheet = { ...detail.sheet, status: 'analyzing' };
  touch(detail);
  return job;
}

const STEPS = [
  'Reading linework',
  'Classifying line styles',
  'Tracing pipes',
  'Counting fittings',
  'Saving',
];

function refreshJob(entry: MockJob): JobOut {
  const t = Math.min(1, (Date.now() - entry.startedAt) / JOB_MS);
  if (t >= 1 && !entry.applied) {
    entry.applied = true;
    applyReanalysis(entry);
    entry.job = {
      ...entry.job,
      status: 'done',
      progress: 1,
      message: 'Done',
      finished_at: nowIso(),
    };
  } else if (t < 1) {
    entry.job = {
      ...entry.job,
      status: 'running',
      progress: Math.round(t * 100) / 100,
      message: STEPS[Math.min(STEPS.length - 1, Math.floor(t * STEPS.length))]!,
    };
  }
  return entry.job;
}

function applyReanalysis({ job, request }: MockJob): void {
  const detail = job.sheet_id ? data().details.get(job.sheet_id) : undefined;
  if (!detail) return;
  const overrides = request.style_overrides ?? {};
  const keep = request.keep_reviewed ?? true;
  const kept = (i: { status: string; source: string }) =>
    keep && (i.status !== 'auto' || i.source === 'manual');
  let pipes = detail.pipes;
  for (const [style, system] of Object.entries(overrides)) {
    pipes =
      system === null
        ? pipes.filter((p) => p.style !== style || kept(p))
        : pipes.map((p) =>
            p.style === style && !kept(p)
              ? { ...p, system, confidence: Math.max(p.confidence, 0.9) }
              : p,
          );
    detail.style_stats = detail.style_stats.map((s) =>
      s.style === style ? { ...s, classification: system } : s,
    );
  }
  if (!keep) {
    pipes = pipes
      .filter((p) => p.source === 'auto')
      .map((p) => ({ ...p, status: 'auto' as const }));
    detail.fittings = detail.fittings
      .filter((f) => f.source === 'auto')
      .map((f) => ({ ...f, status: 'auto' as const }));
    detail.fixtures = detail.fixtures
      .filter((f) => f.source === 'auto')
      .map((f) => ({ ...f, status: 'auto' as const }));
  }
  detail.pipes = pipes;
  detail.sheet = { ...detail.sheet, status: 'ready' };
  touch(detail);
}

// ------------------------------------------------------------------ count by example

function overlap(a: BBox, b: BBox): number {
  const w = Math.min(a[2], b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[3], b[3]) - Math.max(a[1], b[1]);
  return w > 0 && h > 0 ? w * h : 0;
}

function findSimilar(detail: SheetDetail, req: FindSimilarRequest) {
  const d = data();
  const own = d.symbols.get(detail.sheet.id) ?? [];
  const example = own
    .map((s) => ({ s, o: overlap(s.bbox, req.bbox) }))
    .filter((x) => x.o > 0)
    .sort((a, b) => b.o - a.o)[0]?.s;
  const created: FixtureOut[] = [];
  const matchedSheets = new Set<string>();
  let alreadyCounted = 0;
  const targets = req.scope === 'project' ? [...d.details.values()] : [detail];
  for (const target of targets) {
    const symbols = d.symbols.get(target.sheet.id) ?? [];
    for (const s of symbols) {
      if (!example || s.type !== example.type) continue;
      if (target.fixtures.some((f) => bboxIntersects(f.bbox, s.bbox))) {
        alreadyCounted += 1;
        matchedSheets.add(target.sheet.id);
        continue;
      }
      const fixture = createFixture(target, { bbox: s.bbox, type: req.type, tag: req.tag ?? null });
      created.push({ ...fixture, source: 'auto', status: 'auto', confidence: 0.9 });
      target.fixtures = target.fixtures.map((f) =>
        f.id === fixture.id ? { ...f, source: 'auto', status: 'auto', confidence: 0.9 } : f,
      );
      matchedSheets.add(target.sheet.id);
    }
  }
  return { created, matched_sheets: matchedSheets.size, already_counted: alreadyCounted };
}
