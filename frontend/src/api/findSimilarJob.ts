/**
 * Count-by-example across the whole project runs as a background job on the server
 * (`POST /sheets/{id}/fixtures/find-similar/jobs`, then `GET /jobs/{id}/find-similar`):
 * a big scanned set takes long enough that a single request could time out. This module
 * starts the job and polls it until it is done, reporting progress on the way, and resolves
 * with the same `FindSimilarResult` the synchronous endpoint returns. A search on one sheet
 * stays synchronous (it is quick), and so does everything against a server without the job
 * endpoint (404/405).
 */
import { ApiError, apiFetch, findSimilar } from './client';
import type { FindSimilarRequest, FindSimilarResult, JobOut } from './types';

export interface FindSimilarJobOut {
  job: JobOut;
  /** Set once the job is done. */
  result: FindSimilarResult | null;
}

export interface FindSimilarProgress {
  /** 0..1 */
  progress: number;
  message: string | null;
}

export interface RunFindSimilarOptions {
  onProgress?: (progress: FindSimilarProgress) => void;
  signal?: AbortSignal;
  /** Poll cadence (ms). */
  intervalMs?: number;
}

export const FIND_SIMILAR_POLL_MS = 1000;

const enc = encodeURIComponent;

export const startFindSimilarJob = (sheetId: string, body: FindSimilarRequest) =>
  apiFetch<JobOut>(`/sheets/${enc(sheetId)}/fixtures/find-similar/jobs`, { method: 'POST', body });

export const getFindSimilarJob = (jobId: string, signal?: AbortSignal) =>
  apiFetch<FindSimilarJobOut>(`/jobs/${enc(jobId)}/find-similar`, { signal });

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/** Count-by-example; project scope runs as a server job that is polled until done. */
export async function runFindSimilar(
  sheetId: string,
  body: FindSimilarRequest,
  { onProgress, signal, intervalMs = FIND_SIMILAR_POLL_MS }: RunFindSimilarOptions = {},
): Promise<FindSimilarResult> {
  if (body.scope !== 'project') return findSimilar(sheetId, body);

  let job: JobOut;
  try {
    job = await startFindSimilarJob(sheetId, body);
  } catch (error) {
    // An older server without the job endpoint: search synchronously as before.
    if (error instanceof ApiError && (error.status === 404 || error.status === 405)) {
      if (!/sheet not found/i.test(error.detail)) return findSimilar(sheetId, body);
    }
    throw error;
  }
  onProgress?.({ progress: job.progress, message: job.message });

  for (;;) {
    await wait(intervalMs, signal);
    const state = await getFindSimilarJob(job.id, signal);
    onProgress?.({ progress: state.job.progress, message: state.job.message });
    if (state.job.status === 'done') {
      if (state.result) return state.result;
      throw new ApiError(500, 'Couldn’t read the search result. Try the search again.');
    }
    if (state.job.status === 'error') {
      throw new ApiError(
        500,
        state.job.error ??
          state.job.message ??
          'The search stopped before it finished. Try it again.',
      );
    }
  }
}
