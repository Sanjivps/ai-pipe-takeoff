/**
 * Data access for the change history and the takeoff approval.
 *
 * Query keys: the project feed lives under the project prefix (`['project', id, 'history',
 * …]`) and a sheet's history under the sheet prefix (`['sheet', id, 'history', …]`), so the
 * existing invalidations (a finished analysis job, a refreshed sheet) refresh them too.
 * `useHistoryAutoRefresh` also refreshes every history list after any successful edit.
 */
import {
  skipToken,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query';
import { useEffect } from 'react';

import { apiFetch } from '@/api/client';
import { queryKeys } from '@/api/hooks';

import type {
  ApproveRequest,
  ApproveResult,
  AuditEventOut,
  HistoryFilters,
  HistoryPerson,
} from './types';

export const HISTORY_PAGE = 50;

const enc = encodeURIComponent;

// ------------------------------------------------------------------ client

export function getProjectHistory(
  projectId: string,
  filters: HistoryFilters = {},
  page: { limit?: number; before?: number | null } = {},
  signal?: AbortSignal,
) {
  return apiFetch<AuditEventOut[]>(`/projects/${enc(projectId)}/history`, {
    query: {
      sheet_id: filters.sheetId ?? undefined,
      entity_id: filters.entityId ?? undefined,
      entity_type: filters.entityType ?? undefined,
      actor: filters.actor ?? undefined,
      limit: page.limit ?? HISTORY_PAGE,
      before: page.before ?? undefined,
    },
    signal,
  });
}

export function getSheetHistory(
  sheetId: string,
  entityId: string | null,
  page: { limit?: number; before?: number | null } = {},
  signal?: AbortSignal,
) {
  return apiFetch<AuditEventOut[]>(`/sheets/${enc(sheetId)}/history`, {
    query: {
      entity_id: entityId ?? undefined,
      limit: page.limit ?? HISTORY_PAGE,
      before: page.before ?? undefined,
    },
    signal,
  });
}

export const getHistoryPeople = (projectId: string, signal?: AbortSignal) =>
  apiFetch<HistoryPerson[]>(`/projects/${enc(projectId)}/history/people`, { signal });

export const approveTakeoff = (projectId: string, body: ApproveRequest) =>
  apiFetch<ApproveResult>(`/projects/${enc(projectId)}/approve`, { method: 'POST', body });

export const withdrawApproval = (projectId: string) =>
  apiFetch<void>(`/projects/${enc(projectId)}/approve`, { method: 'DELETE' });

// ------------------------------------------------------------------ keys

export const historyKeys = {
  project: (projectId: string, filters: HistoryFilters = {}) =>
    [
      ...queryKeys.project(projectId),
      'history',
      {
        sheetId: filters.sheetId ?? null,
        entityId: filters.entityId ?? null,
        entityType: filters.entityType ?? null,
        actor: filters.actor ?? null,
      },
    ] as const,
  people: (projectId: string) => [...queryKeys.project(projectId), 'history-people'] as const,
  sheet: (sheetId: string, entityId: string | null) =>
    [...queryKeys.sheetDetail(sheetId), 'history', entityId] as const,
};

/** True for any history query key (project feed, people, sheet / item history). */
export function isHistoryKey(key: readonly unknown[]): boolean {
  return key.includes('history') || key.includes('history-people');
}

export function invalidateHistory(qc: QueryClient): void {
  void qc.invalidateQueries({ predicate: (q) => isHistoryKey(q.queryKey) });
}

// ------------------------------------------------------------------ hooks

type Page = AuditEventOut[];

function nextBefore(last: Page, pageSize: number): number | undefined {
  if (last.length < pageSize) return undefined;
  return last[last.length - 1]?.id;
}

/** The project's activity feed, newest first; `fetchNextPage` loads older entries. */
export function useProjectHistory(projectId: string | undefined, filters: HistoryFilters = {}) {
  return useInfiniteQuery<
    Page,
    Error,
    InfiniteData<Page, number | null>,
    readonly unknown[],
    number | null
  >({
    queryKey: historyKeys.project(projectId ?? '', filters),
    queryFn: projectId
      ? ({ pageParam, signal }) =>
          getProjectHistory(projectId, filters, { before: pageParam }, signal)
      : skipToken,
    initialPageParam: null,
    getNextPageParam: (last) => nextBefore(last, HISTORY_PAGE),
  });
}

/** A sheet's history (everything on it), or one item's when `entityId` is given. */
export function useSheetHistory(
  sheetId: string | undefined,
  entityId: string | null = null,
  pageSize = 20,
) {
  return useInfiniteQuery<
    Page,
    Error,
    InfiniteData<Page, number | null>,
    readonly unknown[],
    number | null
  >({
    queryKey: [...historyKeys.sheet(sheetId ?? '', entityId), pageSize],
    queryFn: sheetId
      ? ({ pageParam, signal }) =>
          getSheetHistory(sheetId, entityId, { before: pageParam, limit: pageSize }, signal)
      : skipToken,
    initialPageParam: null,
    getNextPageParam: (last) => nextBefore(last, pageSize),
  });
}

export function useHistoryPeople(projectId: string | undefined) {
  return useQuery({
    queryKey: historyKeys.people(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => getHistoryPeople(projectId, signal) : skipToken,
  });
}

/**
 * Refresh the history lists whenever an edit succeeds anywhere in the app (item edits,
 * sheet flags, scale, settings ... all go through mutations).
 */
export function useHistoryAutoRefresh(): void {
  const qc = useQueryClient();
  useEffect(() => {
    const cache = qc.getMutationCache();
    let timer = 0;
    const unsubscribe = cache.subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'success') return;
      // Several edits in a row (undo, bulk) refresh once.
      window.clearTimeout(timer);
      timer = window.setTimeout(() => invalidateHistory(qc), 150);
    });
    return () => {
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [qc]);
}

function invalidateApproval(qc: QueryClient, projectId: string) {
  void qc.invalidateQueries({ queryKey: queryKeys.project(projectId) });
  void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
}

export function useApproveTakeoff(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ApproveRequest) => approveTakeoff(projectId, body),
    // Shown in the approval dialog itself (it stays open to retry).
    meta: { errorMessage: 'Couldn’t approve the takeoff', silent: true },
    onSuccess: () => invalidateApproval(qc, projectId),
  });
}

export function useWithdrawApproval(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => withdrawApproval(projectId),
    meta: { errorMessage: 'Couldn’t withdraw the approval', silent: true },
    onSuccess: () => invalidateApproval(qc, projectId),
  });
}
