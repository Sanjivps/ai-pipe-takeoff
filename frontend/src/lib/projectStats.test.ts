import { describe, expect, it } from 'vitest';

import { jobStepLabel, measuredPipeFt } from './projectStats';

describe('measuredPipeFt', () => {
  it('uses measured pipe when the server sends it', () => {
    expect(measuredPipeFt({ total_pipe_ft: 1200, measured_pipe_ft: 1445 })).toBe(1445);
    expect(measuredPipeFt({ total_pipe_ft: 1200, measured_pipe_ft: 0 })).toBe(0);
  });

  it('falls back to plan pipe on an older server', () => {
    expect(measuredPipeFt({ total_pipe_ft: 1200 })).toBe(1200);
    expect(measuredPipeFt({ total_pipe_ft: 1200, measured_pipe_ft: null })).toBe(1200);
  });
});

describe('jobStepLabel', () => {
  it('reads "Step 2 of 3"', () => {
    expect(jobStepLabel({ step: 2, steps: 3 })).toBe('Step 2 of 3');
    expect(jobStepLabel({ step: 4, steps: 3 })).toBe('Step 3 of 3');
  });

  it('is null without steps or for a single-step job', () => {
    expect(jobStepLabel({})).toBeNull();
    expect(jobStepLabel(null)).toBeNull();
    expect(jobStepLabel({ step: 1, steps: 1 })).toBeNull();
    expect(jobStepLabel({ step: null, steps: 3 })).toBeNull();
  });
});
