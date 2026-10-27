/**
 * Project-feature hooks built on the shared API layer:
 *
 * - `useUploadQueue(projectId)`: uploads PDFs with per-file progress, cancel and retry. A file
 *   that is already in the project is held back (the server refuses duplicates) with an
 *   "Upload anyway" choice. ProjectPage owns the queue (so uploads survive switching tabs)
 *   and shares it through `UploadsContext`; `useUploads()` reads it.
 * - `useJobNotifications(projectId, activeJobs)`: a toast when an analysis job finishes.
 * - `jobTitle(job, ...)`: "Analyzing plans.pdf" / "Re-analyzing P1.0A".
 */
import { useQueryClient } from '@tanstack/react-query';
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';

import { getJob, isApiError, isDuplicateUpload } from '@/api/client';
import { queryKeys, useMeta, useUploadDocument } from '@/api/hooks';
import { errorMessage, isAbortError } from '@/api/queryClient';
import type { DocumentOut, JobOut, SheetOut } from '@/api/types';
import { toast } from '@/components/ui';

import { sheetLabel } from './sheetModel';

// ------------------------------------------------------------------ uploads

/** Fallback until `/api/meta` says otherwise (the server's default `MAX_UPLOAD_MB`). */
export const MAX_UPLOAD_BYTES = 200 * 1024 * 1024;

/** Upload size limit in bytes, from the server's `max_upload_mb` (the server enforces it too). */
export function useMaxUploadBytes(): number {
  const { data } = useMeta();
  const mb: number | undefined = data?.max_upload_mb;
  return mb != null && Number.isFinite(mb) && mb > 0 ? mb * 1024 * 1024 : MAX_UPLOAD_BYTES;
}

/** Page limit per PDF from the server's `max_pages`, or null when it doesn't say. */
export function useMaxUploadPages(): number | null {
  const pages = useMeta().data?.max_pages;
  return pages != null && Number.isFinite(pages) && pages > 0 ? pages : null;
}

export const PDF_ACCEPT = '.pdf,application/pdf';

export interface UploadItem {
  id: string;
  file: File;
  /** Bytes sent, 0..1. */
  progress: number;
  /** `duplicate`: refused because the same file is already in the project. */
  status: 'uploading' | 'failed' | 'duplicate';
  /** Why it failed or was refused, from the server (a sentence). */
  error?: string;
}

export interface UploadQueue {
  items: UploadItem[];
  /** Start uploading each file (in parallel). */
  add: (files: readonly File[]) => void;
  /** Abort an upload in flight, or drop a failed / refused one from the list. */
  cancel: (id: string) => void;
  retry: (id: string) => void;
  /** Upload a file refused as a duplicate after all (its sheets then count twice). */
  uploadAnyway: (id: string) => void;
}

let uploadSeq = 0;

export function useUploadQueue(projectId: string): UploadQueue {
  const { mutateAsync } = useUploadDocument(projectId);
  const [items, setItems] = useState<UploadItem[]>([]);
  const controllers = useRef(new Map<string, AbortController>());

  const patch = useCallback((id: string, change: Partial<UploadItem>) => {
    setItems((prev) => prev.map((item) => (item.id === id ? { ...item, ...change } : item)));
  }, []);
  const remove = useCallback((id: string) => {
    setItems((prev) => prev.filter((item) => item.id !== id));
  }, []);

  // The upload mutation is silent: failures are reported here, on the row (and a toast for
  // failed uploads, which may finish while the estimator is on another tab).
  const start = useCallback(
    (file: File, { allowDuplicate = false }: { allowDuplicate?: boolean } = {}) => {
      const id = `upload-${++uploadSeq}`;
      const controller = new AbortController();
      controllers.current.set(id, controller);
      setItems((prev) => [...prev, { id, file, progress: 0, status: 'uploading' }]);

      mutateAsync({
        file,
        signal: controller.signal,
        allowDuplicate,
        onProgress: (fraction) => patch(id, { progress: fraction }),
      })
        // On success the document appears in the documents list and the job strip.
        .then(() => remove(id))
        .catch((error: unknown) => {
          if (isAbortError(error)) {
            remove(id);
            return;
          }
          const detail = errorMessage(error);
          if (isDuplicateUpload(error)) {
            // Reported once, on the file's row, which stays until the estimator decides.
            patch(id, { status: 'duplicate', error: detail });
            return;
          }
          patch(id, { status: 'failed', error: detail });
          // A missing password shows the sign-in screen instead.
          if (!(isApiError(error) && error.isUnauthorized)) {
            toast.error(`Couldn’t upload ${file.name}`, detail);
          }
        })
        .finally(() => controllers.current.delete(id));
    },
    [mutateAsync, patch, remove],
  );

  const add = useCallback(
    (files: readonly File[]) => files.forEach((file) => start(file)),
    [start],
  );

  const cancel = useCallback(
    (id: string) => {
      const controller = controllers.current.get(id);
      if (controller) controller.abort();
      else remove(id);
    },
    [remove],
  );

  // Latest items for callbacks (state updaters must stay free of side effects).
  const itemsRef = useRef(items);
  useEffect(() => {
    itemsRef.current = items;
  });

  const retry = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item || item.status !== 'failed') return;
      remove(id);
      start(item.file);
    },
    [remove, start],
  );

  const uploadAnyway = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item || item.status !== 'duplicate') return;
      remove(id);
      start(item.file, { allowDuplicate: true });
    },
    [remove, start],
  );

  return { items, add, cancel, retry, uploadAnyway };
}

const EMPTY_QUEUE: UploadQueue = {
  items: [],
  add: () => {},
  cancel: () => {},
  retry: () => {},
  uploadAnyway: () => {},
};

/** Provided by ProjectPage. */
export const UploadsContext = createContext<UploadQueue>(EMPTY_QUEUE);

export function useUploads(): UploadQueue {
  return useContext(UploadsContext);
}

// ------------------------------------------------------------------ jobs

/** What a job is doing, in the user's terms: "Analyzing plans.pdf", "Re-analyzing P1.0A". */
export function jobTitle(
  job: Pick<JobOut, 'kind' | 'document_id' | 'sheet_id'>,
  documents: readonly DocumentOut[] | undefined,
  sheets: readonly SheetOut[] | undefined,
): string {
  if (job.kind === 'reanalyze_sheet') {
    const sheet = sheets?.find((s) => s.id === job.sheet_id);
    return sheet ? `Re-analyzing ${sheetLabel(sheet)}` : 'Re-analyzing a sheet';
  }
  const doc = documents?.find((d) => d.id === job.document_id);
  return doc ? `Analyzing ${doc.filename}` : 'Analyzing drawings';
}

/** Subject of a finished job for its toast: the file name or the sheet number. */
function jobSubject(
  job: JobOut,
  documents: readonly DocumentOut[] | undefined,
  sheets: readonly SheetOut[] | undefined,
): string {
  if (job.kind === 'reanalyze_sheet') {
    const sheet = sheets?.find((s) => s.id === job.sheet_id);
    return sheet ? sheetLabel(sheet) : 'The sheet';
  }
  return documents?.find((d) => d.id === job.document_id)?.filename ?? 'The drawing set';
}

/**
 * The server's closing message for a finished job, shown as is under the toast title
 * ("Analysis finished: 7 sheets, 1,445 LF of pipe"). An older server prefixed it with
 * "Done — " or sent a bare "Done", which would only repeat the title.
 */
export function jobSummary(message: string | null | undefined): string | undefined {
  const text = (message ?? '').replace(/^Done\s*[—–-]\s*/, '').trim();
  if (!text || /^done\.?$/i.test(text)) return undefined;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Toast when a job leaves the project's active set: success with the job's summary
 * message, or an error with its reason. Mount once per project (ProjectPage).
 */
export function useJobNotifications(projectId: string, activeJobs: JobOut[] | undefined): void {
  const qc = useQueryClient();
  const previous = useRef<{ projectId: string; jobs: Map<string, JobOut> } | null>(null);

  useEffect(() => {
    if (!activeJobs) return;
    const before = previous.current?.projectId === projectId ? previous.current.jobs : null;
    const now = new Map(activeJobs.map((job) => [job.id, job]));
    previous.current = { projectId, jobs: now };
    if (!before) return;

    for (const id of before.keys()) {
      if (now.has(id)) continue;
      qc.fetchQuery({
        queryKey: queryKeys.job(id),
        queryFn: ({ signal }) => getJob(id, signal),
        staleTime: 0,
      })
        .then((job) => {
          const documents = qc.getQueryData<DocumentOut[]>(queryKeys.documents(projectId));
          const sheets = qc.getQueryData<SheetOut[]>(queryKeys.sheets(projectId));
          const subject = jobSubject(job, documents, sheets);
          if (job.status === 'error' && job.stopped) {
            // Someone chose to stop it: not an error.
            toast.info('Analysis stopped', job.error ? `${subject}: ${job.error}` : subject, {
              id: `job-${job.id}`,
            });
          } else if (job.status === 'error') {
            toast.error(
              `Couldn’t analyze ${subject}`,
              job.error ??
                job.message ??
                (job.kind === 'reanalyze_sheet'
                  ? 'The analysis stopped before it finished. Re-analyze it from More actions to try again.'
                  : 'The analysis stopped before it finished. Analyze the drawing set again.'),
              { id: `job-${job.id}` },
            );
          } else if (job.status === 'done') {
            const title =
              job.kind === 'reanalyze_sheet' ? `${subject} re-analyzed` : `${subject} analyzed`;
            toast.success(title, jobSummary(job.message), { id: `job-${job.id}` });
          }
        })
        .catch(() => {
          // The job vanished (e.g. its document was deleted); nothing to report.
        });
    }
  }, [activeJobs, projectId, qc]);
}
