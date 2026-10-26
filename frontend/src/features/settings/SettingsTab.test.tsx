import { fireEvent, screen, waitFor, within } from '@testing-library/react';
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
    expect(await screen.findByText('AI assist is off on this server')).toBeInTheDocument();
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
    expect(screen.queryByText('AI assist is off on this server')).not.toBeInTheDocument();
    // says what the AI is actually asked to read (the label-review assist is never called)
    expect(screen.getByText(/title block of scanned or unclear sheets/)).toBeInTheDocument();
    expect(screen.queryByText(/double-checks pipe labels/)).not.toBeInTheDocument();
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
  describe('section list follows the scroll', () => {
    // Section tops in page coordinates (below the project header, KPIs and tabs at the top).
    const PAGE_TOPS: Record<string, number> = {
      defaults: 455,
      ai: 760,
      materials: 960,
      specs: 1400,
      vertical: 1700,
      couplings: 2050,
      hangers: 2300,
      template: 2500,
      pricing: 2800,
    };
    const PAGE_HEIGHT = 3100;

    function scrollTo(y: number) {
      Object.defineProperty(window, 'scrollY', { configurable: true, value: y });
      fireEvent.scroll(window);
    }

    function current() {
      const nav = screen.getByRole('navigation', { name: 'Settings sections' });
      return within(nav)
        .getAllByRole('link')
        .find((a) => a.getAttribute('aria-current') === 'location')?.textContent;
    }

    async function setup() {
      const rect = vi
        .spyOn(Element.prototype, 'getBoundingClientRect')
        .mockImplementation(function (this: Element) {
          const key = (this as HTMLElement).dataset?.settingsSection;
          const top = key ? (PAGE_TOPS[key] ?? 0) - window.scrollY : 0;
          return DOMRect.fromRect({ x: 0, y: top, width: 800, height: 200 });
        });
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
      Object.defineProperty(document.documentElement, 'scrollHeight', {
        configurable: true,
        value: PAGE_HEIGHT,
      });
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
      mockProjectServer();
      const utils = renderRoute(URL);
      await screen.findByRole('spinbutton', { name: 'Waste factor' });
      return { ...utils, rect };
    }

    afterEach(() => {
      vi.restoreAllMocks();
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
      // Back to jsdom's own (prototype) scrollHeight.
      delete (document.documentElement as { scrollHeight?: number }).scrollHeight;
    });

    it('highlights the first section again after scrolling back to the very top', async () => {
      await setup();
      scrollTo(PAGE_TOPS.couplings! - 100);
      await waitFor(() => expect(current()).toBe('Couplings'));
      scrollTo(0);
      await waitFor(() => expect(current()).toBe('Takeoff defaults'));
    });

    it('highlights the last section at the bottom of the page', async () => {
      await setup();
      scrollTo(PAGE_HEIGHT - 900);
      await waitFor(() => expect(current()).toBe('Pricing'));
    });

    it('keeps a clicked section highlighted while the scroll it started settles', async () => {
      const { user } = await setup();
      const nav = screen.getByRole('navigation', { name: 'Settings sections' });
      await user.click(within(nav).getByRole('link', { name: 'Pricing' }));
      expect(current()).toBe('Pricing');
      // Pricing is short and never reaches the line: on its own the scroll position would
      // make Couplings current (its top is above the line at 2000).
      for (const y of [600, 1200, 1800, 2000]) scrollTo(y);
      await new Promise((r) => setTimeout(r, 50));
      expect(current()).toBe('Pricing');
    });
  });
});
