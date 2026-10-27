/**
 * Typed HTTP client for every endpoint in `docs/API.md`.
 *
 * - All calls go through `apiFetch`, which sends/parses JSON and turns non-2xx responses
 *   (and network failures) into an `ApiError(status, detail)`.
 * - Uploads use XHR so callers get upload progress (`uploadDocument`).
 * - Exports are plain GETs: use `exportUrl` for a link, or `downloadExport` to fetch the file
 *   with error handling and save it with the server-provided filename.
 *
 * Components should normally use the TanStack Query hooks in `./hooks` instead of calling
 * these directly.
 */
import type {
  ApiErrorBody,
  BulkItems,
  DocumentOut,
  FindSimilarRequest,
  FindSimilarResult,
  FittingCreate,
  FittingOut,
  FittingUpdate,
  FixtureCreate,
  FixtureOut,
  FixtureUpdate,
  Health,
  ItemsRestore,
  JobOut,
  Meta,
  PipeCreate,
  PipeOut,
  PipeUpdate,
  ProjectCreate,
  ProjectOut,
  ProjectSettings,
  ProjectUpdate,
  ReanalyzeRequest,
  ScaleRestore,
  ScaleSet,
  SheetDetail,
  SheetOut,
  SheetUpdate,
  Takeoff,
  TakeoffQuery,
  UploadResult,
  ValidationErrorItem,
} from './types';
import { reportSignInRequired } from './auth';

/** API root. Same-origin `/api` by default (Vite proxies it in dev). */
export const API_BASE: string = import.meta.env.VITE_API_BASE ?? '/api';

// ------------------------------------------------------------------ errors

/**
 * Error thrown for any failed API call.
 * `status` is the HTTP status, or 0 when the server could not be reached.
 * `detail` is a human-readable message suitable for showing in the UI.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly body: unknown;

  constructor(status: number, detail: string, body?: unknown) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.body = body;
  }

  /** True for "server unreachable" failures (no HTTP response at all). */
  get isNetworkError(): boolean {
    return this.status === 0;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  /** 401: the install is password protected and this browser isn't signed in. */
  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  /** 409: the request clashes with the current state (busy, duplicate upload, ...). */
  get isConflict(): boolean {
    return this.status === 409;
  }

  /** 4xx: the request itself was wrong; retrying will not help. */
  get isClientError(): boolean {
    return this.status >= 400 && this.status < 500;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

/** The one message for "the request never reached the server" (status 0), app-wide. */
export const NETWORK_ERROR_DETAIL =
  'Can’t reach the server. Check your connection, then try again.';

/** 5xx with nothing useful in the body. */
export const SERVER_ERROR_DETAIL = 'Something went wrong on the server. Try again in a moment.';

/** 502 / 503 / 504 from the proxy in front of the app: the app is down or restarting. */
export const SERVER_UNAVAILABLE_DETAIL =
  'The server isn’t answering (it may be restarting). Try again in a moment.';

/** The statuses the proxy (Caddy) answers while the app is stopped or restarting. */
const GATEWAY_STATUSES = new Set([502, 503, 504]);

// ------------------------------------------------------------------ server unreachable

/**
 * Listeners told when a request could not reach the app (no connection, or 502-504 from the
 * proxy): the app re-checks the server's health at once instead of at its next poll, so the
 * "Server offline" banner shows right away (`app/AppProviders`).
 */
const unreachableListeners = new Set<() => void>();

export function onServerUnreachable(listener: () => void): () => void {
  unreachableListeners.add(listener);
  return () => unreachableListeners.delete(listener);
}

function reportUnreachable(path: string): void {
  if (path === '/health') return; // the health check itself: its own failure is the signal
  for (const listener of unreachableListeners) listener();
}

/** Shown for any 401: the browser asks for the password again on reload. */
export const SIGN_IN_DETAIL =
  'Sign-in required. Reload the page and enter the team password when your browser asks.';

/**
 * The `ApiError` for a failed response. A 401 also flips the app into its "sign-in required"
 * state (see `./auth`).
 */
function responseError(status: number, body: unknown, statusText: string): ApiError {
  if (status === 401) {
    reportSignInRequired();
    return new ApiError(401, SIGN_IN_DETAIL, body);
  }
  return new ApiError(status, errorDetailFromBody(status, body, statusText), body);
}

function isValidationItem(value: unknown): value is ValidationErrorItem {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as ValidationErrorItem).msg === 'string'
  );
}

/**
 * Turn a FastAPI error body into one readable sentence. Never shows a status code or an HTML
 * error page: the status is in "Copy error details" for support (DESIGN_SYSTEM.md §7).
 */
export function errorDetailFromBody(status: number, body: unknown, _statusText = ''): string {
  const detail = (body as ApiErrorBody | null | undefined)?.detail;
  // A bare "Internal Server Error" (in JSON or plain text) says nothing: use the one wording.
  const generic = (text: string) =>
    status >= 500 && /^internal server error\.?$/i.test(text.trim());
  if (typeof detail === 'string' && detail.trim())
    return generic(detail) ? SERVER_ERROR_DETAIL : detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => {
        if (!isValidationItem(item)) return String(item);
        const field = item.loc.filter((part) => part !== 'body').join('.');
        return field ? `${field}: ${item.msg}` : item.msg;
      })
      .join('; ');
  }
  // The proxy's own pages ("Bad Gateway", an HTML page, nothing): the app isn't answering.
  const gateway = GATEWAY_STATUSES.has(status);
  if (typeof body === 'string') {
    const text = body.trim();
    const markup = /^</.test(text);
    const proxyWords = /^(bad gateway|service unavailable|gateway time-?out)\.?$/i.test(text);
    if (text && text.length < 300 && !markup && !generic(text) && !(gateway && proxyWords))
      return text;
  }
  if (status === 413) return 'This file is too large. Upload a smaller copy.';
  if (status === 404) return 'This no longer exists. Reload the page to see the latest.';
  if (gateway) return SERVER_UNAVAILABLE_DETAIL;
  if (status >= 500) return SERVER_ERROR_DETAIL;
  return 'Couldn’t complete that. Try again.';
}

function parseBody(text: string, contentType: string | null): unknown {
  if (!text) return undefined;
  if (contentType?.includes('json') || /^[[{]/.test(text.trimStart())) {
    try {
      return JSON.parse(text) as unknown;
    } catch {
      return text;
    }
  }
  return text;
}

// ------------------------------------------------------------------ fetch

type QueryValue = string | number | boolean | null | undefined | readonly (string | number)[];

/**
 * Build `?a=1&b=x,y` from an object. `null`/`undefined` and empty arrays are skipped;
 * arrays are comma-joined (the API's list convention, e.g. `sheet_ids=a,b`).
 */
export function buildQuery(params: Record<string, QueryValue> | undefined): string {
  if (!params) return '';
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue;
    if (Array.isArray(value)) {
      if (value.length === 0) continue;
      search.set(key, value.join(','));
    } else {
      search.set(key, String(value));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : '';
}

/** Join API_BASE with a path (path must start with '/'). */
export function apiUrl(path: string, query?: Record<string, QueryValue>): string {
  return `${API_BASE}${path}${buildQuery(query)}`;
}

/**
 * Resolve a URL returned by the API (e.g. `SheetOut.image_url`) for use in `<img src>`.
 * Absolute URLs and URLs already under API_BASE are returned unchanged; other root-relative
 * paths are assumed to be relative to the API root.
 */
export function resolveApiUrl(url: string): string {
  if (/^(https?:|data:|blob:)/.test(url)) return url;
  if (url.startsWith(`${API_BASE}/`) || url === API_BASE) return url;
  if (url.startsWith('/')) return `${API_BASE}${url}`;
  return `${API_BASE}/${url}`;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /** Serialized as JSON. */
  body?: unknown;
  query?: Record<string, QueryValue>;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

/**
 * A change answered 429 (the account's per-minute quota, `API_WRITES_PER_MINUTE`) is retried
 * after the server's `Retry-After`, so a burst such as undoing a bulk edit of a whole sheet
 * (one PATCH per item) slows down instead of stopping half-way. The server refuses a request
 * over the quota before running it, so a retry never applies a change twice. A wait longer than
 * `RATE_LIMIT_MAX_WAIT_S` (the daily upload quota, say) is not waited out: the error is shown.
 */
export const RATE_LIMIT_MAX_WAIT_S = 60;
export const RATE_LIMIT_MAX_RETRIES = 3;

/** Seconds from a `Retry-After` header (seconds or an HTTP date); null when missing or bad. */
export function retryAfterSeconds(value: string | null, now: number = Date.now()): number | null {
  if (!value) return null;
  const text = value.trim();
  if (/^\d+$/.test(text)) return Number(text);
  const at = Date.parse(text);
  return Number.isNaN(at) ? null : Math.max(0, Math.ceil((at - now) / 1000));
}

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('aborted', 'AbortError'));
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('aborted', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Low-level JSON request against the API. Resolves with the parsed body (`undefined` for
 * 204/empty responses) and rejects with `ApiError`. Aborts propagate as `AbortError`.
 * Changes (POST/PUT/PATCH/DELETE) answered 429 wait `Retry-After` and try again (see above).
 */
export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, signal, headers } = options;
  const init: RequestInit = {
    method,
    signal,
    headers: {
      Accept: 'application/json',
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  };

  for (let attempt = 0; ; attempt += 1) {
    let response: Response;
    try {
      response = await fetch(apiUrl(path, query), init);
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      reportUnreachable(path);
      throw new ApiError(0, NETWORK_ERROR_DETAIL, error);
    }
    if (GATEWAY_STATUSES.has(response.status)) reportUnreachable(path);

    const text = response.status === 204 ? '' : await response.text();
    const parsed = parseBody(text, response.headers.get('content-type'));
    if (response.status === 429 && method !== 'GET' && attempt < RATE_LIMIT_MAX_RETRIES) {
      const seconds = retryAfterSeconds(response.headers.get('retry-after')) ?? 1;
      if (seconds <= RATE_LIMIT_MAX_WAIT_S) {
        // A little spread so parallel requests don't all return in the same instant.
        await wait(Math.max(1, seconds) * 1000 + Math.floor(Math.random() * 250), signal);
        continue;
      }
    }
    if (!response.ok) throw responseError(response.status, parsed, response.statusText);
    return parsed as T;
  }
}

const enc = encodeURIComponent;

// ------------------------------------------------------------------ meta

export const getHealth = (signal?: AbortSignal) => apiFetch<Health>('/health', { signal });
export const getMeta = (signal?: AbortSignal) => apiFetch<Meta>('/meta', { signal });

// ------------------------------------------------------------------ projects & settings

export const listProjects = (signal?: AbortSignal) =>
  apiFetch<ProjectOut[]>('/projects', { signal });

export const createProject = (body: ProjectCreate) =>
  apiFetch<ProjectOut>('/projects', { method: 'POST', body });

export const getProject = (projectId: string, signal?: AbortSignal) =>
  apiFetch<ProjectOut>(`/projects/${enc(projectId)}`, { signal });

export const updateProject = (projectId: string, body: ProjectUpdate) =>
  apiFetch<ProjectOut>(`/projects/${enc(projectId)}`, { method: 'PATCH', body });

export const deleteProject = (projectId: string) =>
  apiFetch<void>(`/projects/${enc(projectId)}`, { method: 'DELETE' });

export const getProjectSettings = (projectId: string, signal?: AbortSignal) =>
  apiFetch<ProjectSettings>(`/projects/${enc(projectId)}/settings`, { signal });

/** Replaces the whole settings object — send a complete `ProjectSettings`. */
export const updateProjectSettings = (projectId: string, body: ProjectSettings) =>
  apiFetch<ProjectSettings>(`/projects/${enc(projectId)}/settings`, { method: 'PUT', body });

// ------------------------------------------------------------------ documents & jobs

export interface UploadOptions {
  /** Called with the uploaded fraction 0..1 (bytes sent; analysis progress comes from the job). */
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
  /**
   * Upload even when the same file is already in the project. Without it the server refuses
   * a duplicate with 409 (see `isDuplicateUpload`), because its sheets would count twice.
   */
  allowDuplicate?: boolean;
}

/**
 * Upload a PDF (multipart field `file`). Resolves with the created document and its
 * `analyze_document` job. Uses XHR for upload progress. Rejects with `ApiError` (409 when the
 * file is already in the project), or with an `AbortError` DOMException when `signal` aborts.
 */
export function uploadDocument(
  projectId: string,
  file: File,
  onProgressOrOptions?: UploadOptions['onProgress'] | UploadOptions,
): Promise<UploadResult> {
  const options: UploadOptions =
    typeof onProgressOrOptions === 'function'
      ? { onProgress: onProgressOrOptions }
      : (onProgressOrOptions ?? {});
  const { onProgress, signal, allowDuplicate } = options;

  return new Promise<UploadResult>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Upload cancelled', 'AbortError'));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open(
      'POST',
      apiUrl(`/projects/${enc(projectId)}/documents`, {
        allow_duplicate: allowDuplicate ? true : undefined,
      }),
    );
    xhr.setRequestHeader('Accept', 'application/json');

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total);
    };
    xhr.onload = () => {
      const body = parseBody(xhr.responseText, xhr.getResponseHeader('content-type'));
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(1);
        resolve(body as UploadResult);
      } else {
        reject(responseError(xhr.status, body, xhr.statusText));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, NETWORK_ERROR_DETAIL));
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
    signal?.addEventListener('abort', () => xhr.abort(), { once: true });

    const form = new FormData();
    form.append('file', file, file.name);
    xhr.send(form);
  });
}

export const listDocuments = (projectId: string, signal?: AbortSignal) =>
  apiFetch<DocumentOut[]>(`/projects/${enc(projectId)}/documents`, { signal });

/** An upload refused because the same file is already in the project (409). */
export function isDuplicateUpload(error: unknown): error is ApiError {
  return isApiError(error) && error.isConflict;
}

export const deleteDocument = (documentId: string) =>
  apiFetch<void>(`/documents/${enc(documentId)}`, { method: 'DELETE' });

/**
 * Analyze a file again from scratch (rebuilds its sheets). Only for a document whose analysis
 * failed: 409 otherwise or while a job for it runs, 404 when the uploaded file is gone.
 */
export const reanalyzeDocument = (documentId: string) =>
  apiFetch<JobOut>(`/documents/${enc(documentId)}/reanalyze`, { method: 'POST' });

/** URL of the original uploaded PDF. */
export const documentFileUrl = (documentId: string) => apiUrl(`/documents/${enc(documentId)}/file`);

export const getJob = (jobId: string, signal?: AbortSignal) =>
  apiFetch<JobOut>(`/jobs/${enc(jobId)}`, { signal });

/**
 * Stop a queued or running job (estimators and admins). It ends as failed ("<name> stopped
 * the analysis."); a stopped document analysis can be run again. 409 once it has finished.
 */
export const cancelJob = (jobId: string) =>
  apiFetch<JobOut>(`/jobs/${enc(jobId)}/cancel`, { method: 'POST' });

export const listJobs = (
  projectId: string,
  opts: { active?: boolean } = {},
  signal?: AbortSignal,
) =>
  apiFetch<JobOut[]>(`/projects/${enc(projectId)}/jobs`, {
    query: { active: opts.active },
    signal,
  });

// ------------------------------------------------------------------ sheets

export const listSheets = (projectId: string, signal?: AbortSignal) =>
  apiFetch<SheetOut[]>(`/projects/${enc(projectId)}/sheets`, { signal });

export const getSheet = (sheetId: string, signal?: AbortSignal) =>
  apiFetch<SheetDetail>(`/sheets/${enc(sheetId)}`, { signal });

export const updateSheet = (sheetId: string, body: SheetUpdate) =>
  apiFetch<SheetOut>(`/sheets/${enc(sheetId)}`, { method: 'PATCH', body });

/** Rendered page PNG (at `SheetOut.image_dpi`). Prefer `resolveApiUrl(sheet.image_url)`. */
export const sheetImageUrl = (sheetId: string) => apiUrl(`/sheets/${enc(sheetId)}/image`);

/** Thumbnail PNG. Prefer `resolveApiUrl(sheet.thumb_url)`. */
export const sheetThumbUrl = (sheetId: string) => apiUrl(`/sheets/${enc(sheetId)}/thumb`);

/** Set scale (direct, preset or two-point calibration). Pipe lengths are recomputed. */
export const setSheetScale = (sheetId: string, body: ScaleSet) =>
  apiFetch<SheetOut>(`/sheets/${enc(sheetId)}/scale`, { method: 'POST', body });

/** Undo a scale change: put back the sheet's earlier scale state exactly (source, warnings). */
export const restoreSheetScale = (sheetId: string, body: ScaleRestore) =>
  apiFetch<SheetOut>(`/sheets/${enc(sheetId)}/scale/restore`, { method: 'POST', body });

export const reanalyzeSheet = (sheetId: string, body: ReanalyzeRequest = {}) =>
  apiFetch<JobOut>(`/sheets/${enc(sheetId)}/reanalyze`, { method: 'POST', body });

// ------------------------------------------------------------------ takeoff items

export const createPipe = (sheetId: string, body: PipeCreate) =>
  apiFetch<PipeOut>(`/sheets/${enc(sheetId)}/pipes`, { method: 'POST', body });

export const updatePipe = (pipeId: string, body: PipeUpdate) =>
  apiFetch<PipeOut>(`/pipes/${enc(pipeId)}`, { method: 'PATCH', body });

export const deletePipe = (pipeId: string) =>
  apiFetch<void>(`/pipes/${enc(pipeId)}`, { method: 'DELETE' });

export const createFitting = (sheetId: string, body: FittingCreate) =>
  apiFetch<FittingOut>(`/sheets/${enc(sheetId)}/fittings`, { method: 'POST', body });

export const updateFitting = (fittingId: string, body: FittingUpdate) =>
  apiFetch<FittingOut>(`/fittings/${enc(fittingId)}`, { method: 'PATCH', body });

export const deleteFitting = (fittingId: string) =>
  apiFetch<void>(`/fittings/${enc(fittingId)}`, { method: 'DELETE' });

export const createFixture = (sheetId: string, body: FixtureCreate) =>
  apiFetch<FixtureOut>(`/sheets/${enc(sheetId)}/fixtures`, { method: 'POST', body });

export const updateFixture = (fixtureId: string, body: FixtureUpdate) =>
  apiFetch<FixtureOut>(`/fixtures/${enc(fixtureId)}`, { method: 'PATCH', body });

export const deleteFixture = (fixtureId: string) =>
  apiFetch<void>(`/fixtures/${enc(fixtureId)}`, { method: 'DELETE' });

export const bulkItems = (sheetId: string, body: BulkItems) =>
  apiFetch<SheetDetail>(`/sheets/${enc(sheetId)}/items/bulk`, { method: 'POST', body });

export const restoreItems = (sheetId: string, body: ItemsRestore) =>
  apiFetch<SheetDetail>(`/sheets/${enc(sheetId)}/items/restore`, { method: 'POST', body });

export const findSimilar = (sheetId: string, body: FindSimilarRequest) =>
  apiFetch<FindSimilarResult>(`/sheets/${enc(sheetId)}/fixtures/find-similar`, {
    method: 'POST',
    body,
  });

// ------------------------------------------------------------------ takeoff & export

function takeoffParams(opts: TakeoffQuery = {}): Record<string, QueryValue> {
  return { include_existing: opts.includeExisting, sheet_ids: opts.sheetIds };
}

export const getTakeoff = (projectId: string, opts: TakeoffQuery = {}, signal?: AbortSignal) =>
  apiFetch<Takeoff>(`/projects/${enc(projectId)}/takeoff`, {
    query: takeoffParams(opts),
    signal,
  });

export type ExportFormat = 'csv' | 'xlsx' | 'pdf';

/**
 * URL of a project export. CSV/XLSX honour `includeExisting` and `sheetIds`; the marked-up PDF
 * takes no query parameters.
 */
export function exportUrl(
  projectId: string,
  format: ExportFormat,
  opts: TakeoffQuery = {},
): string {
  const path = `/projects/${enc(projectId)}/export.${format}`;
  return format === 'pdf' ? apiUrl(path) : apiUrl(path, takeoffParams(opts));
}

/** Extract the filename from a Content-Disposition header (RFC 6266, incl. `filename*`). */
export function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) return null;
  const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''));
    } catch {
      /* fall through to the plain form */
    }
  }
  const plain = /filename\s*=\s*("?)([^";]+)\1/.exec(header);
  return plain?.[2]?.trim() ?? null;
}

/** Save a Blob to disk through a temporary object URL. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = 'noopener';
  anchor.style.display = 'none';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Give the browser a tick to start the download before revoking.
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * Fetch a file and save it. Rejects with `ApiError` on failure, so the caller can show a
 * toast instead of navigating the browser to an error page. Resolves with the saved filename.
 */
export async function downloadFile(
  url: string,
  fallbackName: string,
  signal?: AbortSignal,
): Promise<string> {
  let response: Response;
  try {
    response = await fetch(url, { signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError(0, NETWORK_ERROR_DETAIL, error);
  }
  if (!response.ok) {
    const text = await response.text();
    const body = parseBody(text, response.headers.get('content-type'));
    throw responseError(response.status, body, response.statusText);
  }
  const blob = await response.blob();
  const filename =
    filenameFromContentDisposition(response.headers.get('content-disposition')) ?? fallbackName;
  saveBlob(blob, filename);
  return filename;
}

/** Download a project export (CSV / XLSX / marked-up PDF). Resolves with the saved filename. */
export function downloadExport(
  projectId: string,
  format: ExportFormat,
  opts: TakeoffQuery = {},
  signal?: AbortSignal,
): Promise<string> {
  const fallback = format === 'pdf' ? 'takeoff-markup.pdf' : `takeoff.${format}`;
  return downloadFile(exportUrl(projectId, format, opts), fallback, signal);
}
