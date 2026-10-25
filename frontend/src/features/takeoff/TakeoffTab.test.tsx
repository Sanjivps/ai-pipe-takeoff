import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest';

import type { Takeoff, TakeoffLine } from '@/api/types';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeDocument, makeSheet, makeTakeoff } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

const URL = `/projects/${PROJECT_ID}/takeoff`;

function line(overrides: Partial<TakeoffLine>): TakeoffLine {
  return {
    category: 'pipe',
    system: 'SAN',
    system_name: 'Sanitary / Waste',
    description: '4" PVC DWV Sch 40 — Sanitary / Waste',
    item_type: null,
    size_in: 4,
    size_label: '4"',
    size2_label: null,
    material: 'PVC DWV Sch 40',
    quantity: 100,
    unit: 'LF',
    waste_pct: 10,
    quantity_with_waste: 110,
    sticks: 6,
    unit_cost: null,
    extended_cost: null,
    existing: false,
    sheets: ['P1.0A'],
    by_sheet: {},
    tag: null,
    item_refs: [],
    ...overrides,
  };
}

function takeoff(overrides: Partial<Takeoff> = {}): Takeoff {
  return makeTakeoff({
    project_id: PROJECT_ID,
    lines: [
      line({
        description: '2" PVC DWV Sch 40 — Sanitary / Waste',
        size_label: '2"',
        quantity: 50,
        quantity_with_waste: 55,
        sticks: 3,
      }),
      line({
        quantity: 100,
        quantity_with_waste: 110,
        sticks: 6,
        sheets: ['P1.0A', 'P1.0B', 'P1.1', 'P2.0'],
      }),
      line({
        system: 'VENT',
        system_name: 'Vent',
        description: '2" PVC DWV Sch 40 — Vent',
        size_label: '2"',
        quantity: 40,
        quantity_with_waste: 44,
        sticks: 3,
      }),
      line({
        category: 'fitting',
        description: '4" 90° Elbow — Sanitary / Waste',
        material: null,
        unit: 'EA',
        quantity: 12,
        quantity_with_waste: 12,
        waste_pct: 0,
        sticks: null,
      }),
      line({
        category: 'fixture',
        system: null,
        system_name: null,
        description: 'Water Closet (WC)',
        size_label: null,
        material: null,
        unit: 'EA',
        quantity: 6,
        quantity_with_waste: 6,
        waste_pct: 0,
        sticks: null,
      }),
    ],
    summary: {
      total_pipe_ft: 190,
      total_pipe_ft_with_waste: 209,
      fittings: 12,
      fixtures: 6,
      couplings: 0,
      by_system_ft: { SAN: 150, VENT: 40 },
      total_cost: null,
    },
    // The server's wording (backend/app/takeoff/compute.py), most important first.
    warnings: [
      '3 items are still flagged for review (P1.0A: 2, P1.0B: 1). Open the sheet and check them before you export.',
      '1 sheet in the takeoff is not marked reviewed yet (P1.0B).',
      'P1.0B: 21 pipe runs are in not-to-scale views (risers, details) and have no length.',
    ],
    sheets_included: ['P1.0A', 'P1.0B'],
    ...overrides,
  });
}

const sheets = [
  makeSheet({ id: 's1', sheet_number: 'P1.0A', title: 'PLUMBING PLAN', reviewed: true }),
  makeSheet({ id: 's2', sheet_number: 'P1.0B', title: 'PLUMBING PLAN - AREA B' }),
  makeSheet({ id: 's3', sheet_number: 'MP1.0', sheet_type: 'legend', included: false }),
];

/** jsdom has no object URLs or downloads; the export path needs both. */
let anchorClick: MockInstance<() => void>;

beforeEach(() => {
  Object.assign(globalThis.URL, {
    createObjectURL: vi.fn(() => 'blob:export'),
    revokeObjectURL: vi.fn(),
  });
  anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** A headline figure of the summary card, by its label. */
const tile = (label: string) =>
  within(screen.getByLabelText('Takeoff totals')).getByText(label).closest('dt')!.parentElement!;

/** Expand a "Before you export" row and return what it reveals. */
async function expandCheck(user: { click: (el: Element) => Promise<void> }, name: RegExp) {
  const checks = screen.getByRole('region', { name: 'Before you export' });
  const button = within(checks).getByRole('button', { name });
  await user.click(button);
  return document.getElementById(button.getAttribute('aria-controls')!)!;
}

describe('TakeoffTab', () => {
  it('summarizes the takeoff', async () => {
    mockProjectServer({ sheets, takeoff: takeoff() });
    renderRoute(URL);

    expect(await screen.findByRole('heading', { name: 'Takeoff' })).toBeInTheDocument();
    await screen.findByLabelText('Takeoff totals');
    expect(tile('With waste')).toHaveTextContent('209 LF190 LF measured + 10% waste');
    // The project header shows measured pipe, fittings, fixtures and review progress: the
    // takeoff card doesn't repeat them. No couplings or vertical pipe here: no such figures.
    const totals = within(screen.getByLabelText('Takeoff totals'));
    for (const label of [
      'Measured pipe',
      'Fittings',
      'Fixtures',
      'Sheets reviewed',
      'Couplings',
      'Vertical pipe',
    ]) {
      expect(totals.queryByText(label)).toBeNull();
    }
    // Nothing changed since the tab opened: no figure is highlighted as changed.
    expect(screen.getByLabelText('Takeoff totals').querySelector('.flash-change')).toBeNull();
    expect(screen.getByRole('region', { name: 'Not approved yet' })).toBeInTheDocument();

    const bars = screen.getByRole('region', { name: 'Measured pipe by system' });
    expect(
      within(bars)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Sanitary / Waste150 LF', 'Vent40 LF']);

    // Warnings are grouped by what to do, each with its fix.
    const checks = screen.getByRole('region', { name: 'Before you export' });
    expect(within(checks).getByText('3 to check')).toBeInTheDocument();
    expect(
      within(checks)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual([
      '3 items need reviewStart review',
      '1 sheet not reviewedShow sheets',
      'Pipe with no lengthOpen P1.0B',
    ]);
  });

  it('shows vertical pipe and couplings when the takeoff has them', async () => {
    const base = takeoff();
    mockProjectServer({
      sheets,
      takeoff: {
        ...base,
        lines: [
          ...base.lines,
          line({
            item_type: 'riser',
            description: '4" PVC DWV Sch 40 — Sanitary / Waste — vertical (risers)',
            quantity: 30,
            quantity_with_waste: 33,
          }),
          line({
            category: 'fitting',
            item_type: 'coupling',
            description: '4" Coupling (No-hub cast iron) — Sanitary / Waste',
            material: 'Cast iron no-hub',
            unit: 'EA',
            quantity: 14,
            quantity_with_waste: 14,
            waste_pct: 0,
            sticks: null,
            basis: '130 LF in 10 ft sticks = 14 joints',
          }),
        ],
        summary: {
          ...base.summary,
          total_pipe_ft: 220,
          total_pipe_ft_with_waste: 242,
          couplings: 14,
        },
      },
    });
    const { user } = renderRoute(URL);
    await screen.findByLabelText('Takeoff totals');
    expect(tile('With waste')).toHaveTextContent('242 LF220 LF measured + 10% waste');
    expect(tile('Vertical pipe')).toHaveTextContent('30 LFRisers, included in measured pipe');
    expect(tile('Couplings')).toHaveTextContent('14 EAWorked out per material');

    // Computed couplings are listed apart, so each total matches the project's figures:
    // Total fittings = summary.fittings (12), Total couplings = summary.couplings (14).
    const table = screen.getByRole('table');
    expect(
      within(table)
        .getAllByRole('rowheader')
        .map((h) => h.textContent)
        .filter((t) => /line/.test(t ?? '')),
    ).toEqual(['Pipe4 lines', 'Fittings1 line', 'Couplings1 line', 'Fixtures1 line']);
    const rows = within(table)
      .getAllByRole('row')
      .map((r) => r.textContent ?? '');
    expect(rows).toContainEqual(expect.stringContaining('Total fittings12EA'));
    expect(rows).toContainEqual(expect.stringContaining('Total couplings14EA'));

    // The derivation is one line under the item; the sheets popover shows it in full.
    expect(within(table).getByText('130 LF in 10 ft sticks = 14 joints')).toBeInTheDocument();
    await user.click(within(table).getByRole('button', { name: /^Sheets for .*Coupling/ }));
    const popover = await screen.findByRole('dialog', { name: /by sheet$/ });
    expect(within(popover).getByText('How this was worked out')).toBeInTheDocument();
  });

  it('totals what still needs data: pipe in LF, else the lines', async () => {
    const base = takeoff();
    const unsized = line({
      description: 'Pipe — Unclassified',
      system: 'UNKNOWN',
      quantity: 25,
      quantity_with_waste: 27.5,
      needs_data: 'no system',
    });
    mockProjectServer({
      sheets,
      takeoff: {
        ...base,
        lines: [...base.lines, unsized],
        summary: {
          ...base.summary,
          confirmed_pipe_ft: 190,
          needs_data_pipe_ft: 25,
          needs_data_lines: 1,
        },
      },
    });
    renderRoute(URL);
    await screen.findByLabelText('Takeoff totals');
    expect(tile('Needs data')).toHaveTextContent('25 LF190 LF confirmed; 1 line to complete');
    expect(screen.getByText('Needs data: no system')).toBeInTheDocument();
  });

  it('counts lines that need data when all the pipe is confirmed', async () => {
    const base = takeoff();
    mockProjectServer({
      sheets,
      takeoff: {
        ...base,
        summary: {
          ...base.summary,
          confirmed_pipe_ft: 190,
          needs_data_pipe_ft: 0,
          needs_data_lines: 2,
        },
      },
    });
    renderRoute(URL);
    await screen.findByLabelText('Takeoff totals');
    expect(tile('Needs data')).toHaveTextContent('2 linesAll measured pipe confirmed');
  });

  it('narrows the table to one system from the bars', async () => {
    mockProjectServer({ sheets, takeoff: takeoff() });
    const { user } = renderRoute(URL);
    const bars = await screen.findByRole('region', { name: 'Measured pipe by system' });
    await user.click(within(bars).getByRole('button', { name: /Vent/ }));
    expect(within(bars).getByRole('button', { name: /Vent/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    const rowgroups = within(screen.getByRole('table'))
      .getAllByRole('rowheader')
      .map((h) => h.textContent);
    expect(rowgroups).toEqual(['Pipe1 line', 'Vent']);
    await user.click(screen.getByRole('button', { name: 'Clear the system filter (Vent)' }));
    expect(within(screen.getByRole('table')).getAllByRole('rowheader')).toHaveLength(6);
  });

  it('links the sheets its warnings name', async () => {
    mockProjectServer({ sheets, takeoff: takeoff() });
    const { user } = renderRoute(URL);
    const checks = await screen.findByRole('region', { name: 'Before you export' });
    // The quick fixes: the sheet of the first item that needs review, and the sheets still to review.
    expect(within(checks).getByRole('link', { name: 'Start review' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s1?review=1`,
    );
    expect(within(checks).getByRole('link', { name: 'Show sheets' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets?review=1`,
    );
    const flagged = await expandCheck(user, /need review/);
    const unreviewed = await expandCheck(user, /sheet not reviewed/);
    const unscaled = await expandCheck(user, /with no length/);

    // Flagged items open the sheet on its review list.
    expect(within(flagged).getByRole('link', { name: 'P1.0A' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s1?review=1`,
    );
    expect(within(flagged).getByRole('link', { name: 'P1.0B' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s2?review=1`,
    );
    // Unreviewed sheets: the sheet, and the Sheets tab filtered to what needs review.
    expect(within(unreviewed).getByRole('link', { name: 'P1.0B' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s2`,
    );
    expect(within(unscaled).getByRole('link', { name: 'P1.0B' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s2`,
    );
    // Numbers inside other words aren't links ("P1.0A: 2" links P1.0A only).
    expect(within(flagged).getAllByRole('link')).toHaveLength(2);
  });

  it('tells apart sheets that share a number by their file', async () => {
    mockProjectServer({
      documents: [
        makeDocument({ id: 'a', project_id: PROJECT_ID, filename: 'Set rev A.pdf' }),
        makeDocument({ id: 'b', project_id: PROJECT_ID, filename: 'Set rev B.pdf' }),
      ],
      sheets: [
        makeSheet({ id: 'sa', document_id: 'a', sheet_number: 'P1.0A', title: 'PLUMBING PLAN' }),
        makeSheet({ id: 'sb', document_id: 'b', sheet_number: 'P1.0A', title: 'PLUMBING PLAN' }),
      ],
      takeoff: takeoff({
        warnings: [
          'Sheet P1.0A is included 2 times (in Set rev A.pdf, Set rev B.pdf), so its quantities are counted 2 times. Turn off In takeoff on the copy you don’t need on the Sheets tab.',
          'P1.0A (Set rev B.pdf) has no scale. Set the sheet scale before measuring pipe.',
        ],
        sheets_included: ['P1.0A (Set rev A.pdf)', 'P1.0A (Set rev B.pdf)'],
        lines: [
          line({
            sheets: ['P1.0A (Set rev A.pdf)', 'P1.0A (Set rev B.pdf)'],
            by_sheet: { 'P1.0A (Set rev A.pdf)': 50, 'P1.0A (Set rev B.pdf)': 50 },
          }),
        ],
      }),
    });
    const { user } = renderRoute(URL);
    await screen.findByRole('region', { name: 'Before you export' });
    const repeated = await expandCheck(user, /counted more than once/);
    const unscaled = await expandCheck(user, /needs its scale/);
    expect(within(unscaled).getByRole('link', { name: 'P1.0A (Set rev B.pdf)' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/sb`,
    );
    expect(within(repeated).getByRole('link', { name: 'the Sheets tab' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets`,
    );
    // The table's narrow Sheets column lists the number once (its popover names both files).
    const row = within(screen.getByRole('table'))
      .getAllByRole('row')
      .find((r) => r.textContent?.startsWith('Pipe4"'));
    expect(row?.textContent).toMatch(/P1\.0A$/);

    await user.click(screen.getByRole('button', { name: 'Sheets: All included sheets (2)' }));
    const panel = await screen.findByRole('dialog', { name: 'Sheets in the takeoff' });
    expect(within(panel).getByRole('checkbox', { name: /Set rev A\.pdf/ })).toBeInTheDocument();
    expect(within(panel).getByRole('checkbox', { name: /Set rev B\.pdf/ })).toBeInTheDocument();
  });

  it('groups lines by category and system with subtotals', async () => {
    mockProjectServer({ sheets, takeoff: takeoff() });
    const { user } = renderRoute(URL);
    const table = await screen.findByRole('table');

    const rowgroups = within(table)
      .getAllByRole('rowheader')
      .map((h) => h.textContent);
    expect(rowgroups).toEqual([
      'Pipe3 lines',
      'Sanitary / Waste',
      'Vent',
      'Fittings1 line',
      'Sanitary / Waste',
      'Fixtures1 line',
    ]);

    const rows = within(table)
      .getAllByRole('row')
      .map((r) => r.textContent ?? '');
    // The item (size, material and system have their own columns), size, material, qty,
    // unit, with waste, sticks; counted items leave waste and sticks blank.
    expect(rows).toContainEqual(expect.stringMatching(/^Pipe4"PVC DWV Sch 40100\.0LF110\.06/));
    expect(rows).toContainEqual(expect.stringMatching(/^90° Elbow4"—12EAP1\.0A$/));
    expect(rows).toContainEqual(expect.stringContaining('Sanitary / Waste subtotal150.0LF165.09'));
    expect(rows).toContainEqual(expect.stringContaining('Measured pipe190LF20912'));
    expect(rows).toContainEqual(expect.stringContaining('Total fixtures6EA'));
    // Sheet lists are shortened to two labels plus a count, and open the full list.
    expect(rows).toContainEqual(expect.stringContaining('P1.0A, P1.0B +2'));
    // Named by the line's full description, so each button reads apart from the others.
    const sheetsButton = within(table).getByRole('button', {
      name: /^Sheets for 4" .*— Sanitary \/ Waste: P1\.0A, P1\.0B \+2$/,
    });
    await user.click(sheetsButton);
    const bySheet = await screen.findByRole('dialog', {
      name: /^4" .*— Sanitary \/ Waste by sheet$/,
    });
    expect(within(bySheet).getByText('Pipe by sheet')).toBeInTheDocument();
    expect(bySheet).toHaveTextContent('P1.0A, P1.0B, P1.1, P2.0');
    await user.keyboard('{Escape}');
    // One tab stop per control: no focusable spans or paragraphs in the table.
    expect(table.querySelectorAll('[tabindex="0"]:not(button):not(a)')).toHaveLength(0);
    // No price columns without prices.
    expect(within(table).queryByRole('columnheader', { name: 'Extended' })).not.toBeInTheDocument();

    // A category collapses to its total.
    await user.click(within(table).getByRole('button', { name: /^Pipe 3 lines/ }));
    const collapsed = within(table)
      .getAllByRole('row')
      .map((r) => r.textContent ?? '');
    expect(collapsed).not.toContainEqual(expect.stringContaining('Sanitary / Waste subtotal150'));
    expect(collapsed).toContainEqual(expect.stringContaining('Measured pipe190LF20912'));
  });

  it('shows price columns when the takeoff is priced', async () => {
    const priced = takeoff();
    priced.lines = priced.lines.map((l, i) =>
      i === 0 ? { ...l, unit_cost: 2.5, extended_cost: 137.5 } : l,
    );
    priced.summary = { ...priced.summary, total_cost: 137.5 };
    mockProjectServer({ sheets, takeoff: priced });
    renderRoute(URL);
    const table = await screen.findByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Extended' })).toBeInTheDocument();
    expect(tile('Priced material')).toHaveTextContent('$138');
    expect(within(table).getAllByText('$137.50').length).toBeGreaterThan(0);
  });

  it('refetches with existing pipe and a sheet filter', async () => {
    const { api } = mockProjectServer({ sheets, takeoff: takeoff() });
    const { user } = renderRoute(URL);
    await screen.findByRole('table');

    await user.click(screen.getByRole('switch', { name: 'Include existing work' }));
    await waitFor(() =>
      expect(
        api.calls.some(
          (c) => c.path.endsWith('/takeoff') && c.query.get('include_existing') === 'true',
        ),
      ).toBe(true),
    );

    await user.click(screen.getByRole('button', { name: 'Sheets: All included sheets (2)' }));
    const panel = await screen.findByRole('dialog', { name: 'Sheets in the takeoff' });
    expect(within(panel).queryByText('MP1.0')).not.toBeInTheDocument();
    await user.click(within(panel).getByRole('checkbox', { name: /P1.0B/ }));
    await waitFor(() =>
      expect(
        api.calls.some(
          (c) =>
            c.path.endsWith('/takeoff') &&
            c.query.get('sheet_ids') === 's1' &&
            c.query.get('include_existing') === 'true',
        ),
      ).toBe(true),
    );
    // The last selected sheet can't be cleared (an empty filter would mean "all").
    expect(within(panel).getByRole('checkbox', { name: /P1.0A/ })).toBeDisabled();
    // The header counts the sheets the filtered takeoff is built from.
    expect(screen.getByText('1 sheet')).toBeInTheDocument();
  });

  it('downloads exports with the current filters', async () => {
    const { api } = mockProjectServer(
      { sheets, takeoff: takeoff() },
      {
        'GET /api/projects/:pid/export.xlsx': {
          status: 200,
          body: 'xlsx-bytes',
          headers: { 'content-disposition': 'attachment; filename="riverside-takeoff.xlsx"' },
        },
        'GET /api/projects/:pid/export.pdf': { status: 500, body: { detail: 'Renderer crashed' } },
      },
    );
    const { user } = renderRoute(URL);
    await screen.findByRole('table');
    await user.click(screen.getByRole('switch', { name: 'Include existing work' }));

    await user.click(screen.getByRole('button', { name: 'Export to Excel' }));
    expect(await screen.findByText('Takeoff exported')).toBeInTheDocument();
    expect(screen.getByText('riverside-takeoff.xlsx')).toBeInTheDocument();
    const call = api.calls.find((c) => c.path.endsWith('/export.xlsx'));
    expect(call?.query.get('include_existing')).toBe('true');
    expect(anchorClick).toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'More export options' }));
    await user.click(await screen.findByRole('menuitem', { name: /Export marked-up PDF/ }));
    expect(await screen.findByText('Couldn’t export the marked-up PDF')).toBeInTheDocument();
    expect(screen.getByText('Renderer crashed')).toBeInTheDocument();
  });

  it('explains an empty takeoff', async () => {
    mockProjectServer({
      sheets: [],
      takeoff: takeoff({ lines: [], warnings: [], sheets_included: [] }),
    });
    renderRoute(URL);
    expect(await screen.findByText('No drawings yet')).toBeInTheDocument();
    // Nothing to export yet.
    expect(screen.queryByRole('button', { name: 'Export to Excel' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Add drawings' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets`,
    );
  });

  it('keeps its heading and offers a retry when the takeoff fails', async () => {
    let fail = true;
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/takeoff': () =>
          fail
            ? { status: 503, body: { detail: 'The takeoff engine is not available' } }
            : takeoff(),
      },
    );
    const { user } = renderRoute(URL);
    expect(await screen.findByText('Couldn’t calculate the takeoff')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Takeoff' })).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('table')).toBeInTheDocument();
  });
});
