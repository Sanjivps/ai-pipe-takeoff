import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ProjectSettings } from '@/api/types';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSettings } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { withPrice } from './pricingModel';

afterEach(() => {
  vi.unstubAllGlobals();
});

const URL = `/projects/${PROJECT_ID}/settings`;
const PRICING = 'Enable pricing columns (optional, not part of the takeoff scope)';

function lastPut(api: ReturnType<typeof mockProjectServer>['api']): ProjectSettings | undefined {
  return api.calls.filter((c) => c.method === 'PUT' && c.path.endsWith('/settings')).at(-1)
    ?.body as ProjectSettings | undefined;
}

describe('Pricing settings', () => {
  it('hides every price until pricing is turned on', async () => {
    mockProjectServer();
    renderRoute(URL);
    const toggle = await screen.findByRole('switch', { name: PRICING });
    expect(toggle).not.toBeChecked();
    expect(screen.getByRole('textbox', { name: 'Row 1 material' })).toBeInTheDocument();
    expect(screen.queryByText('$ per ft')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('spinbutton', { name: 'Row 1 price per foot in dollars' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Fittings prices' })).not.toBeInTheDocument();
  });

  it('turns pricing on and saves material, fitting and fixture prices', async () => {
    const { api } = mockProjectServer();
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('switch', { name: PRICING }));

    expect(screen.getByText('$ per ft')).toBeInTheDocument();
    const perFoot = screen.getByRole('spinbutton', { name: 'Row 1 price per foot in dollars' });
    await user.type(perFoot, '3.25{Enter}');
    const fittings = screen.getByRole('table', { name: 'Fittings prices' });
    await user.type(
      within(fittings).getByRole('spinbutton', { name: 'Tee price in dollars' }),
      '12.5{Enter}',
    );
    const fixtures = screen.getByRole('table', { name: 'Fixtures and equipment prices' });
    await user.type(
      within(fixtures).getByRole('spinbutton', { name: 'Water Closet price in dollars' }),
      '410{Enter}',
    );

    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(lastPut(api)).toMatchObject({
        show_pricing: true,
        fitting_unit_cost: { tee: 12.5 },
        fixture_unit_cost: { water_closet: 410 },
      }),
    );
    expect(lastPut(api)?.materials[0]?.unit_cost_per_ft).toBe(3.25);
  });

  it('turns pricing back off', async () => {
    const { api } = mockProjectServer({ settings: makeSettings({ show_pricing: true }) });
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('switch', { name: PRICING }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(lastPut(api)?.show_pricing).toBe(false));
  });
});

describe('withPrice', () => {
  it('sets a price or removes a blank / zero one', () => {
    expect(withPrice({ tee: 2 }, 'elbow_90', 3)).toEqual({ tee: 2, elbow_90: 3 });
    expect(withPrice({ tee: 2 }, 'tee', null)).toEqual({});
    expect(withPrice({ tee: 2 }, 'tee', 0)).toEqual({});
  });
});
