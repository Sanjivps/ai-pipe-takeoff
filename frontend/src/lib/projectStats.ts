/**
 * Small readers for fields the server added later (pass-2 contract), with the fallback an
 * older server needs. Use these instead of reading the optional fields directly.
 */

interface PipeStats {
  total_pipe_ft: number;
  measured_pipe_ft?: number | null;
}

/**
 * Measured pipe (plan + vertical) in LF, the same figure as the project header and the
 * Takeoff tab. An older server only sends the plan pipe (`total_pipe_ft`), so fall back to it.
 */
export function measuredPipeFt(stats: PipeStats): number {
  return typeof stats.measured_pipe_ft === 'number' && Number.isFinite(stats.measured_pipe_ft)
    ? stats.measured_pipe_ft
    : stats.total_pipe_ft;
}

interface JobSteps {
  step?: number | null;
  steps?: number | null;
}

/** "Step 2 of 3" for a multi-step job when the server reports its steps; otherwise null. */
export function jobStepLabel(job: JobSteps | null | undefined): string | null {
  const step = job?.step;
  const steps = job?.steps;
  if (typeof step !== 'number' || typeof steps !== 'number') return null;
  if (!Number.isFinite(step) || !Number.isFinite(steps) || steps < 2 || step < 1) return null;
  return `Step ${Math.min(step, steps)} of ${steps}`;
}
