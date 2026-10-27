import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  makeDocument,
  makeFitting,
  makeFixture,
  makeJob,
  makePipe,
  makeProject,
  makeSheet,
  makeSettings,
  makeSheetDetail,
} from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { createTestQueryClient, createWrapper } from '@/test/utils';

import {
  applyBulkOptimistic,
  projectIdForSheet,
  shouldPollSheets,
  useActiveJobs,
  pipePatchMovesFittings,
  useBulkItems,
  useCreatePipe,
  useCreateProject,
  useDeletePipe,
  useFindSimilar,
  useJob,
  useMeta,
  useProjects,
  useReanalyzeDocument,
  useSheetDetail,
  useSheets,
  useTakeoff,
  useUpdateFixture,
  useUpdatePipe,
  useUpdateProjectSettings,
  useUpdateSheet,
} from './hooks';
import { normalizeTakeoffQuery, queryKeys } from './queryKeys';
import type { DocumentOut, JobOut, SheetDetail, SheetOut } from './types';

afterEach(() => {
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function setup() {
  const queryClient = createTestQueryClient();
  return { queryClient, wrapper: createWrapper({ queryClient }) };
}

describe('polling predicates', () => {
  it('polls while sheets, documents or jobs are busy', () => {
    expect(shouldPollSheets(undefined)).toBe(false);
    expect(shouldPollSheets([makeSheet({ status: 'ready' })])).toBe(false);
    expect(shouldPollSheets([makeSheet({ status: 'pending' })])).toBe(true);
    expect(shouldPollSheets([makeSheet({ status: 'analyzing' })])).toBe(true);
    expect(shouldPollSheets([], [makeDocument({ status: 'processing' })])).toBe(true);
    expect(
      shouldPollSheets([], [makeDocument({ status: 'error' })], [makeJob({ status: 'queued' })]),
    ).toBe(true);
    expect(shouldPollSheets([], [], [makeJob({ status: 'done' })])).toBe(false);
  });

  it('normalizes takeoff options for stable keys', () => {
    expect(normalizeTakeoffQuery({ sheetIds: ['b', 'a'] })).toEqual({
      includeExisting: null,
      sheetIds: ['a', 'b'],
    });
    expect(normalizeTakeoffQuery({ sheetIds: [] })).toEqual({
      includeExisting: null,
      sheetIds: null,
    });
    expect(queryKeys.takeoff('p', { sheetIds: ['b', 'a'] })).toEqual(
      queryKeys.takeoff('p', { sheetIds: ['a', 'b'] }),
    );
  });
});

describe('queries', () => {
  it('loads meta once and projects', async () => {
    const api = mockApi({
      'GET /api/meta': {
        systems: [],
        fixture_types: [],
        fitting_types: [],
        nominal_sizes: [],
        llm_available: false,
      },
      'GET /api/projects': [makeProject({ name: 'A' })],
    });
    const { wrapper } = setup();
    const meta = renderHook(() => useMeta(), { wrapper });
    const projects = renderHook(() => useProjects(), { wrapper });
    await waitFor(() => expect(meta.result.current.isSuccess).toBe(true));
    await waitFor(() => expect(projects.result.current.data?.[0]?.name).toBe('A'));
    renderHook(() => useMeta(), { wrapper });
    expect(api.calls.filter((c) => c.path === '/api/meta')).toHaveLength(1);
  });

  it('sends takeoff options as query params', async () => {
    const api = mockApi({ 'GET /api/projects/:pid/takeoff': { lines: [] } });
    const { wrapper } = setup();
    const { result } = renderHook(() => useTakeoff('p1', { includeExisting: true }), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(api.calls[0]?.query.get('include_existing')).toBe('true');
  });

  it('does not fetch without an id', () => {
    const api = mockApi({});
    const { wrapper } = setup();
    const { result } = renderHook(() => useSheets(undefined), { wrapper });
    expect(result.current.fetchStatus).toBe('idle');
    expect(api.calls).toHaveLength(0);
  });

  it('refreshes project data when an active job finishes', async () => {
    let jobs = [makeJob({ id: 'j1', project_id: 'p1', status: 'running' })];
    const api = mockApi({
      'GET /api/projects/:pid/jobs': () => jobs,
      'GET /api/projects/:pid/sheets': [makeSheet({ project_id: 'p1' })],
    });
    const { wrapper, queryClient } = setup();
    renderHook(() => useSheets('p1'), { wrapper });
    const jobsHook = renderHook(() => useActiveJobs('p1'), { wrapper });
    await waitFor(() => expect(jobsHook.result.current.data).toHaveLength(1));
    const sheetCallsBefore = api.calls.filter((c) => c.path.endsWith('/sheets')).length;

    jobs = [];
    await act(() => queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs('p1') }));
    await waitFor(() => expect(jobsHook.result.current.data).toHaveLength(0));
    await waitFor(() =>
      expect(api.calls.filter((c) => c.path.endsWith('/sheets')).length).toBeGreaterThan(
        sheetCallsBefore,
      ),
    );
  });
});

describe('useJob', () => {
  it('removes a finished job from the cached active jobs so sheets stop polling', async () => {
    let status: 'running' | 'done' = 'running';
    mockApi({
      'GET /api/jobs/:jid': () => makeJob({ id: 'j1', project_id: 'p1', status }),
    });
    const { wrapper, queryClient } = setup();
    // Cached by the sheet list earlier; nothing observes it in the viewer.
    queryClient.setQueryData(queryKeys.activeJobs('p1'), [
      makeJob({ id: 'j1', project_id: 'p1', status: 'running' }),
    ]);
    const hook = renderHook(() => useJob('j1'), { wrapper });
    await waitFor(() => expect(hook.result.current.data?.status).toBe('running'));
    status = 'done';
    await act(() => queryClient.invalidateQueries({ queryKey: queryKeys.job('j1') }));
    await waitFor(() => expect(hook.result.current.data?.status).toBe('done'));
    expect(queryClient.getQueryData(queryKeys.activeJobs('p1'))).toEqual([]);
  });
});

describe('project mutations', () => {
  it('adds a created project to the cached list', async () => {
    const created = makeProject({ id: 'new', name: 'Created' });
    mockApi({
      'POST /api/projects': { status: 201, body: created },
      'GET /api/projects': [created],
    });
    const { wrapper, queryClient } = setup();
    queryClient.setQueryData(queryKeys.projects(), [makeProject({ id: 'old' })]);
    const { result } = renderHook(() => useCreateProject(), { wrapper });
    await act(() => result.current.mutateAsync({ name: 'Created' }));
    expect(queryClient.getQueryData(queryKeys.projectDetail('new'))).toEqual(created);
  });
});

describe('useUpdateProjectSettings', () => {
  it('refreshes the project header, list, sheets, takeoff and Activity after a save', async () => {
    const saved = makeSettings({ waste_factor_pct: 15 });
    mockApi({ 'PUT /api/projects/:pid/settings': saved });
    const { queryClient, wrapper } = setup();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const { result } = renderHook(() => useUpdateProjectSettings('p1'), { wrapper });
    await act(() => result.current.mutateAsync(saved));
    const keys = invalidate.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey));
    // The approval can go stale: the header and tab badges come from the project detail.
    expect(keys).toContain(JSON.stringify(queryKeys.projectDetail('p1')));
    expect(keys).toContain(JSON.stringify(queryKeys.projects()));
    expect(keys).toContain(JSON.stringify(queryKeys.sheets('p1')));
    expect(keys).toContain(JSON.stringify(queryKeys.takeoffAll('p1')));
    expect(keys).toContain(JSON.stringify([...queryKeys.project('p1'), 'history']));
    expect(queryClient.getQueryData(queryKeys.projectSettings('p1'))).toEqual(saved);
  });
});

describe('item mutations', () => {
  const sheetId = 'sheet';
  const pipe = makePipe({
    id: 'p1',
    sheet_id: sheetId,
    system: 'SAN',
    size_in: 4,
    size_label: '4"',
  });

  function seed() {
    const ctx = setup();
    const detail = makeSheetDetail({
      sheet: makeSheet({ id: sheetId, project_id: 'proj' }),
      pipes: [pipe, makePipe({ id: 'p2', sheet_id: sheetId })],
      fixtures: [makeFixture({ id: 'f1', sheet_id: sheetId })],
    });
    ctx.queryClient.setQueryData(queryKeys.sheetDetail(sheetId), detail);
    const detailNow = () =>
      ctx.queryClient.getQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId))!;
    return { ...ctx, detailNow };
  }

  it('applies pipe edits optimistically, then takes the server result', async () => {
    const gate = deferred<void>();
    mockApi({
      'PATCH /api/pipes/:id': async ({ body }) => {
        await gate.promise;
        return {
          ...pipe,
          ...(body as object),
          status: 'edited',
          size_label: '2"',
          length_ft: 12.5,
        };
      },
      'GET /api/projects/:pid/takeoff': { lines: [] },
    });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });

    act(() => result.current.mutate({ id: 'p1', patch: { system: 'VENT', size_in: 2 } }));
    await waitFor(() =>
      expect(detailNow().pipes[0]).toMatchObject({
        system: 'VENT',
        size_in: 2,
        size_label: '2"',
        status: 'edited',
      }),
    );

    gate.resolve();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(detailNow().pipes[0]?.length_ft).toBe(12.5);
    expect(detailNow().pipes).toHaveLength(2);
  });

  it('rolls back a failed edit', async () => {
    mockApi({
      'PATCH /api/pipes/:id': { status: 422, body: { detail: 'Unknown system' } },
      'GET /api/sheets/:id': makeSheetDetail({ sheet: makeSheet({ id: sheetId }), pipes: [pipe] }),
    });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    act(() => result.current.mutate({ id: 'p1', patch: { system: 'NOPE' } }));
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(detailNow().pipes[0]?.system).toBe('SAN');
  });

  it('keeps an explicit status from the patch', async () => {
    const gate = deferred<void>();
    mockApi({
      'PATCH /api/pipes/:id': async () => {
        await gate.promise;
        return { ...pipe, status: 'verified' };
      },
    });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    act(() => result.current.mutate({ id: 'p1', patch: { status: 'verified' } }));
    await waitFor(() => expect(detailNow().pipes[0]?.status).toBe('verified'));
    gate.resolve();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
  });

  it('removes deleted pipes optimistically', async () => {
    mockApi({ 'DELETE /api/pipes/:id': { status: 204 } });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useDeletePipe(sheetId), { wrapper });
    await act(() => result.current.mutateAsync('p1'));
    expect(detailNow().pipes.map((p) => p.id)).toEqual(['p2']);
  });

  it('applies bulk operations optimistically', () => {
    const detail = makeSheetDetail({
      pipes: [makePipe({ id: 'a' }), makePipe({ id: 'b' })],
      fixtures: [makeFixture({ id: 'f' })],
    });
    const verified = applyBulkOptimistic(detail, {
      op: 'verify',
      pipe_ids: ['a'],
      fixture_ids: ['f'],
    });
    expect(verified.pipes.map((p) => p.status)).toEqual(['verified', 'auto']);
    expect(verified.fixtures[0]?.status).toBe('verified');
    const deleted = applyBulkOptimistic(detail, { op: 'delete', pipe_ids: ['b'] });
    expect(deleted.pipes.map((p) => p.id)).toEqual(['a']);
    const updated = applyBulkOptimistic(detail, {
      op: 'update',
      pipe_ids: ['a', 'b'],
      system: 'CW',
      size_in: 0.75,
    });
    expect(
      updated.pipes.every(
        (p) => p.system === 'CW' && p.size_label === '3/4"' && p.status === 'edited',
      ),
    ).toBe(true);
    expect(updated.fixtures[0]?.status).toBe('auto');
  });

  it('replaces the detail with the bulk response', async () => {
    const serverDetail = makeSheetDetail({ sheet: makeSheet({ id: sheetId }), pipes: [] });
    mockApi({ 'POST /api/sheets/:id/items/bulk': serverDetail });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useBulkItems(sheetId), { wrapper });
    await act(() => result.current.mutateAsync({ op: 'delete', pipe_ids: ['p1', 'p2'] }));
    expect(detailNow().pipes).toEqual([]);
  });

  it('adds similar fixtures found on this sheet', async () => {
    const found = [
      makeFixture({ id: 'n1', sheet_id: sheetId }),
      makeFixture({ id: 'n2', sheet_id: 'other' }),
    ];
    mockApi({
      'POST /api/sheets/:id/fixtures/find-similar': { created: found, matched_sheets: 2 },
    });
    const { wrapper, detailNow } = seed();
    const { result } = renderHook(() => useFindSimilar(sheetId), { wrapper });
    await act(() =>
      result.current.mutateAsync({ bbox: [0, 0, 10, 10], type: 'floor_drain', scope: 'project' }),
    );
    expect(detailNow().fixtures.map((f) => f.id)).toEqual(['f1', 'n1']);
  });

  it('finds the project of a cached sheet', () => {
    const { queryClient } = seed();
    expect(projectIdForSheet(queryClient, sheetId)).toBe('proj');
    queryClient.setQueryData<SheetOut[]>(queryKeys.sheets('p9'), [
      makeSheet({ id: 'listed', project_id: 'p9' }),
    ]);
    expect(projectIdForSheet(queryClient, 'listed')).toBe('p9');
    expect(projectIdForSheet(queryClient, 'nowhere')).toBeUndefined();
  });
});

describe('sheet mutations', () => {
  it('toggles flags optimistically in list and detail and rolls back on error', async () => {
    const gate = deferred<void>();
    mockApi({
      'PATCH /api/sheets/:id': async () => {
        await gate.promise;
        return { status: 500, body: { detail: 'db locked' } };
      },
    });
    const { queryClient, wrapper } = setup();
    const sheet = makeSheet({ id: 's1', project_id: 'p1', included: true });
    queryClient.setQueryData(queryKeys.sheets('p1'), [sheet]);
    queryClient.setQueryData(queryKeys.sheetDetail('s1'), makeSheetDetail({ sheet }));
    const { result } = renderHook(() => useUpdateSheet('p1'), { wrapper });

    act(() => result.current.mutate({ sheetId: 's1', patch: { included: false, title: null } }));
    await waitFor(() =>
      expect(queryClient.getQueryData<SheetOut[]>(queryKeys.sheets('p1'))?.[0]?.included).toBe(
        false,
      ),
    );
    expect(queryClient.getQueryData<SheetOut[]>(queryKeys.sheets('p1'))?.[0]?.title).toBe(
      sheet.title,
    );
    expect(queryClient.getQueryData<SheetDetail>(queryKeys.sheetDetail('s1'))?.sheet.included).toBe(
      false,
    );
    gate.resolve();
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(queryClient.getQueryData<SheetOut[]>(queryKeys.sheets('p1'))?.[0]?.included).toBe(true);
    expect(queryClient.getQueryData<SheetDetail>(queryKeys.sheetDetail('s1'))?.sheet.included).toBe(
      true,
    );
  });
});

describe('fittings follow pipe edits', () => {
  const sheetId = 'sheet';
  const pipe = makePipe({ id: 'p1', sheet_id: sheetId, system: 'SAN', size_in: 4 });
  const elbow = makeFitting({ id: 'e1', sheet_id: sheetId, system: 'SAN', size_in: 4 });

  /** A server whose sheet detail already shows the fitting re-derived from the edited pipe. */
  function server(extra: Parameters<typeof mockApi>[0] = {}) {
    let fittingSize = 4;
    const api = mockApi({
      'GET /api/sheets/:id': () =>
        makeSheetDetail({
          sheet: makeSheet({ id: sheetId, project_id: 'proj' }),
          pipes: [{ ...pipe, size_in: fittingSize }],
          fittings: [{ ...elbow, size_in: fittingSize }],
        }),
      'PATCH /api/pipes/:id': ({ body }) => {
        const patch = body as { size_in?: number };
        if (patch.size_in !== undefined) fittingSize = patch.size_in;
        return { ...pipe, ...(body as object), status: 'edited' };
      },
      'GET /api/projects/:pid/takeoff': { lines: [] },
      'GET /api/projects/:pid/sheets': [],
      'GET /api/projects/:pid': makeProject({ id: 'proj' }),
      'GET /api/projects': [],
      ...extra,
    });
    const sheetGets = () =>
      api.calls.filter((c) => c.method === 'GET' && c.path === `/api/sheets/${sheetId}`).length;
    return { api, sheetGets };
  }

  async function mountViewer() {
    const ctx = setup();
    // The viewer observes the sheet detail; only observed queries refetch.
    const detail = renderHook(() => useSheetDetail(sheetId), { wrapper: ctx.wrapper });
    await waitFor(() => expect(detail.result.current.isSuccess).toBe(true));
    const fitting = () =>
      ctx.queryClient.getQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId))?.fittings[0];
    return { ...ctx, fitting };
  }

  it('knows which pipe changes move fittings', () => {
    expect(pipePatchMovesFittings({ size_in: 2 })).toBe(true);
    expect(pipePatchMovesFittings({ size_in: null })).toBe(true);
    expect(pipePatchMovesFittings({ system: 'VENT' })).toBe(true);
    expect(pipePatchMovesFittings({ existing: true })).toBe(true);
    expect(
      pipePatchMovesFittings({
        points: [
          [0, 0],
          [1, 1],
        ],
      }),
    ).toBe(true);
    expect(pipePatchMovesFittings({ status: 'verified' })).toBe(false);
    expect(pipePatchMovesFittings({ notes: 'x', material: null })).toBe(false);
  });

  it('refetches the sheet after a pipe size change so its fittings update', async () => {
    const { sheetGets } = server();
    const { wrapper, fitting } = await mountViewer();
    expect(sheetGets()).toBe(1);
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    await act(() => result.current.mutateAsync({ id: 'p1', patch: { size_in: 2 } }));
    await waitFor(() => expect(fitting()?.size_in).toBe(2));
    expect(sheetGets()).toBe(2);
  });

  it('does not refetch for an edit that leaves the fittings alone', async () => {
    const { sheetGets } = server();
    const { wrapper } = await mountViewer();
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    await act(() => result.current.mutateAsync({ id: 'p1', patch: { status: 'verified' } }));
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(sheetGets()).toBe(1);
  });

  it('refetches once, after the last of several overlapping edits settles', async () => {
    const gates = [deferred<void>(), deferred<void>()];
    let n = 0;
    const { sheetGets } = server({
      'PATCH /api/pipes/:id': async ({ body }) => {
        await gates[n++]!.promise;
        return { ...pipe, ...(body as object), status: 'edited' };
      },
    });
    const { wrapper } = await mountViewer();
    const { result } = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ id: 'p1', patch: { size_in: 2 } });
      second = result.current.mutateAsync({ id: 'p1', patch: { size_in: 3 } });
    });
    await act(async () => {
      gates[0]!.resolve();
      await first;
      await new Promise((r) => setTimeout(r, 20));
    });
    // The second edit is still in flight: a refetch now would undo its optimistic state.
    expect(sheetGets()).toBe(1);
    await act(async () => {
      gates[1]!.resolve();
      await second;
    });
    await waitFor(() => expect(sheetGets()).toBe(2));
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(sheetGets()).toBe(2);
  });

  it('refetches after drawing or deleting a pipe', async () => {
    const { sheetGets } = server({
      'POST /api/sheets/:id/pipes': {
        status: 201,
        body: makePipe({ id: 'new', sheet_id: sheetId }),
      },
      'DELETE /api/pipes/:id': { status: 204 },
    });
    const { wrapper } = await mountViewer();
    const create = renderHook(() => useCreatePipe(sheetId), { wrapper });
    await act(() =>
      create.result.current.mutateAsync({
        points: [
          [0, 0],
          [10, 0],
        ],
      }),
    );
    await waitFor(() => expect(sheetGets()).toBe(2));
    const remove = renderHook(() => useDeletePipe(sheetId), { wrapper });
    await act(() => remove.result.current.mutateAsync('new'));
    await waitFor(() => expect(sheetGets()).toBe(3));
  });

  it('runs a fittings refresh again when the next edit cancels it', async () => {
    const sheetGate = deferred<void>();
    let holdSheet = false;
    let fittingSize = 4;
    const { sheetGets } = server({
      'GET /api/sheets/:id': async () => {
        if (holdSheet) await sheetGate.promise;
        return makeSheetDetail({
          sheet: makeSheet({ id: sheetId, project_id: 'proj' }),
          pipes: [{ ...pipe, size_in: fittingSize }],
          fittings: [{ ...elbow, size_in: fittingSize }],
          fixtures: [makeFixture({ id: 'f1', sheet_id: sheetId })],
        });
      },
      'PATCH /api/pipes/:id': ({ body }) => {
        fittingSize = (body as { size_in: number }).size_in;
        return { ...pipe, ...(body as object), status: 'edited' };
      },
      'PATCH /api/fixtures/:id': ({ body }) => ({
        ...makeFixture({ id: 'f1', sheet_id: sheetId }),
        ...(body as object),
      }),
    });
    const { wrapper, fitting } = await mountViewer();
    const pipes = renderHook(() => useUpdatePipe(sheetId), { wrapper });
    const fixtures = renderHook(() => useUpdateFixture(sheetId), { wrapper });

    holdSheet = true;
    await act(() => pipes.result.current.mutateAsync({ id: 'p1', patch: { size_in: 2 } }));
    await waitFor(() => expect(sheetGets()).toBe(2)); // the refresh is in flight...
    // ...when a fixture edit starts: it cancels the refresh to apply its optimistic change.
    await act(() => fixtures.result.current.mutateAsync({ id: 'f1', patch: { tag: 'WC-2' } }));
    holdSheet = false;
    sheetGate.resolve();
    await waitFor(() => expect(sheetGets()).toBe(3));
    await waitFor(() => expect(fitting()?.size_in).toBe(2));
  });
});

describe('useReanalyzeDocument', () => {
  it('queues the failed file and puts its job in the progress strip', async () => {
    const job = makeJob({ id: 'j9', project_id: 'p1', document_id: 'd1', status: 'queued' });
    const api = mockApi({
      'POST /api/documents/:id/reanalyze': { status: 202, body: job },
      'GET /api/projects/:pid/documents': [makeDocument({ id: 'd1', status: 'queued' })],
      'GET /api/projects/:pid/jobs': [job],
      'GET /api/projects/:pid/sheets': [],
    });
    const { queryClient, wrapper } = setup();
    queryClient.setQueryData<DocumentOut[]>(queryKeys.documents('p1'), [
      makeDocument({ id: 'd1', status: 'error', error: 'The PDF could not be read.' }),
    ]);
    const { result } = renderHook(() => useReanalyzeDocument('p1'), { wrapper });
    await act(() => result.current.mutateAsync('d1'));
    expect(api.calls.find((c) => c.method === 'POST')?.path).toBe('/api/documents/d1/reanalyze');
    expect(queryClient.getQueryData<DocumentOut[]>(queryKeys.documents('p1'))?.[0]).toMatchObject({
      status: 'queued',
      error: null,
    });
    expect(queryClient.getQueryData<JobOut[]>(queryKeys.activeJobs('p1'))).toEqual([job]);
  });
});
