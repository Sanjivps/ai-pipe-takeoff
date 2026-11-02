import { afterEach, describe, expect, it, vi } from 'vitest';

import { makeProject, makeSheetDetail } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';

import { isSignInRequired } from './auth';
import {
  ApiError,
  apiFetch,
  buildQuery,
  createProject,
  deletePipe,
  downloadExport,
  errorDetailFromBody,
  exportUrl,
  filenameFromContentDisposition,
  getSheet,
  getTakeoff,
  isDuplicateUpload,
  listJobs,
  reanalyzeDocument,
  RATE_LIMIT_MAX_RETRIES,
  resolveApiUrl,
  retryAfterSeconds,
  SERVER_ERROR_DETAIL,
  SERVER_UNAVAILABLE_DETAIL,
  SIGN_IN_DETAIL,
  updatePipe,
  uploadDocument,
} from './client';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('query building', () => {
  it('skips empty values and comma-joins arrays', () => {
    expect(buildQuery(undefined)).toBe('');
    expect(buildQuery({ a: undefined, b: null, c: [] })).toBe('');
    expect(buildQuery({ include_existing: true, sheet_ids: ['a', 'b'] })).toBe(
      '?include_existing=true&sheet_ids=a%2Cb',
    );
    expect(buildQuery({ n: 0, s: 'x y' })).toBe('?n=0&s=x+y');
  });

  it('builds export URLs; the PDF export takes no query', () => {
    expect(exportUrl('p1', 'csv', { includeExisting: false, sheetIds: ['s1'] })).toBe(
      '/api/projects/p1/export.csv?include_existing=false&sheet_ids=s1',
    );
    expect(exportUrl('p1', 'xlsx')).toBe('/api/projects/p1/export.xlsx');
    expect(exportUrl('p1', 'pdf', { includeExisting: true })).toBe('/api/projects/p1/export.pdf');
  });

  it('resolves URLs returned by the API', () => {
    expect(resolveApiUrl('/api/sheets/1/image')).toBe('/api/sheets/1/image');
    expect(resolveApiUrl('/sheets/1/image')).toBe('/api/sheets/1/image');
    expect(resolveApiUrl('sheets/1/image')).toBe('/api/sheets/1/image');
    expect(resolveApiUrl('https://cdn.example/x.png')).toBe('https://cdn.example/x.png');
  });
});

describe('error details', () => {
  it('reads string and validation-list details', () => {
    expect(errorDetailFromBody(400, { detail: 'Not a PDF' })).toBe('Not a PDF');
    expect(
      errorDetailFromBody(422, {
        detail: [
          { loc: ['body', 'points'], msg: 'List should have at least 2 items', type: 'too_short' },
        ],
      }),
    ).toBe('points: List should have at least 2 items');
    expect(errorDetailFromBody(413, undefined)).toMatch(/too large/);
    expect(errorDetailFromBody(502, undefined)).toBe(SERVER_UNAVAILABLE_DETAIL);
    expect(errorDetailFromBody(500, undefined)).toMatch(/Something went wrong on the server/);
  });

  it('turns a JSON "Internal server error" detail into the one server wording', () => {
    expect(errorDetailFromBody(500, { detail: 'Internal server error' })).toBe(SERVER_ERROR_DETAIL);
    expect(errorDetailFromBody(500, { detail: 'Sheet image could not be rendered.' })).toBe(
      'Sheet image could not be rendered.',
    );
  });

  it('never shows status codes, HTML error pages or bare "Internal Server Error"', () => {
    const notFound = errorDetailFromBody(404, undefined, 'Not Found');
    expect(notFound).toBe('This no longer exists. Reload the page to see the latest.');
    expect(notFound).not.toMatch(/\d/);
    const fallback = errorDetailFromBody(418, undefined, "I'm a teapot");
    expect(fallback).toBe('Couldn’t complete that. Try again.');
    expect(fallback).not.toMatch(/\d/);
    expect(
      errorDetailFromBody(502, '<html><title>502 Bad Gateway</title></html>', 'Bad Gateway'),
    ).toBe(SERVER_UNAVAILABLE_DETAIL);
    expect(errorDetailFromBody(503, 'Service Unavailable')).toBe(SERVER_UNAVAILABLE_DETAIL);
    expect(errorDetailFromBody(504, '')).toBe(SERVER_UNAVAILABLE_DETAIL);
    // The app's own 503 says why
    expect(errorDetailFromBody(503, { detail: 'The server is busy.' })).toBe('The server is busy.');
    expect(errorDetailFromBody(500, 'Internal Server Error')).toBe(SERVER_ERROR_DETAIL);
    // A short plain-text reason from the server is still shown as is.
    expect(errorDetailFromBody(409, 'Analysis already running')).toBe('Analysis already running');
  });
});

describe('apiFetch', () => {
  it('sends JSON and parses the response', async () => {
    const project = makeProject({ name: 'New' });
    const api = mockApi({
      'POST /api/projects': ({ body }) => ({
        status: 201,
        body: { ...project, ...(body as object) },
      }),
    });
    const result = await createProject({ name: 'Created' });
    expect(result.name).toBe('Created');
    expect(api.calls[0]?.body).toEqual({ name: 'Created' });
    const init = api.fetch.mock.calls[0]?.[1];
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('application/json');
  });

  it('resolves undefined for 204', async () => {
    mockApi({ 'DELETE /api/pipes/:id': { status: 204 } });
    await expect(deletePipe('abc')).resolves.toBeUndefined();
  });

  it('encodes path segments', async () => {
    const api = mockApi({ 'PATCH /api/pipes/:id': ({ params }) => ({ id: params.id }) });
    await updatePipe('a/b', { system: 'CW' });
    expect(api.calls[0]?.path).toBe('/api/pipes/a%2Fb');
  });

  it('passes query options through', async () => {
    const api = mockApi({
      'GET /api/projects/:pid/takeoff': { lines: [] },
      'GET /api/projects/:pid/jobs': [],
    });
    await getTakeoff('p1', { includeExisting: true, sheetIds: ['s2', 's1'] });
    await listJobs('p1', { active: true });
    expect(api.calls[0]?.query.get('include_existing')).toBe('true');
    expect(api.calls[0]?.query.get('sheet_ids')).toBe('s2,s1');
    expect(api.calls[1]?.query.get('active')).toBe('true');
  });

  it('throws ApiError with the server detail', async () => {
    mockApi({ 'GET /api/sheets/:id': { status: 404, body: { detail: 'Sheet not found' } } });
    const error = await getSheet('missing').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      detail: 'Sheet not found',
      isNotFound: true,
      isClientError: true,
    });
  });

  it('maps network failures to status 0', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    const error = await apiFetch('/health').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).isNetworkError).toBe(true);
  });

  it('re-throws aborts untouched', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('aborted', 'AbortError')));
    await expect(apiFetch('/health')).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('parses a sheet detail', async () => {
    const detail = makeSheetDetail();
    mockApi({ 'GET /api/sheets/:id': detail });
    await expect(getSheet('sheet')).resolves.toEqual(detail);
  });
});

describe('per-account quota (429)', () => {
  const tooMany = (retryAfter: string) =>
    new Response(
      JSON.stringify({
        detail: 'Too many requests from your account. Wait 2 seconds and try again.',
      }),
      {
        status: 429,
        headers: { 'content-type': 'application/json', 'retry-after': retryAfter },
      },
    );
  const ok = (body: unknown) =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('reads Retry-After in seconds or as a date', () => {
    expect(retryAfterSeconds('7')).toBe(7);
    expect(retryAfterSeconds(null)).toBeNull();
    expect(retryAfterSeconds('soon')).toBeNull();
    const now = Date.parse('2026-10-26T12:00:00Z');
    expect(retryAfterSeconds('Mon, 26 Oct 2026 12:00:30 GMT', now)).toBe(30);
  });

  it('waits Retry-After and retries a change, so a bulk undo finishes', async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(tooMany('2'))
      .mockResolvedValueOnce(ok({ id: 'p1', existing: false }));
    vi.stubGlobal('fetch', fetchMock);
    let settled = false;
    const result = updatePipe('p1', { existing: false }).then((value) => {
      settled = true;
      return value;
    });
    await vi.advanceTimersByTimeAsync(1500);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(settled).toBe(false); // still waiting out Retry-After
    await vi.advanceTimersByTimeAsync(1000);
    await expect(result).resolves.toEqual({ id: 'p1', existing: false });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(init.method).toBe('PATCH');
    expect(init.body).toBe(JSON.stringify({ existing: false }));
  });

  it('gives up after a few tries and shows the server message', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(tooMany('1')));
    vi.stubGlobal('fetch', fetchMock);
    const result = createProject({ name: 'Job' }).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(10_000);
    const error = (await result) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(429);
    expect(error.detail).toMatch(/Too many requests from your account/);
    expect(fetchMock).toHaveBeenCalledTimes(RATE_LIMIT_MAX_RETRIES + 1);
  });

  it('does not wait out long limits or retry reads', async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(tooMany('3600')));
    vi.stubGlobal('fetch', fetchMock);
    await expect(createProject({ name: 'Job' })).rejects.toMatchObject({ status: 429 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fetchMock.mockClear();
    fetchMock.mockImplementation(() => Promise.resolve(tooMany('1')));
    await expect(listJobs('p1')).rejects.toMatchObject({ status: 429 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('stops waiting when the request is aborted', async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(() => Promise.resolve(tooMany('30'))),
    );
    const controller = new AbortController();
    const result = apiFetch('/projects', {
      method: 'POST',
      body: {},
      signal: controller.signal,
    }).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();
    expect(await result).toMatchObject({ name: 'AbortError' });
  });
});

describe('downloads', () => {
  it('reads filenames from Content-Disposition', () => {
    expect(filenameFromContentDisposition('attachment; filename="takeoff.xlsx"')).toBe(
      'takeoff.xlsx',
    );
    expect(
      filenameFromContentDisposition("attachment; filename*=UTF-8''Redwood%20takeoff.csv"),
    ).toBe('Redwood takeoff.csv');
    expect(filenameFromContentDisposition('attachment; filename=plain.pdf')).toBe('plain.pdf');
    expect(filenameFromContentDisposition(null)).toBeNull();
  });

  it('downloads an export with the server filename', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('a,b\n1,2', {
          status: 200,
          headers: {
            'content-disposition': 'attachment; filename="Redwood.csv"',
            'content-type': 'text/csv',
          },
        }),
      ),
    );
    await expect(downloadExport('p1', 'csv')).resolves.toBe('Redwood.csv');
    expect(click).toHaveBeenCalled();
    expect(createObjectURL).toHaveBeenCalled();
  });

  it('surfaces export failures as ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'No sheets included' }), {
          status: 400,
          headers: { 'content-type': 'application/json' },
        }),
      ),
    );
    await expect(downloadExport('p1', 'xlsx')).rejects.toMatchObject({
      status: 400,
      detail: 'No sheets included',
    });
  });
});

describe('uploadDocument', () => {
  class FakeXHR {
    static last: FakeXHR | null = null;
    status = 0;
    statusText = '';
    responseText = '';
    method = '';
    url = '';
    headers: Record<string, string> = {};
    body: unknown = null;
    upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    constructor() {
      FakeXHR.last = this;
    }
    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }
    setRequestHeader(name: string, value: string) {
      this.headers[name] = value;
    }
    getResponseHeader() {
      return 'application/json';
    }
    send(body: unknown) {
      this.body = body;
    }
    abort() {
      this.onabort?.();
    }
    respond(status: number, body: unknown) {
      this.status = status;
      this.responseText = JSON.stringify(body);
      this.onload?.();
    }
  }

  it('posts multipart form data and reports progress', async () => {
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const progress = vi.fn();
    const file = new File(['%PDF-1.7'], 'set.pdf', { type: 'application/pdf' });
    const promise = uploadDocument('p1', file, progress);
    const xhr = FakeXHR.last!;
    expect(xhr.method).toBe('POST');
    expect(xhr.url).toBe('/api/projects/p1/documents');
    expect((xhr.body as FormData).get('file')).toBeInstanceOf(File);
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 } as ProgressEvent);
    expect(progress).toHaveBeenLastCalledWith(0.5);
    xhr.respond(201, { document: { id: 'd1' }, job: { id: 'j1' } });
    await expect(promise).resolves.toMatchObject({ document: { id: 'd1' }, job: { id: 'j1' } });
    expect(progress).toHaveBeenLastCalledWith(1);
  });

  it('rejects with ApiError on server errors', async () => {
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const promise = uploadDocument('p1', new File(['x'], 'x.pdf'));
    FakeXHR.last!.respond(400, { detail: 'File is not a PDF' });
    await expect(promise).rejects.toMatchObject({ status: 400, detail: 'File is not a PDF' });
  });

  it('can be cancelled', async () => {
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const controller = new AbortController();
    const promise = uploadDocument('p1', new File(['x'], 'x.pdf'), { signal: controller.signal });
    controller.abort();
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('reports a refused duplicate, and can upload it anyway', async () => {
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const detail =
      'This file is already in the project as set.pdf (uploaded Oct 21, 2026). Uploading it again would count every sheet twice.';
    const refused = uploadDocument('p1', new File(['x'], 'set.pdf'));
    FakeXHR.last!.respond(409, { detail });
    const error: unknown = await refused.catch((e: unknown) => e);
    expect(isDuplicateUpload(error)).toBe(true);
    expect(error).toMatchObject({ status: 409, detail });
    expect(isDuplicateUpload(new ApiError(400, 'File is not a PDF'))).toBe(false);

    void uploadDocument('p1', new File(['x'], 'set.pdf'), { allowDuplicate: true });
    expect(FakeXHR.last!.url).toBe('/api/projects/p1/documents?allow_duplicate=true');
  });

  it('turns a 401 into the sign-in state', async () => {
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
    const promise = uploadDocument('p1', new File(['x'], 'x.pdf'));
    FakeXHR.last!.respond(401, { detail: 'Sign in required' });
    await expect(promise).rejects.toMatchObject({ status: 401, detail: SIGN_IN_DETAIL });
    expect(isSignInRequired()).toBe(true);
  });
});

describe('sign-in required', () => {
  it('reports a 401 from any request with a plain instruction', async () => {
    mockApi({ 'GET /api/projects': { status: 401, body: { detail: 'Sign in required' } } });
    expect(isSignInRequired()).toBe(false);
    const error: unknown = await apiFetch('/projects').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).isUnauthorized).toBe(true);
    expect((error as ApiError).detail).toBe(SIGN_IN_DETAIL);
    expect(isSignInRequired()).toBe(true);
  });

  it('does not treat other errors as a sign-in problem', async () => {
    mockApi({ 'GET /api/projects': { status: 403, body: { detail: 'Host not allowed' } } });
    await expect(apiFetch('/projects')).rejects.toMatchObject({ status: 403 });
    expect(isSignInRequired()).toBe(false);
  });
});

describe('reanalyzeDocument', () => {
  it('posts to the document and returns its job', async () => {
    const api = mockApi({
      'POST /api/documents/:id/reanalyze': { status: 202, body: { id: 'j1', status: 'queued' } },
    });
    await expect(reanalyzeDocument('d 1')).resolves.toMatchObject({ id: 'j1' });
    expect(api.calls[0]?.path).toBe('/api/documents/d%201/reanalyze');
  });

  it('passes the reason it was refused', async () => {
    mockApi({
      'POST /api/documents/:id/reanalyze': {
        status: 404,
        body: { detail: 'The uploaded file is missing. Delete it and upload it again.' },
      },
    });
    await expect(reanalyzeDocument('d1')).rejects.toMatchObject({
      status: 404,
      detail: 'The uploaded file is missing. Delete it and upload it again.',
    });
  });
});
