/** The Compare tab for a view-only account: results and exports, no editing controls. */
import { screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { renderRoute } from '@/test/utils';

import { makeBenchmark, makeComparison } from './testData';

vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCanEdit: () => false,
}));

describe('CompareTab (view-only account)', () => {
  it('shows the comparison without upload, mapping, tolerance or delete controls', async () => {
    mockProjectServer(
      {},
      {
        'GET /api/projects/:pid/benchmarks': [makeBenchmark()],
        'GET /api/benchmarks/:id': makeBenchmark(),
        'GET /api/benchmarks/:id/comparison': makeComparison(),
      },
    );
    renderRoute(`/projects/${PROJECT_ID}/compare`);
    expect(await screen.findByText('Floor Drain')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open feasibility report' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export' })).toBeInTheDocument();
    for (const name of [
      'Upload another',
      'Check columns',
      /^Tolerances/,
      'More actions for this manual takeoff',
    ]) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
    // The tolerances are shown, not editable.
    expect(screen.getByText(/^Tolerances: Pipe ±/)).toBeInTheDocument();
  });

  it('explains that an estimator uploads the manual takeoff', async () => {
    mockProjectServer({}, { 'GET /api/projects/:pid/benchmarks': [] });
    renderRoute(`/projects/${PROJECT_ID}/compare`);
    expect(await screen.findByText('No manual takeoff yet')).toBeInTheDocument();
    expect(screen.queryByText(/Drop the estimator’s takeoff here/)).not.toBeInTheDocument();
  });
});
