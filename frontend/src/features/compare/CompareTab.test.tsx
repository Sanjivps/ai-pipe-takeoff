import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { renderRoute } from '@/test/utils';

import { makeBenchmark, makeComparison } from './testData';
import type { BenchmarkDetail, BenchmarkUpdate } from './types';

const URL = `/projects/${PROJECT_ID}/compare`;

function server({
  benchmarks = [makeBenchmark()],
  comparison = makeComparison(),
  extra = {},
}: {
  benchmarks?: BenchmarkDetail[];
  comparison?: ReturnType<typeof makeComparison> | { status: number; body: unknown };
  extra?: Parameters<typeof mockProjectServer>[1];
} = {}) {
  const state = { benchmarks: [...benchmarks] };
  const mock = mockProjectServer(
    {},
    {
      'GET /api/projects/:pid/benchmarks': () => state.benchmarks,
      'GET /api/benchmarks/:id': ({ params }) =>
        state.benchmarks.find((b) => b.id === params.id) ?? {
          status: 404,
          body: { detail: 'Manual takeoff not found' },
        },
      'GET /api/benchmarks/:id/comparison': () => comparison,
      'PATCH /api/benchmarks/:id': ({ params, body }) => {
        const b = state.benchmarks.find((x) => x.id === params.id)!;
        const patch = body as BenchmarkUpdate;
        const next = {
          ...b,
          ...(patch.settings ? { settings: patch.settings } : {}),
          ...(patch.mapping ? { mapping: patch.mapping } : {}),
        };
        state.benchmarks = state.benchmarks.map((x) => (x.id === next.id ? next : x));
        return next;
      },
      'DELETE /api/benchmarks/:id': ({ params }) => {
        state.benchmarks = state.benchmarks.filter((b) => b.id !== params.id);
        return { status: 204 };
      },
      ...extra,
    },
  );
  return { ...mock, state };
}

describe('CompareTab', () => {
  it('offers an upload first and shows the comparison once the file is read', async () => {
    const uploaded = makeBenchmark({ id: 'b9', name: 'Estimator B' });
    const { api, state } = server({
      benchmarks: [],
      extra: {
        'POST /api/projects/:pid/benchmarks': () => {
          state.benchmarks = [uploaded];
          return { status: 201, body: uploaded };
        },
      },
    });
    const { container } = renderRoute(URL);

    expect(await screen.findByText(/Drop the manual takeoff here/)).toBeInTheDocument();
    expect(screen.getByText('What gets compared')).toBeInTheDocument();
    screen.getByRole('button', { name: /Drop the manual takeoff here/ }).focus();
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, {
      target: { files: [new File(['a,b'], 'manual.csv', { type: 'text/csv' })] },
    });

    expect(await screen.findByText('Estimator B')).toBeInTheDocument();
    // The keyboard user lands on the takeoff the toast is about, not on <body>.
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 3, name: /^Estimator B/ })).toHaveFocus(),
    );
    expect(
      api.calls.some(
        (c) => c.method === 'POST' && c.path === `/api/projects/${PROJECT_ID}/benchmarks`,
      ),
    ).toBe(true);
    expect(await screen.findByRole('heading', { name: 'Pipe by system' })).toBeInTheDocument();
    expect(screen.getByText('Manual takeoff added')).toBeInTheDocument();
    expect(screen.getByText('8 spreadsheet rows compared, 2 left out.')).toBeInTheDocument();
  });

  it('warns, without a success toast, when nothing in the file could be compared', async () => {
    const unread = makeBenchmark({
      id: 'b9',
      name: 'notes',
      filename: 'notes.txt',
      warnings: ['No worksheet with a quantity column was found.'],
      stats: {
        ...makeBenchmark().stats,
        compared: 0,
        not_compared: 0,
        by_category: {},
        not_compared_by_reason: {},
      },
    });
    const { state } = server({
      benchmarks: [],
      extra: {
        'POST /api/projects/:pid/benchmarks': () => {
          state.benchmarks = [unread];
          return { status: 201, body: unread };
        },
      },
    });
    const { user, container } = renderRoute(URL);
    await screen.findByText(/Drop the manual takeoff here/);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    await user.upload(input, new File(['hello'], 'notes.txt', { type: 'text/plain' }));

    expect(
      await screen.findByText('Nothing compared yet. Choose the quantity column in Check columns.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Manual takeoff added')).toBeInTheDocument();
    expect(screen.queryByText(/0 spreadsheet rows compared\./)).not.toBeInTheDocument();
    expect(await screen.findByText('Check how the spreadsheet was read')).toBeInTheDocument();
  });

  it('shows totals, statuses and traceability', async () => {
    server();
    const { router, user } = renderRoute(URL);

    expect(await screen.findByText('Estimator A')).toBeInTheDocument();
    expect(
      screen.getByText(/8 spreadsheet rows compared · 2 left out: 1 subtotal row, 1 insulation/),
    ).toBeInTheDocument();
    const table = await screen.findByRole('table', { name: 'Comparison lines' });
    expect(within(table).getByText('Under')).toBeInTheDocument();
    expect(within(table).getByText('Only in manual')).toBeInTheDocument();
    expect(within(table).getByText('Only in takeoff')).toBeInTheDocument();
    expect(within(table).getByText('−31.3%')).toBeInTheDocument();
    expect(within(table).getByText('Floor Drain')).toBeInTheDocument();

    const show = within(table).getByRole('link', { name: 'Show 3" Vent on the drawing' });
    expect(show.getAttribute('href')).toBe(
      `/projects/${PROJECT_ID}/sheets/s1?highlight=pipe1&label=3%22+Vent&from=compare&ref=b1`,
    );
    expect(router.state.location.pathname).toBe(URL);

    // "Where" opens the sheets and spreadsheet rows behind a row.
    await user.click(
      within(table).getByRole('button', { name: /^Where 3" Vent comes from: P1\.0A$/ }),
    );
    const where = await screen.findByRole('dialog', { name: 'Where 3" Vent comes from' });
    expect(within(where).getByText('Takeoff')).toBeInTheDocument();
    expect(where).toHaveTextContent(/P1\.0A100(\.0)? LF/);
    expect(within(where).queryByText('Manual takeoff')).toBeNull();
    await user.keyboard('{Escape}');

    // Statuses are not tab stops; the Status header explains them all once.
    expect(table.querySelectorAll('[tabindex="0"]:not(button):not(a)')).toHaveLength(0);
    await user.click(within(table).getByRole('button', { name: 'What the statuses mean' }));
    const help = await screen.findByRole('dialog', { name: 'What the statuses mean' });
    expect(help).toHaveTextContent('Only in manualOnly in the manual takeoff');
    expect(help).toHaveTextContent('Within tolerance');
  });

  it('names row differences on a category whose total matches', async () => {
    server();
    renderRoute(URL);
    const totals = await screen.findByLabelText('Takeoff compared with the manual takeoff');
    // Pipe: 198.2 vs 198 LF is within tolerance, but 2 of its 3 lines differ.
    expect(totals).toHaveTextContent(/Pipe2 differences/);
  });

  it('sets difference figures in ink and leaves the colour to the status badges', async () => {
    const base = makeComparison();
    server({
      comparison: {
        ...base,
        systems: [
          {
            ...base.systems[1]!,
            ours: 150.6,
            theirs: 98,
            difference: 52.6,
            difference_pct: 53.7,
            status: 'over',
          },
        ],
        categories: [
          {
            ...base.categories[0]!,
            ours: 160.4,
            theirs: 198.2,
            difference: -37.8,
            difference_pct: -19.1,
            status: 'under',
          },
          {
            ...base.categories[1]!,
            ours: 12,
            theirs: 1,
            difference: 11,
            difference_pct: 1100,
            status: 'over',
          },
        ],
      },
    });
    renderRoute(URL);
    const totals = await screen.findByLabelText('Takeoff compared with the manual takeoff');

    const pipePct = within(totals).getByText('−19.1%');
    expect(pipePct).toHaveClass('text-ink', 'font-medium');
    expect(pipePct).not.toHaveClass('text-warning-fg');
    expect(within(totals).getByText('Under')).toHaveClass('text-warning-fg');

    // A small count leads with the count, not "+1,100.0%".
    const valves = within(totals).getByText('+11 EA');
    expect(valves).toHaveClass('text-ink');
    expect(within(totals).queryByText('+1,100.0%')).toBeNull();

    const strip = screen.getByRole('region', { name: 'Pipe by system' });
    const ventPct = within(strip).getByText('+53.7%');
    expect(ventPct).toHaveClass('text-ink');
    expect(ventPct).not.toHaveClass('text-warning-fg');
  });

  it('filters the lines', async () => {
    server();
    const { user } = renderRoute(URL);
    await screen.findByText('Floor Drain');

    await user.click(screen.getByRole('radio', { name: 'Only in manual (1)' }));
    expect(screen.getByText('3/4" Valve')).toBeInTheDocument();
    expect(screen.queryByText('Floor Drain')).not.toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'All (5)' }));
    await user.type(
      screen.getByRole('textbox', { name: 'Search the comparison' }),
      'nothing like this',
    );
    expect(screen.getByText(/No lines match these filters/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(screen.getByText('Floor Drain')).toBeInTheDocument();
  });

  it('lists rows not compared, the acceptance checklist and the correction effort', async () => {
    server();
    const { user } = renderRoute(URL);
    // Opens by itself when a line needs a look.
    const notCompared = await screen.findByRole('button', { name: /Rows not compared \(2\)/ });
    expect(notCompared).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('MISC PARTS')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Acceptance checklist/ }));
    expect(screen.getByText('Total pipe length')).toBeInTheDocument();
    expect(screen.getByText('Met')).toBeInTheDocument();
    expect(screen.getByText('Not met')).toBeInTheDocument();
    expect(screen.getByText('To confirm')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Correction effort/ }));
    expect(screen.getByText('From the items as they are now.')).toBeInTheDocument();
  });

  it('edits the acceptance thresholds', async () => {
    const { api } = server();
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: /Acceptance checklist/ }));
    await user.click(screen.getByRole('button', { name: 'Edit thresholds' }));
    const dialog = await screen.findByRole('dialog', { name: 'Acceptance thresholds' });
    const field = within(dialog).getByRole('spinbutton', { name: 'Total pipe length' });
    await user.clear(field);
    await user.type(field, '2{Enter}');
    await user.click(within(dialog).getByRole('button', { name: 'Save thresholds' }));
    await waitFor(() => {
      const patch = api.calls.find((c) => c.method === 'PATCH');
      expect((patch?.body as BenchmarkUpdate).settings).toMatchObject({
        accept_total_lf_pct: 2,
        accept_system_lf_pct: 5,
        pipe_tolerance_pct: 5,
      });
    });
  });

  it('saves tolerances', async () => {
    const { api } = server();
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: /^Tolerances/ }));
    const field = screen.getByRole('spinbutton', { name: 'Pipe length tolerance in percent' });
    await user.clear(field);
    await user.type(field, '10{Enter}');
    await user.click(screen.getByRole('radio', { name: 'Leave out' }));
    await user.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      const patch = api.calls.find((c) => c.method === 'PATCH');
      expect((patch?.body as BenchmarkUpdate).settings).toMatchObject({
        pipe_tolerance_pct: 10,
        include_existing: false,
        fixture_tolerance_pct: 0,
      });
    });
  });

  it('edits the column mapping', async () => {
    const { api } = server();
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'More actions for this manual takeoff' }),
    );
    await user.click(await screen.findByRole('menuitem', { name: 'Check columns…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Check the columns' });
    expect(within(dialog).getByText('COPPER')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('combobox', { name: 'Column B holds' }));
    await user.click(await screen.findByRole('option', { name: 'Material' }));
    await user.click(within(dialog).getByRole('button', { name: 'Save and compare' }));

    await waitFor(() => {
      const patch = api.calls.find((c) => c.method === 'PATCH');
      expect((patch?.body as BenchmarkUpdate).mapping?.[0]?.columns).toEqual({
        description: 0,
        material: 1,
        quantity: 2,
        unit: 3,
      });
    });
  });

  it('blocks saving a mapping without a quantity column', async () => {
    server();
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'More actions for this manual takeoff' }),
    );
    await user.click(await screen.findByRole('menuitem', { name: 'Check columns…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Check the columns' });
    await user.click(within(dialog).getByRole('combobox', { name: 'Column C holds' }));
    await user.click(await screen.findByRole('option', { name: 'Not used' }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent(/quantities/);
    expect(within(dialog).getByRole('button', { name: 'Save and compare' })).toBeDisabled();
  });

  it('previews the comparison report in a sandboxed frame', async () => {
    server({
      extra: {
        'GET /api/benchmarks/:id/report': {
          status: 200,
          body: '<!doctype html><h1>Feasibility report — Riverside MOB</h1>',
          headers: { 'content-type': 'text/html' },
        },
      },
    });
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Open comparison report' }));
    const frame = await screen.findByTitle('Comparison report');
    await waitFor(() =>
      expect(frame.getAttribute('srcdoc')).toContain('Feasibility report — Riverside MOB'),
    );
    expect(frame.getAttribute('sandbox')).toBe('');
  });

  it('shows pipe by system in linear feet to one decimal, as in the rows table', async () => {
    const base = makeComparison();
    const gas = {
      ...base.systems[0]!,
      key: 'GAS',
      label: 'Natural Gas',
      ours: 5.55,
      theirs: 6,
      difference: -0.45,
      difference_pct: -7.5,
      status: 'under' as const,
    };
    server({ comparison: { ...base, systems: [gas] } });
    renderRoute(URL);
    const strip = await screen.findByRole('region', { name: 'Pipe by system' });
    const row = within(strip).getByText('Natural Gas').closest<HTMLElement>('div.grid')!;
    expect(within(row).getByText('5.6')).toBeInTheDocument();
    expect(within(row).getByText('6.0')).toBeInTheDocument();
    expect(within(row).getByText('−7.5%')).toBeInTheDocument();
  });

  it('deletes a manual takeoff', async () => {
    const { api } = server();
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'More actions for this manual takeoff' }),
    );
    await user.click(await screen.findByRole('menuitem', { name: 'Delete manual takeoff…' }));
    await user.click(await screen.findByRole('button', { name: 'Delete manual takeoff' }));
    await waitFor(() => expect(api.calls.some((c) => c.method === 'DELETE')).toBe(true));
    expect(await screen.findByText(/Drop the manual takeoff here/)).toBeInTheDocument();
  });

  it('says when the comparison fails', async () => {
    server({ comparison: { status: 500, body: { detail: 'Boom' } } });
    renderRoute(URL);
    expect(await screen.findByText('Couldn’t compare the takeoffs')).toBeInTheDocument();
  });

  it('switches between manual takeoffs', async () => {
    const second = makeBenchmark({ id: 'b2', name: 'Estimator C', filename: 'c.xlsx' });
    server({ benchmarks: [makeBenchmark(), second] });
    const { user, router } = renderRoute(URL);
    await screen.findByText('Estimator A');
    await user.click(screen.getByRole('combobox', { name: 'Manual takeoff' }));
    await user.click(await screen.findByRole('option', { name: /Estimator C/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?takeoff=b2'));
    expect(await screen.findByText('c.xlsx')).toBeInTheDocument();
  });
});
