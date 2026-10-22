import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ProjectSettings } from '@/api/types';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeMeta, makeSettings } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

afterEach(() => {
  vi.unstubAllGlobals();
});

const URL = `/projects/${PROJECT_ID}/settings`;

const DEFAULT_RULES: ProjectSettings['materials'] = [
  {
    system: 'SAN',
    min_size_in: 0,
    max_size_in: 99,
    material: 'PVC DWV Sch 40',
    stick_length_ft: 20,
    unit_cost_per_ft: 0,
  },
  {
    system: 'CW',
    min_size_in: 0,
    max_size_in: 99,
    material: 'Copper Type L',
    stick_length_ft: 20,
    unit_cost_per_ft: 0,
  },
];

function lastPut(api: ReturnType<typeof mockProjectServer>['api']): ProjectSettings | undefined {
  return api.calls.filter((c) => c.method === 'PUT').at(-1)?.body as ProjectSettings | undefined;
}

describe('SettingsTab', () => {
  it('saves edited defaults with a dirty indicator and a toast', async () => {
    const { api } = mockProjectServer({ settings: makeSettings({ materials: DEFAULT_RULES }) });
    const { user } = renderRoute(URL);

    const waste = await screen.findByRole('spinbutton', { name: 'Waste factor' });
    expect(waste).toHaveValue('10');
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();

    await user.clear(waste);
    await user.type(waste, '12.5');
    await user.tab();
    await user.click(screen.getByRole('switch', { name: 'Include existing work in totals' }));

    const bar = screen.getByRole('region', { name: 'Unsaved changes' });
    await user.click(within(bar).getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(lastPut(api)).toMatchObject({ waste_factor_pct: 12.5, include_existing: true }),
    );
    // The whole settings object is sent back (the API replaces it).
    expect(lastPut(api)?.materials).toEqual(DEFAULT_RULES);
    expect(await screen.findByText('Settings saved')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument(),
    );
  });

  it('discards changes', async () => {
    mockProjectServer();
    const { user } = renderRoute(URL);
    const hanger = await screen.findByRole('spinbutton', { name: 'Hanger spacing' });
    await user.clear(hanger);
    await user.type(hanger, '10{Enter}');
    await user.click(screen.getByRole('button', { name: 'Discard' }));
    expect(hanger).toHaveValue('8');
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();
  });

  it('explains that AI assist is off when the server has no API key', async () => {
    mockProjectServer({ llmAvailable: false });
    renderRoute(URL);
    expect(await screen.findByText('AI assist is off for this workspace')).toBeInTheDocument();
    // Plain words first; the server detail waits behind "Details".
    expect(screen.queryByText(/ANTHROPIC_API_KEY/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByRole('switch', { name: 'Use AI assist when analyzing drawings' }),
      ).toBeDisabled(),
    );
  });

  it('says AI assist is turned off, not that the key is missing, under LLM_DISABLED', async () => {
    mockProjectServer(
      { llmAvailable: false },
      {
        'GET /api/meta': () => makeMeta({ llm_available: false, llm_reason: 'disabled_by_server' }),
      },
    );
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'Details for whoever runs the server' }),
    );
    expect(
      await screen.findByText(/turned off on this server \(LLM_DISABLED\)/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/No Anthropic API key is configured/)).not.toBeInTheDocument();
    // LLM_DISABLED applies with or without a key: don't claim one is set.
    expect(screen.queryByText(/An API key is set/)).not.toBeInTheDocument();
  });

  it('names the missing key only when the server says so', async () => {
    mockProjectServer(
      { llmAvailable: false },
      { 'GET /api/meta': () => makeMeta({ llm_available: false, llm_reason: 'no_key' }) },
    );
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'Details for whoever runs the server' }),
    );
    expect(await screen.findByText(/No Anthropic API key is configured/)).toBeInTheDocument();
  });

  it('lets AI assist be switched off when the server supports it', async () => {
    const { api } = mockProjectServer({ llmAvailable: true });
    const { user } = renderRoute(URL);
    const ai = await screen.findByRole('switch', { name: 'Use AI assist when analyzing drawings' });
    await waitFor(() => expect(ai).toBeEnabled());
    expect(ai).toBeChecked();
    expect(screen.queryByText('AI assist is off for this workspace')).not.toBeInTheDocument();
    await user.click(ai);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(lastPut(api)?.use_llm).toBe(false));
  });

  it('edits, reorders and removes material rules', async () => {
    const { api } = mockProjectServer({
      settings: makeSettings({ materials: DEFAULT_RULES, show_pricing: true }),
    });
    const { user } = renderRoute(URL);

    const material = await screen.findByRole('textbox', { name: 'Row 2 material' });
    await user.clear(material);
    await user.type(material, 'Copper Type K');
    const price = screen.getByRole('spinbutton', { name: 'Row 2 price per foot in dollars' });
    await user.type(price, '4.75{Enter}');

    await user.click(screen.getByRole('button', { name: 'Row 2 actions' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Move up' }));
    expect(screen.getByRole('textbox', { name: 'Row 1 material' })).toHaveValue('Copper Type K');

    await user.click(screen.getByRole('button', { name: 'Row 2 actions' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Remove' }));
    expect(screen.queryByRole('textbox', { name: 'Row 2 material' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(lastPut(api)?.materials).toEqual([
        { ...DEFAULT_RULES[1], material: 'Copper Type K', unit_cost_per_ft: 4.75 },
      ]),
    );
  });

  it('blocks saving an incomplete material rule and points at it', async () => {
    const { api } = mockProjectServer({ settings: makeSettings({ materials: DEFAULT_RULES }) });
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Add material' }));
    expect(screen.getByRole('textbox', { name: 'Row 3 material' })).toHaveValue('');

    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Some settings need fixing')).toBeInTheDocument();
    expect(screen.getByText('Enter a material.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Row 3 material' })).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(screen.getByText(/1 field needs fixing/)).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === 'PUT')).toBe(false);
  });

  it('resets materials to the defaults after confirmation', async () => {
    const custom = [{ ...DEFAULT_RULES[0]!, material: 'Cast Iron No-Hub', stick_length_ft: 10 }];
    const { api } = mockProjectServer(
      { settings: makeSettings({ materials: custom }) },
      {
        'PUT /api/projects/:pid/settings': ({ body }) => {
          const sent = body as ProjectSettings;
          return { ...sent, materials: sent.materials.length ? sent.materials : DEFAULT_RULES };
        },
      },
    );
    const { user } = renderRoute(URL);
    expect(await screen.findByRole('textbox', { name: 'Row 1 material' })).toHaveValue(
      'Cast Iron No-Hub',
    );

    await user.click(screen.getByRole('button', { name: 'Reset to defaults' }));
    const dialog = await screen.findByRole('dialog', { name: 'Reset materials to the defaults?' });
    await user.click(within(dialog).getByRole('button', { name: 'Reset materials' }));

    await waitFor(() => expect(lastPut(api)?.materials).toEqual([]));
    expect(await screen.findByText('Materials reset to defaults')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Row 1 material' })).toHaveValue('PVC DWV Sch 40');
    expect(screen.getByRole('textbox', { name: 'Row 2 material' })).toHaveValue('Copper Type L');
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();
  });

  it('asks before leaving with unsaved changes', async () => {
    mockProjectServer();
    const { user, router } = renderRoute(URL);
    const waste = await screen.findByRole('spinbutton', { name: 'Waste factor' });
    await user.clear(waste);
    await user.type(waste, '15{Enter}');

    await user.click(screen.getByRole('link', { name: 'Takeoff' }));
    const dialog = await screen.findByRole('dialog', { name: 'Leave without saving?' });
    await user.click(within(dialog).getByRole('button', { name: 'Keep editing' }));
    expect(router.state.location.pathname).toBe(URL);
    expect(waste).toHaveValue('15');

    await user.click(screen.getByRole('link', { name: 'Takeoff' }));
    await user.click(
      within(await screen.findByRole('dialog', { name: 'Leave without saving?' })).getByRole(
        'button',
        { name: 'Discard changes' },
      ),
    );
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/takeoff`),
    );
  });
});
