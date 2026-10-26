import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { ProjectSettings, RiserReport } from '@/api/types';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { renderRoute } from '@/test/utils';

const URL = `/projects/${PROJECT_ID}/settings`;

const REPORT: RiserReport = {
  levels: [
    {
      name: 'LEVEL 1',
      elevation_ft: 0,
      source: 'drawing',
      sheet: 'P2.1',
      text: 'LEVEL 1 FF EL 0\'-0"',
    },
    {
      name: 'LEVEL 2',
      elevation_ft: 14,
      source: 'drawing',
      sheet: 'P2.1',
      text: 'LEVEL 2 FF EL 14\'-0"',
    },
  ],
  runs: [],
  warnings: ['Riser SR-1 goes up from LEVEL 2, but no level above it has an elevation.'],
  total_vertical_ft: 0,
};

function setup() {
  return mockProjectServer({}, { 'GET /api/projects/:pid/risers': () => REPORT });
}

describe('Vertical pipe and coupling settings', () => {
  it('lists the elevations read on the drawings and saves the ones entered here', async () => {
    const { api } = setup();
    const { user } = renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Vertical pipe' });
    // Display-cased, with the drawing's text in the tooltip.
    expect(await within(section).findByText('Level 2')).toHaveAttribute('title', 'LEVEL 2');
    expect(within(section).getByText('14\'-0"')).toBeInTheDocument();

    await user.click(within(section).getByRole('button', { name: 'Add level' }));
    await user.click(screen.getByRole('button', { name: /Save/ }));
    await waitFor(() => {
      const put = api.calls.find((c) => c.method === 'PUT');
      expect((put?.body as ProjectSettings | undefined)?.levels).toEqual([
        { name: 'LEVEL 1', elevation_ft: 0 },
      ]);
    });
  });

  it('counts the vertical pipe read from the riser diagrams of a single-storey job', async () => {
    mockProjectServer(
      {},
      {
        'GET /api/projects/:pid/risers': () => ({
          ...REPORT,
          levels: [],
          diagram_vertical_ft: 140,
          diagram_pieces: 18,
          diagram_heights_assumed: true,
        }),
      },
    );
    renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Vertical pipe' });
    expect(
      await within(section).findByText(
        '140 LF of vertical pipe from the riser diagrams (18 pieces, some on assumed heights: enter them below).',
      ),
    ).toBeInTheDocument();
    expect(within(section).queryByText(/0 risers counted/)).toBeNull();
    // no prompt to enter floor elevations: they would count the vertical pipe floor to floor instead
    expect(
      within(section).getByText(
        'No floor elevations were found on the drawings, so the job is taken as one storey: its vertical pipe is read from the riser diagrams.',
      ),
    ).toBeInTheDocument();
    expect(within(section).queryByText(/Enter them below to count vertical pipe/)).toBeNull();
  });

  it('takes a receptor rim height, so a condensate drop to a mop sink is no longer assumed', async () => {
    const { api } = setup();
    const { user } = renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Vertical pipe' });
    const rim = within(section).getByRole('spinbutton', {
      name: 'Mop / janitor sink receptor rim',
    });
    expect(rim).toHaveAttribute('placeholder', '1');
    // fixtures that are no receptor have no rim field
    expect(within(section).queryByRole('spinbutton', { name: 'Urinal receptor rim' })).toBeNull();
    await user.type(rim, '1.5');
    await user.tab();
    await user.click(screen.getByRole('button', { name: /Save/ }));
    await waitFor(() => {
      const put = api.calls.find((c) => c.method === 'PUT')?.body as ProjectSettings | undefined;
      expect(put?.vertical_heights?.rough_in).toEqual([{ fixture_type: 'mop_sink', rim_ft: 1.5 }]);
    });
  });

  it('turns couplings off and shows the default rules', async () => {
    const { api } = setup();
    const { user } = renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Couplings' });
    const rules = within(section).getByRole('table', { name: 'Coupling rules' });
    expect(within(rules).getByText('No-hub cast iron')).toBeInTheDocument();
    expect(within(rules).getByText('Plastic (PVC / CPVC / ABS)')).toBeInTheDocument();
    // Plain words only: material codes (CU_, CI_NOHUB) stay in the rule, out of sight.
    // Stored in capitals, shown in sentence case (matching ignores case).
    const words = within(rules)
      .getAllByRole('button', { name: /^Remove / })
      .map((b) => b.getAttribute('aria-label'));
    expect(words).toEqual(
      expect.arrayContaining(['Remove No-hub', 'Remove Cast iron', 'Remove Type L', 'Remove PVC']),
    );
    expect(within(rules).queryByText('CU_')).not.toBeInTheDocument();
    expect(within(rules).queryByText('CI_NOHUB')).not.toBeInTheDocument();
    await user.click(within(rules).getByRole('button', { name: 'Remove Copper' }));
    await user.click(within(section).getByRole('switch', { name: /Count couplings/ }));
    await user.click(screen.getByRole('button', { name: /Save/ }));
    await waitFor(() => {
      const put = api.calls.find((c) => c.method === 'PUT');
      expect((put?.body as ProjectSettings | undefined)?.couplings).toBe(false);
      const copper = (put?.body as ProjectSettings | undefined)?.coupling_rules?.find(
        (r) => r.name === 'Copper',
      );
      expect(copper?.match).toContain('CU_');
      expect(copper?.match).not.toContain('COPPER');
    });
  });

  it('shows the hanger spacing per material and can use one spacing for all pipe', async () => {
    const { api } = setup();
    const { user } = renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Hangers' });
    const rules = within(section).getByRole('table', { name: 'Hanger spacing rules' });
    expect(within(rules).getByText('Copper, 1-1/4" and smaller')).toBeInTheDocument();
    expect(within(rules).getAllByText('Up to 1-1/4"').length).toBeGreaterThan(0);
    await user.click(within(section).getByRole('switch', { name: /Space hangers per material/ }));
    expect(within(section).queryByRole('table', { name: 'Hanger spacing rules' })).toBeNull();
    await user.click(within(section).getByRole('switch', { name: /Hang pipe below the slab/ }));
    await user.click(screen.getByRole('button', { name: /Save/ }));
    await waitFor(() => {
      const put = api.calls.find((c) => c.method === 'PUT')?.body as ProjectSettings | undefined;
      expect(put?.hanger_rules).toEqual([]);
      expect(put?.hangers_below_slab).toBe(true);
    });
  });
});
