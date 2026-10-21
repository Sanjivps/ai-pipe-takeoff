import { afterEach, describe, expect, it, vi } from 'vitest';

import { makeFixture, makeJob } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';

import { ApiError } from './client';
import { runFindSimilar } from './findSimilarJob';
import type { FindSimilarRequest, FindSimilarResult } from './types';

afterEach(() => {
  vi.unstubAllGlobals();
});

const request: FindSimilarRequest = { bbox: [1, 1, 5, 5], type: 'floor_drain', scope: 'project' };
const result: FindSimilarResult = {
  created: [makeFixture({ id: 'f1', sheet_id: 's2' })],
  matched_sheets: 1,
  already_counted: 0,
};

describe('runFindSimilar', () => {
  it('searches one sheet synchronously', async () => {
    const api = mockApi({ 'POST /api/sheets/:id/fixtures/find-similar': result });
    await expect(runFindSimilar('s1', { ...request, scope: 'sheet' })).resolves.toEqual(result);
    expect(api.calls.map((c) => c.path)).toEqual(['/api/sheets/s1/fixtures/find-similar']);
  });

  it('runs a project search as a job and polls it until done', async () => {
    let polls = 0;
    const running = makeJob({ id: 'j1', kind: 'find_similar', status: 'running', progress: 0.5 });
    const api = mockApi({
      'POST /api/sheets/:id/fixtures/find-similar/jobs': {
        status: 202,
        body: { ...running, status: 'queued', progress: 0, message: 'Queued' },
      },
      'GET /api/jobs/:id/find-similar': () => {
        polls += 1;
        return polls < 3
          ? { job: { ...running, message: `Searched ${polls} of 3 sheets` }, result: null }
          : { job: { ...running, status: 'done', progress: 1, message: 'Found 1 match' }, result };
      },
    });
    const seen: string[] = [];
    const out = await runFindSimilar('s1', request, {
      intervalMs: 1,
      onProgress: (p) => seen.push(`${p.progress}:${p.message}`),
    });
    expect(out).toEqual(result);
    expect(api.calls[0]?.body).toEqual(request);
    expect(seen).toEqual([
      '0:Queued',
      '0.5:Searched 1 of 3 sheets',
      '0.5:Searched 2 of 3 sheets',
      '1:Found 1 match',
    ]);
  });

  it('reports a failed job as an ApiError with its reason', async () => {
    mockApi({
      'POST /api/sheets/:id/fixtures/find-similar/jobs': makeJob({
        id: 'j1',
        kind: 'find_similar',
      }),
      'GET /api/jobs/:id/find-similar': {
        job: makeJob({
          id: 'j1',
          kind: 'find_similar',
          status: 'error',
          error: 'The matcher broke.',
        }),
        result: null,
      },
    });
    const error = await runFindSimilar('s1', request, { intervalMs: 1 }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).detail).toBe('The matcher broke.');
  });

  it('falls back to the synchronous search on a server without the job endpoint', async () => {
    const api = mockApi({ 'POST /api/sheets/:id/fixtures/find-similar': result });
    await expect(runFindSimilar('s1', request)).resolves.toEqual(result);
    expect(api.calls.map((c) => c.path)).toEqual([
      '/api/sheets/s1/fixtures/find-similar/jobs',
      '/api/sheets/s1/fixtures/find-similar',
    ]);
  });

  it('does not fall back when the sheet is gone or the project is busy', async () => {
    mockApi({
      'POST /api/sheets/:id/fixtures/find-similar/jobs': {
        status: 404,
        body: { detail: 'Sheet not found' },
      },
    });
    await expect(runFindSimilar('s1', request)).rejects.toMatchObject({ status: 404 });
    mockApi({
      'POST /api/sheets/:id/fixtures/find-similar/jobs': {
        status: 409,
        body: { detail: 'A count-by-example is already running on this project.' },
      },
    });
    await expect(runFindSimilar('s1', request)).rejects.toMatchObject({ status: 409 });
  });

  it('stops polling when aborted', async () => {
    mockApi({
      'POST /api/sheets/:id/fixtures/find-similar/jobs': makeJob({
        id: 'j1',
        kind: 'find_similar',
      }),
      'GET /api/jobs/:id/find-similar': {
        job: makeJob({ id: 'j1', kind: 'find_similar' }),
        result: null,
      },
    });
    const controller = new AbortController();
    const pending = runFindSimilar('s1', request, { intervalMs: 5, signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });
});
