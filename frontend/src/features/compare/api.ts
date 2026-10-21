/**
 * Compare-feature API: manual takeoffs uploaded for validation ("benchmarks"), the comparison
 * with the project takeoff, and its exports. Query keys sit under `['project', projectId]` so
 * a project-wide invalidation refreshes them too; the comparison is recomputed by the server
 * from the current takeoff, so it is refetched whenever the tab is shown again.
 */
import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';

import { reportSignInRequired } from '@/api/auth';
import {
  apiFetch,
  ApiError,
  apiUrl,
  downloadFile,
  errorDetailFromBody,
  SIGN_IN_DETAIL,
} from '@/api/client';
import { errorMessage, isAbortError } from '@/api/queryClient';
import { toast } from '@/components/ui';

import type { BenchmarkDetail, BenchmarkOut, BenchmarkUpdate, Comparison } from './types';

const enc = encodeURIComponent;
const NETWORK_DETAIL = 'Can’t reach the server. Check that the backend is running.';

/** Spreadsheet types the server reads. */
export const ACCEPT = '.xlsx,.xlsm,.csv,.tsv,.txt';
export const MAX_MANUAL_TAKEOFF_BYTES = 20 * 1024 * 1024;

export const compareKeys = {
  all: (projectId: string) => ['project', projectId, 'benchmarks'] as const,
  list: (projectId: string) => ['project', projectId, 'benchmarks', 'list'] as const,
  detail: (projectId: string, id: string) =>
    ['project', projectId, 'benchmarks', id, 'detail'] as const,
  comparison: (projectId: string, id: string) =>
    ['project', projectId, 'benchmarks', id, 'comparison'] as const,
  report: (projectId: string, id: string) =>
    ['project', projectId, 'benchmarks', id, 'report'] as const,
};

// ------------------------------------------------------------------ requests

export const listBenchmarks = (projectId: string, signal?: AbortSignal) =>
  apiFetch<BenchmarkOut[]>(`/projects/${enc(projectId)}/benchmarks`, { signal });

export const getBenchmark = (id: string, signal?: AbortSignal) =>
  apiFetch<BenchmarkDetail>(`/benchmarks/${enc(id)}`, { signal });

export const updateBenchmark = (id: string, body: BenchmarkUpdate) =>
  apiFetch<BenchmarkDetail>(`/benchmarks/${enc(id)}`, { method: 'PATCH', body });

export const deleteBenchmark = (id: string) =>
  apiFetch<void>(`/benchmarks/${enc(id)}`, { method: 'DELETE' });

export const getComparison = (id: string, signal?: AbortSignal) =>
  apiFetch<Comparison>(`/benchmarks/${enc(id)}/comparison`, { signal });

export type ReportFormat = 'html' | 'md';

export const comparisonXlsxUrl = (id: string) => apiUrl(`/benchmarks/${enc(id)}/comparison.xlsx`);
export const reportUrl = (id: string, format: ReportFormat = 'html', download = false) =>
  apiUrl(`/benchmarks/${enc(id)}/report`, {
    format: format === 'html' ? undefined : format,
    download: download ? true : undefined,
  });
export const benchmarkFileUrl = (id: string) => apiUrl(`/benchmarks/${enc(id)}/file`);

async function readFailure(response: Response): Promise<ApiError> {
  const text = await response.text();
  let body: unknown = text;
  try {
    body = text ? (JSON.parse(text) as unknown) : undefined;
  } catch {
    /* plain text */
  }
  if (response.status === 401) {
    reportSignInRequired();
    return new ApiError(401, SIGN_IN_DETAIL, body);
  }
  return new ApiError(
    response.status,
    errorDetailFromBody(response.status, body, response.statusText),
    body,
  );
}

async function send(url: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError(0, NETWORK_DETAIL, error);
  }
}

/** Upload a manual takeoff (multipart `file`). Resolves with how it was read. */
export async function uploadBenchmark(
  projectId: string,
  file: File,
  signal?: AbortSignal,
): Promise<BenchmarkDetail> {
  const form = new FormData();
  form.append('file', file, file.name);
  const response = await send(apiUrl(`/projects/${enc(projectId)}/benchmarks`), {
    method: 'POST',
    body: form,
    headers: { Accept: 'application/json' },
    signal,
  });
  if (!response.ok) throw await readFailure(response);
  return (await response.json()) as BenchmarkDetail;
}

/** The feasibility report as a standalone HTML page (shown in a sandboxed frame). */
export async function getReportHtml(id: string, signal?: AbortSignal): Promise<string> {
  const response = await send(reportUrl(id), { signal, headers: { Accept: 'text/html' } });
  if (!response.ok) throw await readFailure(response);
  return response.text();
}

// ------------------------------------------------------------------ queries

export function useBenchmarks(projectId: string | undefined) {
  return useQuery({
    queryKey: compareKeys.list(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => listBenchmarks(projectId, signal) : skipToken,
  });
}

export function useBenchmark(projectId: string, id: string | undefined) {
  return useQuery({
    queryKey: compareKeys.detail(projectId, id ?? ''),
    queryFn: id ? ({ signal }) => getBenchmark(id, signal) : skipToken,
  });
}

export function useComparison(projectId: string, id: string | undefined) {
  return useQuery({
    queryKey: compareKeys.comparison(projectId, id ?? ''),
    queryFn: id ? ({ signal }) => getComparison(id, signal) : skipToken,
    // Keep the table on screen while a tolerance change recomputes it (same manual takeoff only).
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[3] === id ? previous : undefined,
    staleTime: 5_000,
  });
}

export function useReportHtml(projectId: string, id: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: compareKeys.report(projectId, id ?? ''),
    queryFn: id && enabled ? ({ signal }) => getReportHtml(id, signal) : skipToken,
    staleTime: 5_000,
  });
}

// ------------------------------------------------------------------ mutations

export function useUploadBenchmark(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => uploadBenchmark(projectId, file),
    meta: { errorMessage: 'Couldn’t read the manual takeoff' },
    onSuccess: (detail) => {
      qc.setQueryData(compareKeys.detail(projectId, detail.id), detail);
      qc.setQueryData<BenchmarkOut[]>(compareKeys.list(projectId), (old) =>
        old ? [detail, ...old.filter((b) => b.id !== detail.id)] : old,
      );
      void qc.invalidateQueries({ queryKey: compareKeys.list(projectId) });
    },
  });
}

export function useUpdateBenchmark(projectId: string, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: BenchmarkUpdate) => updateBenchmark(id, body),
    meta: { errorMessage: 'Couldn’t save the change' },
    onSuccess: (detail) => {
      qc.setQueryData(compareKeys.detail(projectId, id), detail);
      qc.setQueryData<BenchmarkOut[]>(compareKeys.list(projectId), (old) =>
        old?.map((b) => (b.id === id ? { ...b, ...detail } : b)),
      );
      void qc.invalidateQueries({ queryKey: compareKeys.comparison(projectId, id) });
      void qc.invalidateQueries({ queryKey: compareKeys.report(projectId, id) });
    },
  });
}

export function useDeleteBenchmark(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteBenchmark(id),
    meta: { errorMessage: 'Couldn’t delete the manual takeoff' },
    onSuccess: (_void, id) => {
      qc.setQueryData<BenchmarkOut[]>(compareKeys.list(projectId), (old) =>
        old?.filter((b) => b.id !== id),
      );
      qc.removeQueries({ queryKey: ['project', projectId, 'benchmarks', id] });
      void qc.invalidateQueries({ queryKey: compareKeys.list(projectId) });
    },
  });
}

// ------------------------------------------------------------------ downloads

export type CompareDownload = 'xlsx' | 'html' | 'md' | 'source';

export const DOWNLOAD_LABELS: Record<CompareDownload, string> = {
  xlsx: 'comparison workbook',
  html: 'feasibility report',
  md: 'feasibility report (Markdown)',
  source: 'uploaded file',
};

function downloadUrl(id: string, kind: CompareDownload): [string, string] {
  switch (kind) {
    case 'xlsx':
      return [comparisonXlsxUrl(id), 'comparison.xlsx'];
    case 'html':
      return [reportUrl(id, 'html', true), 'feasibility-report.html'];
    case 'md':
      return [reportUrl(id, 'md', true), 'feasibility-report.md'];
    case 'source':
      return [benchmarkFileUrl(id), 'manual-takeoff'];
  }
}

/** Download one of the comparison's files; one at a time, with a toast either way. */
export function useCompareDownload(id: string | undefined) {
  const [pending, setPending] = useState<CompareDownload | null>(null);
  const run = useCallback(
    async (kind: CompareDownload) => {
      if (!id || pending) return;
      setPending(kind);
      try {
        const [url, fallback] = downloadUrl(id, kind);
        const filename = await downloadFile(url, fallback);
        toast.success('Download ready', filename);
      } catch (error) {
        if (!isAbortError(error)) {
          toast.error(`Couldn’t download the ${DOWNLOAD_LABELS[kind]}`, errorMessage(error));
        }
      } finally {
        setPending(null);
      }
    },
    [id, pending],
  );
  return { pending, run };
}
