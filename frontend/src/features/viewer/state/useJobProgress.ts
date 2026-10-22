/**
 * Progress of the re-analysis job started from this viewer (`store.jobId`).
 *
 * `useJobWatcher` (mounted once, by the viewer) reports the outcome and clears the job;
 * `useJobProgress` lets any component show progress without duplicating that.
 */
import { useJob } from '@/api/hooks';
import { toast } from '@/components/ui';

import { useViewerServices } from './context';
import { useViewer } from './store';

export interface JobProgress {
  active: boolean;
  /** 0..1 */
  progress: number;
  /** The server's sentence for the current step ("Tracing pipes on P1.1"), shown as is. */
  message: string | null;
  /** "Step 2 of 3" when the server reports steps. */
  stepText: string | null;
}

export function useJobProgress(): JobProgress {
  const jobId = useViewer((s) => s.jobId);
  const { data: job } = useJob(jobId);
  const active = Boolean(jobId) && (!job || job.status === 'queued' || job.status === 'running');
  const step = job?.step ?? null;
  const steps = job?.steps ?? null;
  const stepText =
    active && step != null && steps != null && steps > 1 ? `Step ${step} of ${steps}` : null;
  return { active, progress: job?.progress ?? 0, message: job?.message ?? null, stepText };
}

export function useJobWatcher(): void {
  const { store } = useViewerServices();
  const jobId = useViewer((s) => s.jobId);
  useJob(jobId, {
    onFinished: (job) => {
      store.set({ jobId: null });
      // The server's summary ("Analysis finished: 1 sheet, 169 LF of pipe") is shown as is.
      if (job.status === 'done') {
        toast.success('Sheet re-analyzed', job.message ?? 'The sheet shows the new detection.');
      } else {
        toast.error('Couldn’t re-analyze the sheet', job.error ?? 'The sheet was left as it was.');
      }
    },
  });
}
