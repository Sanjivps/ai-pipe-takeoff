/**
 * TanStack Query hooks for the Estimator API.
 *
 * Reads: `useMeta`, `useHealth`, `useProjects`, `useProject`, `useProjectSettings`,
 * `useDocuments`, `useSheets`, `useSheetDetail`, `useJob`, `useActiveJobs`, `useTakeoff`.
 * Background work (analysis jobs) is reflected by polling every `POLL_INTERVAL_MS` while
 * anything is queued/running, and by invalidating project data when a job finishes.
 *
 * Writes: one `use<Action>` hook per endpoint. Item edits (pipes/fittings/fixtures, bulk,
 * sheet flags) update the cache optimistically and roll back on error. Pipe edits that make
 * the server re-derive the fittings on the pipe refetch the sheet once the edits settle (see
 * `refreshFittingsWhenIdle`). Every mutation sets
 * `meta.errorMessage`, and the app-wide MutationCache turns failures into a toast with that
 * title (see `queryClient.ts`), so callers don't need their own error toasts. For fully
 * custom error handling, call the `client` function directly.
 *
 * Query keys live in `./queryKeys` (re-exported here).
 */
import {
  keepPreviousData,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import { formatSize } from '@/lib/format';

import * as api from './client';
import { runFindSimilar, type FindSimilarProgress } from './findSimilarJob';
import { queryKeys } from './queryKeys';
import type {
  BulkItems,
  DocumentOut,
  FindSimilarRequest,
  FittingCreate,
  FittingOut,
  FittingUpdate,
  FixtureCreate,
  FixtureOut,
  FixtureUpdate,
  ItemsRestore,
  JobOut,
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
  TakeoffQuery,
} from './types';

export { queryKeys, normalizeTakeoffQuery } from './queryKeys';

/** Poll cadence while background analysis is in progress. */
export const POLL_INTERVAL_MS = 2000;

// ------------------------------------------------------------------ status predicates

export const isSheetBusy = (sheet: Pick<SheetOut, 'status'>): boolean =>
  sheet.status === 'pending' || sheet.status === 'analyzing';

export const isDocumentBusy = (doc: Pick<DocumentOut, 'status'>): boolean =>
  doc.status === 'queued' || doc.status === 'processing';

export const isJobActive = (job: Pick<JobOut, 'status'>): boolean =>
  job.status === 'queued' || job.status === 'running';

/**
 * Whether the sheet list should keep polling: some sheet is pending/analyzing, or a document
 * is still being processed (its sheets may not exist yet), or a job is active.
 */
export function shouldPollSheets(
  sheets: readonly SheetOut[] | undefined,
  documents?: readonly DocumentOut[],
  activeJobs?: readonly JobOut[],
): boolean {
  return (
    (sheets?.some(isSheetBusy) ?? false) ||
    (documents?.some(isDocumentBusy) ?? false) ||
    (activeJobs?.some(isJobActive) ?? false)
  );
}

// ------------------------------------------------------------------ cache helpers

/** Invalidate everything derived from a project's items: takeoff, sheet counts, stats. */
export function invalidateProjectDerived(qc: QueryClient, projectId: string): void {
  void qc.invalidateQueries({ queryKey: queryKeys.takeoffAll(projectId) });
  void qc.invalidateQueries({ queryKey: queryKeys.sheets(projectId) });
  void qc.invalidateQueries({ queryKey: queryKeys.projectDetail(projectId) });
  void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
}

/** Find the project a sheet belongs to from whatever is cached. */
export function projectIdForSheet(qc: QueryClient, sheetId: string): string | undefined {
  const detail = qc.getQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId));
  if (detail) return detail.sheet.project_id;
  for (const [, sheets] of qc.getQueriesData<SheetOut[]>({
    predicate: (q) => q.queryKey[0] === 'project' && q.queryKey[2] === 'sheets',
  })) {
    const match = sheets?.find((s) => s.id === sheetId);
    if (match) return match.project_id;
  }
  return undefined;
}

function invalidateDerivedForSheet(qc: QueryClient, sheetId: string): void {
  const projectId = projectIdForSheet(qc, sheetId);
  if (projectId) {
    invalidateProjectDerived(qc, projectId);
  } else {
    void qc.invalidateQueries({
      predicate: (q) =>
        q.queryKey[0] === 'project' && ['takeoff', 'sheets'].includes(String(q.queryKey[2])),
    });
  }
}

function updateSheetInCaches(qc: QueryClient, sheet: SheetOut): void {
  qc.setQueryData<SheetOut[]>(queryKeys.sheets(sheet.project_id), (old) =>
    old?.map((s) => (s.id === sheet.id ? sheet : s)),
  );
  qc.setQueryData<SheetDetail>(queryKeys.sheetDetail(sheet.id), (old) =>
    old ? { ...old, sheet } : old,
  );
}

/** Merge only the keys that are present (not `undefined`) in a PATCH body. */
function applyPatch<T extends object>(item: T, patch: object): T {
  const changes = Object.fromEntries<unknown>(
    Object.entries(patch as Record<string, unknown>).filter(([, value]) => value !== undefined),
  );
  return { ...item, ...changes };
}

// ------------------------------------------------------------------ meta / health

/** Vocabularies (systems, fixture/fitting types, sizes). Fetched once per session. */
export function useMeta() {
  return useQuery({
    queryKey: queryKeys.meta(),
    queryFn: ({ signal }) => api.getMeta(signal),
    staleTime: Infinity,
    gcTime: Infinity,
  });
}

/** Server health, re-checked every 30 s. Errors mean the server is unreachable. */
export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health(),
    queryFn: ({ signal }) => api.getHealth(signal),
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
    staleTime: 15_000,
    retry: false,
  });
}

// ------------------------------------------------------------------ projects

export function useProjects() {
  return useQuery({
    queryKey: queryKeys.projects(),
    queryFn: ({ signal }) => api.listProjects(signal),
  });
}

export function useProject(projectId: string | undefined) {
  const qc = useQueryClient();
  return useQuery<ProjectOut, Error, ProjectOut, ReturnType<typeof queryKeys.projectDetail>>({
    queryKey: queryKeys.projectDetail(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => api.getProject(projectId, signal) : skipToken,
    // Show the list entry instantly while the detail loads.
    placeholderData: () =>
      qc.getQueryData<ProjectOut[]>(queryKeys.projects())?.find((p) => p.id === projectId),
  });
}

export function useProjectSettings(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.projectSettings(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => api.getProjectSettings(projectId, signal) : skipToken,
  });
}

// ------------------------------------------------------------------ documents / jobs

/** Documents of a project; polls while any document is queued/processing. */
export function useDocuments(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.documents(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => api.listDocuments(projectId, signal) : skipToken,
    refetchInterval: (query) => (query.state.data?.some(isDocumentBusy) ? POLL_INTERVAL_MS : false),
  });
}

/**
 * Refresh project data once background jobs finish: called with the jobs that just left the
 * active set.
 */
function onJobsFinished(qc: QueryClient, projectId: string, finished: readonly JobOut[]): void {
  if (finished.length === 0) return;
  // Drop them from the cached active list right away: when nothing observes that query (the
  // viewer follows its own job), invalidating alone would leave them "active" and keep the
  // sheet list polling.
  const done = new Set(finished.map((j) => j.id));
  qc.setQueryData<JobOut[]>(queryKeys.activeJobs(projectId), (old) =>
    old?.filter((j) => !done.has(j.id)),
  );
  void qc.invalidateQueries({ queryKey: queryKeys.project(projectId) });
  void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
  for (const job of finished) {
    void qc.invalidateQueries({ queryKey: queryKeys.job(job.id) });
    if (job.sheet_id) void qc.invalidateQueries({ queryKey: queryKeys.sheetDetail(job.sheet_id) });
  }
  // A full-document analysis touches every sheet of the project.
  if (finished.some((job) => job.kind === 'analyze_document')) {
    void qc.invalidateQueries({ queryKey: queryKeys.sheetDetails() });
  }
}

/**
 * One job; polls while queued/running. When it finishes, project data is invalidated and
 * `onFinished` (if given) is called once with the final job.
 */
export function useJob(
  jobId: string | null | undefined,
  { onFinished }: { onFinished?: (job: JobOut) => void } = {},
) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.job(jobId ?? ''),
    queryFn: jobId ? ({ signal }) => api.getJob(jobId, signal) : skipToken,
    refetchInterval: (q) => (q.state.data && !isJobActive(q.state.data) ? false : POLL_INTERVAL_MS),
    staleTime: 0,
  });

  const job = query.data;
  const onFinishedRef = useRef(onFinished);
  useEffect(() => {
    onFinishedRef.current = onFinished;
  });
  const wasActive = useRef<boolean | null>(null);

  useEffect(() => {
    if (!job) return;
    const active = isJobActive(job);
    if (wasActive.current === true && !active) {
      onJobsFinished(qc, job.project_id, [job]);
      onFinishedRef.current?.(job);
    }
    wasActive.current = active;
  }, [job, qc]);

  return query;
}

/**
 * Active (queued/running) jobs of a project; polls while there are any. When a job leaves
 * the active set, the project's data is invalidated so sheets, counts and takeoff refresh.
 */
export function useActiveJobs(projectId: string | undefined) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.activeJobs(projectId ?? ''),
    queryFn: projectId
      ? ({ signal }) => api.listJobs(projectId, { active: true }, signal)
      : skipToken,
    refetchInterval: (q) => ((q.state.data?.length ?? 0) > 0 ? POLL_INTERVAL_MS : false),
    staleTime: 0,
  });

  const previous = useRef<JobOut[] | undefined>(undefined);
  const jobs = query.data;
  useEffect(() => {
    if (!jobs || !projectId) return;
    const before = previous.current;
    previous.current = jobs;
    if (!before) return;
    const stillActive = new Set(jobs.map((j) => j.id));
    onJobsFinished(
      qc,
      projectId,
      before.filter((j) => !stillActive.has(j.id)),
    );
  }, [jobs, projectId, qc]);

  return query;
}

// ------------------------------------------------------------------ sheets

/**
 * Sheets of a project (ordered by document, page). Polls every 2 s while any sheet is
 * pending/analyzing, a document is processing, or a job is active.
 */
export function useSheets(projectId: string | undefined) {
  const qc = useQueryClient();
  return useQuery({
    queryKey: queryKeys.sheets(projectId ?? ''),
    queryFn: projectId ? ({ signal }) => api.listSheets(projectId, signal) : skipToken,
    refetchInterval: (query) => {
      if (!projectId) return false;
      const docs = qc.getQueryData<DocumentOut[]>(queryKeys.documents(projectId));
      const jobs = qc.getQueryData<JobOut[]>(queryKeys.activeJobs(projectId));
      return shouldPollSheets(query.state.data, docs, jobs) ? POLL_INTERVAL_MS : false;
    },
  });
}

/** One sheet with all its items. Polls while the sheet itself is being (re)analyzed. */
export function useSheetDetail(sheetId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.sheetDetail(sheetId ?? ''),
    queryFn: sheetId ? ({ signal }) => api.getSheet(sheetId, signal) : skipToken,
    staleTime: 30_000,
    refetchInterval: (query) =>
      query.state.data && isSheetBusy(query.state.data.sheet) ? POLL_INTERVAL_MS : false,
  });
}

// ------------------------------------------------------------------ takeoff

/** Computed takeoff. Keeps the previous result on screen while options change. */
export function useTakeoff(projectId: string | undefined, opts: TakeoffQuery = {}) {
  return useQuery({
    queryKey: queryKeys.takeoff(projectId ?? '', opts),
    queryFn: projectId ? ({ signal }) => api.getTakeoff(projectId, opts, signal) : skipToken,
    placeholderData: keepPreviousData,
    staleTime: 5_000,
  });
}

// ================================================================== mutations

// ------------------------------------------------------------------ projects

export function useCreateProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectCreate) => api.createProject(body),
    meta: { errorMessage: 'Couldn’t create the project' },
    onSuccess: (project) => {
      qc.setQueryData(queryKeys.projectDetail(project.id), project);
      qc.setQueryData<ProjectOut[]>(queryKeys.projects(), (old) =>
        old ? [project, ...old.filter((p) => p.id !== project.id)] : old,
      );
      void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
    },
  });
}

export function useUpdateProject(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: ProjectUpdate) => api.updateProject(projectId, patch),
    meta: { errorMessage: 'Couldn’t update the project' },
    onSuccess: (project) => {
      qc.setQueryData(queryKeys.projectDetail(project.id), project);
      qc.setQueryData<ProjectOut[]>(queryKeys.projects(), (old) =>
        old?.map((p) => (p.id === project.id ? project : p)),
      );
    },
  });
}

export function useDeleteProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (projectId: string) => api.deleteProject(projectId),
    meta: { errorMessage: 'Couldn’t delete the project' },
    onSuccess: (_void, projectId) => {
      qc.setQueryData<ProjectOut[]>(queryKeys.projects(), (old) =>
        old?.filter((p) => p.id !== projectId),
      );
      qc.removeQueries({ queryKey: queryKeys.project(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
      // The deletion is recorded in the admins' install-wide activity (Users page).
      void qc.invalidateQueries({ queryKey: ['users', 'history'] });
    },
  });
}

/** Save project settings (send the complete object). Refreshes the takeoff, badges and Activity. */
export function useUpdateProjectSettings(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (settings: ProjectSettings) => api.updateProjectSettings(projectId, settings),
    meta: { errorMessage: 'Couldn’t save settings' },
    onSuccess: (settings) => {
      qc.setQueryData(queryKeys.projectSettings(projectId), settings);
      // A settings change can make the approval stale and changes the totals, so refresh the
      // project header and list badges and the sheet counts too, not only the takeoff.
      invalidateProjectDerived(qc, projectId);
      // Activity shows the settings change at once.
      void qc.invalidateQueries({ queryKey: [...queryKeys.project(projectId), 'history'] });
      void qc.invalidateQueries({ queryKey: [...queryKeys.project(projectId), 'history-people'] });
    },
  });
}

// ------------------------------------------------------------------ documents

export interface UploadVariables {
  file: File;
  /** Upload progress 0..1 (bytes sent). Analysis progress comes from the returned job. */
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
  /** Upload even if the same file is already in the project (its sheets then count twice). */
  allowDuplicate?: boolean;
}

/**
 * Upload a PDF; starts analysis. Returns `{ document, job }` — follow it with `useJob`.
 *
 * Failures are NOT toasted globally (`silent`): the upload queue (`features/projects/api`)
 * shows them on the file's row and in a toast, and offers "Upload anyway" when the server
 * refuses a duplicate (`isDuplicateUpload`).
 */
export function useUploadDocument(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ file, onProgress, signal, allowDuplicate }: UploadVariables) =>
      api.uploadDocument(projectId, file, { onProgress, signal, allowDuplicate }),
    meta: { errorMessage: 'Couldn’t add the drawing set', silent: true },
    onSuccess: ({ document, job }) => {
      qc.setQueryData<DocumentOut[]>(queryKeys.documents(projectId), (old) =>
        old ? [...old.filter((d) => d.id !== document.id), document] : old,
      );
      qc.setQueryData(queryKeys.job(job.id), job);
      qc.setQueryData<JobOut[]>(queryKeys.activeJobs(projectId), (old) =>
        old ? [...old.filter((j) => j.id !== job.id), job] : [job],
      );
      void qc.invalidateQueries({ queryKey: queryKeys.documents(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.activeJobs(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.sheets(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projectDetail(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
    },
  });
}

/** Delete a document with its sheets and items. */
export function useDeleteDocument(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (documentId: string) => api.deleteDocument(documentId),
    meta: { errorMessage: 'Couldn’t delete the drawing set' },
    onSuccess: (_void, documentId) => {
      const sheets = qc.getQueryData<SheetOut[]>(queryKeys.sheets(projectId)) ?? [];
      for (const sheet of sheets) {
        if (sheet.document_id === documentId) {
          qc.removeQueries({ queryKey: queryKeys.sheetDetail(sheet.id) });
        }
      }
      qc.setQueryData<SheetOut[]>(queryKeys.sheets(projectId), (old) =>
        old?.filter((s) => s.document_id !== documentId),
      );
      qc.setQueryData<DocumentOut[]>(queryKeys.documents(projectId), (old) =>
        old?.filter((d) => d.id !== documentId),
      );
      void qc.invalidateQueries({ queryKey: queryKeys.project(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
    },
  });
}

/**
 * Analyze a failed file again from scratch (`mutate(documentId)`). The document shows as
 * queued and its job joins the project's active jobs (the progress strip) right away.
 */
export function useReanalyzeDocument(projectId: string) {
  const qc = useQueryClient();
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: queryKeys.documents(projectId) });
    void qc.invalidateQueries({ queryKey: queryKeys.activeJobs(projectId) });
  };
  return useMutation({
    mutationFn: (documentId: string) => api.reanalyzeDocument(documentId),
    meta: { errorMessage: 'Couldn’t analyze the drawing set again' },
    onSuccess: (job, documentId) => {
      qc.setQueryData(queryKeys.job(job.id), job);
      qc.setQueryData<JobOut[]>(queryKeys.activeJobs(projectId), (old) =>
        old ? [...old.filter((j) => j.id !== job.id), job] : [job],
      );
      qc.setQueryData<DocumentOut[]>(queryKeys.documents(projectId), (old) =>
        old?.map((d) =>
          d.id === documentId ? { ...d, status: 'queued' as const, error: null } : d,
        ),
      );
      refresh();
      void qc.invalidateQueries({ queryKey: queryKeys.sheets(projectId) });
    },
    // 409 (already running, or no longer failed) / 404 (file gone): show the real state.
    onError: refresh,
  });
}

// ------------------------------------------------------------------ sheets

export interface SheetPatchVariables {
  sheetId: string;
  patch: SheetUpdate;
}

interface SheetSnapshot {
  list?: SheetOut[];
  detail?: SheetDetail;
}

/** Edit sheet metadata / flags (`included`, `reviewed`, ...). Optimistic. */
export function useUpdateSheet(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ sheetId, patch }: SheetPatchVariables) => api.updateSheet(sheetId, patch),
    meta: { errorMessage: 'Couldn’t update the sheet' },
    onMutate: async ({ sheetId, patch }): Promise<SheetSnapshot> => {
      const listKey = queryKeys.sheets(projectId);
      const detailKey = queryKeys.sheetDetail(sheetId);
      await Promise.all([
        qc.cancelQueries({ queryKey: listKey }),
        qc.cancelQueries({ queryKey: detailKey }),
      ]);
      const snapshot: SheetSnapshot = {
        list: qc.getQueryData<SheetOut[]>(listKey),
        detail: qc.getQueryData<SheetDetail>(detailKey),
      };
      // `null` in a sheet PATCH means "not provided"; only apply real values.
      const values = Object.fromEntries(Object.entries(patch).filter(([, v]) => v != null));
      qc.setQueryData<SheetOut[]>(listKey, (old) =>
        old?.map((s) => (s.id === sheetId ? applyPatch(s, values) : s)),
      );
      qc.setQueryData<SheetDetail>(detailKey, (old) =>
        old ? { ...old, sheet: applyPatch(old.sheet, values) } : old,
      );
      return snapshot;
    },
    onError: (_error, { sheetId }, snapshot) => {
      if (!snapshot) return;
      qc.setQueryData(queryKeys.sheets(projectId), snapshot.list);
      qc.setQueryData(queryKeys.sheetDetail(sheetId), snapshot.detail);
    },
    onSuccess: (sheet) => updateSheetInCaches(qc, sheet),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.takeoffAll(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projectDetail(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.projects(), exact: true });
    },
  });
}

/** A new scale (`scale`), or an earlier scale state put back exactly (`restore`, undo). */
export type SetScaleVariables =
  { sheetId: string; scale: ScaleSet } | { sheetId: string; restore: ScaleRestore };

/**
 * Set a sheet's scale (preset, direct, or two-point calibration), or put back an earlier
 * scale state (undo). Lengths are recomputed.
 */
export function useSetSheetScale(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: SetScaleVariables) =>
      'restore' in v
        ? api.restoreSheetScale(v.sheetId, v.restore)
        : api.setSheetScale(v.sheetId, v.scale),
    meta: { errorMessage: 'Couldn’t set the scale' },
    onSuccess: (sheet) => {
      updateSheetInCaches(qc, sheet);
      // Pipe length_ft values changed server-side.
      void qc.invalidateQueries({ queryKey: queryKeys.sheetDetail(sheet.id) });
      invalidateProjectDerived(qc, projectId);
    },
  });
}

export interface ReanalyzeVariables {
  sheetId: string;
  request?: ReanalyzeRequest;
}

/** Re-run detection on one sheet. Returns the job; the sheet shows as analyzing meanwhile. */
export function useReanalyzeSheet(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ sheetId, request }: ReanalyzeVariables) => api.reanalyzeSheet(sheetId, request),
    meta: { errorMessage: 'Couldn’t re-analyze the sheet' },
    onSuccess: (job, { sheetId }) => {
      qc.setQueryData(queryKeys.job(job.id), job);
      qc.setQueryData<JobOut[]>(queryKeys.activeJobs(projectId), (old) =>
        old ? [...old.filter((j) => j.id !== job.id), job] : [job],
      );
      const markAnalyzing = (s: SheetOut): SheetOut => ({ ...s, status: 'analyzing' });
      qc.setQueryData<SheetOut[]>(queryKeys.sheets(projectId), (old) =>
        old?.map((s) => (s.id === sheetId ? markAnalyzing(s) : s)),
      );
      qc.setQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId), (old) =>
        old ? { ...old, sheet: markAnalyzing(old.sheet) } : old,
      );
      void qc.invalidateQueries({ queryKey: queryKeys.activeJobs(projectId) });
    },
  });
}

// ------------------------------------------------------------------ items (types)

type ItemCollection = 'pipes' | 'fittings' | 'fixtures';
type ItemOf<C extends ItemCollection> = C extends 'pipes'
  ? PipeOut
  : C extends 'fittings'
    ? FittingOut
    : FixtureOut;

const ITEM_NOUN: Record<ItemCollection, string> = {
  pipes: 'pipe',
  fittings: 'fitting',
  fixtures: 'fixture',
};

function getItems<C extends ItemCollection>(detail: SheetDetail, collection: C): ItemOf<C>[] {
  return detail[collection] as ItemOf<C>[];
}

function withItems<C extends ItemCollection>(
  detail: SheetDetail,
  collection: C,
  items: ItemOf<C>[],
): SheetDetail {
  return { ...detail, [collection]: items };
}

/** Optimistic view of an item after a PATCH (server response replaces it on success). */
function optimisticItem<T extends { status: string }>(item: T, patch: object): T {
  const next = applyPatch(item, patch) as T & {
    size_in?: number | null;
    size_label?: string | null;
  };
  if ((patch as { status?: unknown }).status == null) next.status = 'edited';
  if ('size_label' in next && (patch as { size_in?: unknown }).size_in !== undefined) {
    next.size_label = next.size_in == null ? null : formatSize(next.size_in);
  }
  return next;
}

// ------------------------------------------------------------------ fittings follow pipes

/** Shared by every item edit of a sheet, so `refreshFittingsWhenIdle` can see them all. */
export const itemMutationKey = (sheetId: string) => ['sheet-items', sheetId] as const;

/** Pipe fields whose change makes the server re-derive the detected fittings on the pipe. */
const FITTING_SOURCE_FIELDS = ['points', 'system', 'size_in', 'existing'] as const;

/** Whether a pipe PATCH changes the fittings on the pipe server-side (size, system, ...). */
export function pipePatchMovesFittings(patch: PipeUpdate): boolean {
  return FITTING_SOURCE_FIELDS.some((field) => patch[field] !== undefined);
}

/** Sheets whose fittings must be refetched once their pending edits settle, per client. */
const fittingRefreshDue = new WeakMap<QueryClient, Set<string>>();

function refreshDueSet(qc: QueryClient): Set<string> {
  let pending = fittingRefreshDue.get(qc);
  if (!pending) {
    pending = new Set();
    fittingRefreshDue.set(qc, pending);
  }
  return pending;
}

/**
 * Before an optimistic edit: stop any refetch of the sheet so it can't overwrite the edit. A
 * refetch stopped here (e.g. the previous edit's fittings refresh) still owes fresh data, so
 * it runs again once the edits settle.
 */
async function holdSheetRefetch(qc: QueryClient, sheetId: string): Promise<void> {
  const key = queryKeys.sheetDetail(sheetId);
  await qc.cancelQueries({ queryKey: key });
  if (qc.getQueryState(key)?.isInvalidated) refreshDueSet(qc).add(sheetId);
}

/**
 * The server re-derives the untouched detected fittings a pipe joins when the pipe is
 * created, deleted, or changes size, system, existing flag or geometry
 * (`services/fitting_sync.py`). The pipe itself is updated optimistically; the sheet is then
 * refetched for its fittings, but only once no other item edit of the sheet is in flight, so
 * the refetch can't overwrite their optimistic state (rapid edits and undo of a multi-item
 * change refetch once). Call from every item mutation's `onSettled`; `due` marks this one as
 * having moved fittings.
 */
export function refreshFittingsWhenIdle(qc: QueryClient, sheetId: string, due: boolean): void {
  const pending = refreshDueSet(qc);
  if (due) pending.add(sheetId);
  if (!pending.has(sheetId)) return;
  // The mutation calling this still counts as pending while its onSettled runs.
  if (qc.isMutating({ mutationKey: itemMutationKey(sheetId) }) > 1) return;
  pending.delete(sheetId);
  void qc.invalidateQueries({ queryKey: queryKeys.sheetDetail(sheetId) });
}

// ------------------------------------------------------------------ items (generic)

function useCreateItem<C extends ItemCollection, TBody>(
  collection: C,
  sheetId: string,
  create: (sheetId: string, body: TBody) => Promise<ItemOf<C>>,
) {
  const qc = useQueryClient();
  return useMutation({
    mutationKey: itemMutationKey(sheetId),
    mutationFn: (body: TBody) => create(sheetId, body),
    meta: { errorMessage: `Couldn’t add the ${ITEM_NOUN[collection]}` },
    onSuccess: (item) => {
      qc.setQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId), (old) =>
        old
          ? withItems(old, collection, [
              ...getItems(old, collection).filter((i) => i.id !== item.id),
              item,
            ])
          : old,
      );
      invalidateDerivedForSheet(qc, sheetId);
    },
    // A new pipe joins (and re-derives) the detected fittings at its ends.
    onSettled: (item) =>
      refreshFittingsWhenIdle(qc, sheetId, collection === 'pipes' && item !== undefined),
  });
}

export interface ItemPatchVariables<TPatch> {
  id: string;
  patch: TPatch;
}

function useUpdateItem<C extends ItemCollection, TPatch extends object>(
  collection: C,
  sheetId: string,
  update: (id: string, patch: TPatch) => Promise<ItemOf<C>>,
) {
  const qc = useQueryClient();
  const key = queryKeys.sheetDetail(sheetId);
  return useMutation({
    mutationKey: itemMutationKey(sheetId),
    mutationFn: ({ id, patch }: ItemPatchVariables<TPatch>) => update(id, patch),
    meta: { errorMessage: `Couldn’t save the ${ITEM_NOUN[collection]}` },
    onMutate: async ({ id, patch }) => {
      await holdSheetRefetch(qc, sheetId);
      const previous = qc.getQueryData<SheetDetail>(key);
      qc.setQueryData<SheetDetail>(key, (old) =>
        old
          ? withItems(
              old,
              collection,
              getItems(old, collection).map((i) => (i.id === id ? optimisticItem(i, patch) : i)),
            )
          : old,
      );
      return { previous };
    },
    onError: (_error, _vars, context) => {
      if (context?.previous) qc.setQueryData(key, context.previous);
      void qc.invalidateQueries({ queryKey: key });
    },
    onSuccess: (item) => {
      qc.setQueryData<SheetDetail>(key, (old) =>
        old
          ? withItems(
              old,
              collection,
              getItems(old, collection).map((i) => (i.id === item.id ? item : i)),
            )
          : old,
      );
    },
    onSettled: (_item, error, { patch }) => {
      invalidateDerivedForSheet(qc, sheetId);
      refreshFittingsWhenIdle(
        qc,
        sheetId,
        !error && collection === 'pipes' && pipePatchMovesFittings(patch),
      );
    },
  });
}

function useDeleteItem<C extends ItemCollection>(
  collection: C,
  sheetId: string,
  remove: (id: string) => Promise<void>,
) {
  const qc = useQueryClient();
  const key = queryKeys.sheetDetail(sheetId);
  return useMutation({
    mutationKey: itemMutationKey(sheetId),
    mutationFn: (id: string) => remove(id),
    meta: { errorMessage: `Couldn’t delete the ${ITEM_NOUN[collection]}` },
    onMutate: async (id) => {
      await holdSheetRefetch(qc, sheetId);
      const previous = qc.getQueryData<SheetDetail>(key);
      qc.setQueryData<SheetDetail>(key, (old) =>
        old
          ? withItems(
              old,
              collection,
              getItems(old, collection).filter((i) => i.id !== id),
            )
          : old,
      );
      return { previous };
    },
    onError: (_error, _id, context) => {
      if (context?.previous) qc.setQueryData(key, context.previous);
      void qc.invalidateQueries({ queryKey: key });
    },
    onSettled: (_void, error) => {
      invalidateDerivedForSheet(qc, sheetId);
      // The fittings the pipe joined are re-derived from the pipes left there.
      refreshFittingsWhenIdle(qc, sheetId, !error && collection === 'pipes');
    },
  });
}

// ------------------------------------------------------------------ items (public)

/** Draw a pipe manually (`source = manual`). The fittings at its ends are refetched. */
export const useCreatePipe = (sheetId: string) =>
  useCreateItem<'pipes', PipeCreate>('pipes', sheetId, api.createPipe);
/**
 * Edit a pipe: `mutate({ id, patch })`. Optimistic; status becomes `edited` unless given. A
 * change of size, system, existing or geometry refetches the sheet for its fittings.
 */
export const useUpdatePipe = (sheetId: string) =>
  useUpdateItem<'pipes', PipeUpdate>('pipes', sheetId, api.updatePipe);
/** Delete a pipe: `mutate(id)`. Optimistic; the fittings it joined are refetched. */
export const useDeletePipe = (sheetId: string) => useDeleteItem('pipes', sheetId, api.deletePipe);

export const useCreateFitting = (sheetId: string) =>
  useCreateItem<'fittings', FittingCreate>('fittings', sheetId, api.createFitting);
export const useUpdateFitting = (sheetId: string) =>
  useUpdateItem<'fittings', FittingUpdate>('fittings', sheetId, api.updateFitting);
export const useDeleteFitting = (sheetId: string) =>
  useDeleteItem('fittings', sheetId, api.deleteFitting);

export const useCreateFixture = (sheetId: string) =>
  useCreateItem<'fixtures', FixtureCreate>('fixtures', sheetId, api.createFixture);
export const useUpdateFixture = (sheetId: string) =>
  useUpdateItem<'fixtures', FixtureUpdate>('fixtures', sheetId, api.updateFixture);
export const useDeleteFixture = (sheetId: string) =>
  useDeleteItem('fixtures', sheetId, api.deleteFixture);

/** Optimistic view of a bulk operation on a sheet detail. */
export function applyBulkOptimistic(detail: SheetDetail, body: BulkItems): SheetDetail {
  const ids = {
    pipes: new Set(body.pipe_ids ?? []),
    fittings: new Set(body.fitting_ids ?? []),
    fixtures: new Set(body.fixture_ids ?? []),
  };
  if (body.op === 'delete') {
    return {
      ...detail,
      pipes: detail.pipes.filter((i) => !ids.pipes.has(i.id)),
      fittings: detail.fittings.filter((i) => !ids.fittings.has(i.id)),
      fixtures: detail.fixtures.filter((i) => !ids.fixtures.has(i.id)),
    };
  }
  if (body.op === 'verify') {
    const verify = <T extends { id: string; status: string }>(items: T[], set: Set<string>) =>
      items.map((i) => (set.has(i.id) ? { ...i, status: 'verified' as const } : i));
    return {
      ...detail,
      pipes: verify(detail.pipes, ids.pipes),
      fittings: verify(detail.fittings, ids.fittings),
      fixtures: verify(detail.fixtures, ids.fixtures),
    };
  }
  // op === 'update': each field applies where the item has it.
  const pipePatch: PipeUpdate = {
    system: body.system ?? undefined,
    existing: body.existing ?? undefined,
  };
  if (body.size_in !== undefined && body.size_in !== null) pipePatch.size_in = body.size_in;
  const fittingPatch: FittingUpdate = {
    system: body.system ?? undefined,
    type: body.type ?? undefined,
    existing: body.existing ?? undefined,
  };
  if (body.size_in !== undefined && body.size_in !== null) fittingPatch.size_in = body.size_in;
  const fixturePatch: FixtureUpdate = { type: body.type ?? undefined };
  return {
    ...detail,
    pipes: detail.pipes.map((i) => (ids.pipes.has(i.id) ? optimisticItem(i, pipePatch) : i)),
    fittings: detail.fittings.map((i) =>
      ids.fittings.has(i.id) ? optimisticItem(i, fittingPatch) : i,
    ),
    fixtures: detail.fixtures.map((i) =>
      ids.fixtures.has(i.id) ? optimisticItem(i, fixturePatch) : i,
    ),
  };
}

/**
 * Bulk update / delete / verify selected items on a sheet. Optimistic; the server's result
 * (the whole sheet, fittings re-derived) wins.
 */
export function useBulkItems(sheetId: string) {
  const qc = useQueryClient();
  const key = queryKeys.sheetDetail(sheetId);
  return useMutation({
    mutationKey: itemMutationKey(sheetId),
    mutationFn: (body: BulkItems) => api.bulkItems(sheetId, body),
    meta: { errorMessage: 'Couldn’t apply the change to the selection' },
    onMutate: async (body) => {
      await holdSheetRefetch(qc, sheetId);
      const previous = qc.getQueryData<SheetDetail>(key);
      if (previous) qc.setQueryData(key, applyBulkOptimistic(previous, body));
      return { previous };
    },
    onError: (_error, _body, context) => {
      if (context?.previous) qc.setQueryData(key, context.previous);
      void qc.invalidateQueries({ queryKey: key });
    },
    onSuccess: (detail) => qc.setQueryData(key, detail),
    onSettled: () => {
      invalidateDerivedForSheet(qc, sheetId);
      // Nothing new is due (the response carries the fittings), but a refresh another edit
      // left pending while this one ran happens now.
      refreshFittingsWhenIdle(qc, sheetId, false);
    },
  });
}

/**
 * Undo of a delete: put the deleted items back as they were (same ids, source, confidence).
 * The server's sheet (with the restored items, fittings re-derived) replaces the cache.
 */
export function useRestoreItems(sheetId: string) {
  const qc = useQueryClient();
  const key = queryKeys.sheetDetail(sheetId);
  return useMutation({
    mutationKey: itemMutationKey(sheetId),
    mutationFn: (body: ItemsRestore) => api.restoreItems(sheetId, body),
    meta: { errorMessage: 'Couldn’t bring the deleted items back' },
    onMutate: async () => {
      await holdSheetRefetch(qc, sheetId);
    },
    onSuccess: (detail) => qc.setQueryData(key, detail),
    onSettled: () => {
      invalidateDerivedForSheet(qc, sheetId);
      refreshFittingsWhenIdle(qc, sheetId, false);
    },
  });
}

/**
 * Count-by-example: box one symbol, create fixtures for all similar ones (on this sheet or
 * across the project; the project-wide search is a background job reporting `onProgress`).
 * New fixtures on this sheet are added to its cache; other sheets are refetched.
 */
export function useFindSimilar(
  sheetId: string,
  { onProgress }: { onProgress?: (progress: FindSimilarProgress) => void } = {},
) {
  const qc = useQueryClient();
  const onProgressRef = useRef(onProgress);
  onProgressRef.current = onProgress;
  return useMutation({
    // Project scope runs as a server job that is polled until done (see ./findSimilarJob).
    mutationFn: (body: FindSimilarRequest) =>
      runFindSimilar(sheetId, body, { onProgress: (p) => onProgressRef.current?.(p) }),
    meta: { errorMessage: 'Couldn’t find similar symbols' },
    onSuccess: (result) => {
      const here = result.created.filter((f) => f.sheet_id === sheetId);
      const elsewhere = new Set(
        result.created.filter((f) => f.sheet_id !== sheetId).map((f) => f.sheet_id),
      );
      if (here.length > 0) {
        qc.setQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId), (old) => {
          if (!old) return old;
          const ids = new Set(here.map((f) => f.id));
          return { ...old, fixtures: [...old.fixtures.filter((f) => !ids.has(f.id)), ...here] };
        });
      }
      for (const otherSheetId of elsewhere) {
        void qc.invalidateQueries({ queryKey: queryKeys.sheetDetail(otherSheetId) });
      }
      invalidateDerivedForSheet(qc, sheetId);
    },
  });
}
