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
  message: string | null;
}

export function useJobProgress(): JobProgress {
  const jobId = useViewer((s) => s.jobId);
  const { data: job } = useJob(jobId);
  const active = Boolean(jobId) && (!job || job.status === 'queued' || job.status === 'running');
  return { active, progress: job?.progress ?? 0, message: job?.message ?? null };
}

export function useJobWatcher(): void {
  const { store } = useViewerServices();
  const jobId = useViewer((s) => s.jobId);
  useJob(jobId, {
    onFinished: (job) => {
      store.set({ jobId: null });
      if (job.status === 'done') {
        toast.success('Re-analysis finished', 'The sheet now shows the updated detection.');
      } else {
        toast.error('Re-analysis failed', job.error ?? 'The sheet was left as it was.');
      }
    },
  });
}
