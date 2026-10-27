/**
 * Integration tests: the full viewer route through the real query hooks, with the API mocked
 * at fetch level. Canvas geometry is covered by the lib/ unit tests; here we check the review
 * workflow, inspector edits, undo, and the empty/raster/error states.
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PipeOut, SheetDetail } from '@/api/types';
import {
  makeFitting,
  makeFixture,
  makeJob,
  makeMeta,
  makePipe,
  makeSheet,
  makeSheetDetail,
} from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

const SHEET_ID = 'sheet';
const PATH = `/projects/proj/sheets/${SHEET_ID}`;

function detail(overrides: Partial<SheetDetail> = {}): SheetDetail {
  return makeSheetDetail({
    sheet: makeSheet({ id: SHEET_ID, sheet_number: 'P1.0A', title: 'FIRST FLOOR PLUMBING PLAN' }),
    pipes: [
      makePipe({
        id: 'p-ok',
        system: 'SAN',
        size_in: 4,
        points: [
          [100, 100],
          [300, 100],
        ],
      }),
      makePipe({
        id: 'p-nosize',
        system: 'CW',
        size_in: null,
        size_label: null,
        points: [
          [100, 400],
          [300, 400],
        ],
      }),
      makePipe({
        id: 'p-unknown',
        system: 'UNKNOWN',
        size_in: 2,
        points: [
          [500, 50],
          [700, 50],
        ],
      }),
    ],
    fittings: [makeFitting({ id: 'f1', x: 300, y: 100 })],
    fixtures: [makeFixture({ id: 'x1', tag: 'WC' })],
    ...overrides,
  });
}

/**
 * Flagged items that can be verified: a pipe unclear on the drawing (top of the sheet, first
 * in reading order) and one with no size, which has to be set first.
 */
function verifiable(overrides: Partial<SheetDetail> = {}): SheetDetail {
  return detail({
    pipes: [
      makePipe({
        id: 'p-low',
        system: 'SAN',
        size_in: 2,
        confidence: 0.4,
        points: [
          [500, 50],
          [700, 50],
        ],
      }),
      makePipe({
        id: 'p-nosize',
        system: 'CW',
        size_in: null,
        size_label: null,
        points: [
          [100, 400],
          [300, 400],
        ],
      }),
    ],
    ...overrides,
  });
}

/** A sheet whose top-left area is drawn enlarged on P1.1 (reference only there). */
function referenceSheet() {
  return makeSheet({
    id: SHEET_ID,
    sheet_number: 'P1.2',
    views: [
      {
        id: 2,
        bbox: [0, 0, 400, 400],
        title: 'Enlarged plan area (see P1.1)',
        number: null,
        kind: 'plan',
        scale: makeSheet().scale,
        reference: {
          kind: 'enlarged',
          sheet: 'P1.1',
          view: null,
          items: 'all',
          note: 'This area is drawn enlarged on sheet P1.1.',
        },
      },
    ],
  });
}

/** Show the first-run tips again, from the first step. */
function resetHints() {
  window.localStorage.removeItem('estimator.viewer.hints.v1');
  window.localStorage.removeItem('estimator.viewer.hints.progress.v1');
}

/** Mock API with an in-memory pipe list so PATCH/DELETE round-trip. */
function setup(
  initial: SheetDetail = detail(),
  extra: Parameters<typeof mockApi>[0] = {},
  path = PATH,
) {
  const state = { detail: structuredClone(initial) };
  const api = mockApi({
    'GET /api/meta': makeMeta(),
    [`GET /api/sheets/${SHEET_ID}`]: () => state.detail,
    'GET /api/projects/proj/sheets': () => [state.detail.sheet],
    'GET /api/projects/proj/jobs': [],
    'GET /api/projects/proj': { status: 404, body: { detail: 'not needed' } },
    'PATCH /api/pipes/:id': ({ params, body }) => {
      const patch = body as Partial<PipeOut>;
      const pipes = state.detail.pipes.map((p) =>
        p.id === params.id ? { ...p, ...patch, status: patch.status ?? 'edited' } : p,
      );
      state.detail = { ...state.detail, pipes };
      return pipes.find((p) => p.id === params.id);
    },
    'DELETE /api/pipes/:id': ({ params }) => {
      state.detail = {
        ...state.detail,
        pipes: state.detail.pipes.filter((p) => p.id !== params.id),
      };
      return { status: 204 };
    },
    // Extra routes, or replacements for the defaults above.
    ...extra,
  });
  const view = renderRoute(path);
  return { ...view, api, state };
}

describe('SheetViewer', () => {
  it('puts keyboard focus on its heading when it opens from another page', async () => {
    const { router } = setup(detail(), { 'GET /api/projects': [] }, '/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    await act(() => router.navigate(PATH));
    const heading = await screen.findByRole('heading', { level: 1, name: /P1\.0A/ });
    // RouteAnnouncer, as on every page: a screen reader starts at the sheet's name.
    await waitFor(() => expect(heading).toHaveFocus());
  });

  it('shows the sheet, the review counter and the items table', async () => {
    setup();
    expect(await screen.findByRole('heading', { name: 'P1.0A' })).toBeInTheDocument();
    // Two flagged pipes: no size, unknown system.
    const review = await screen.findByRole('button', { name: /needs review/i });
    expect(review).toHaveTextContent('2');
    // Sheet panel when nothing is selected.
    expect(screen.getByRole('complementary', { name: 'Sheet details' })).toBeInTheDocument();
    expect(screen.getByText('Read from the drawing')).toBeInTheDocument();
    // Items table lists the pipes.
    const table = screen.getByRole('region', { name: 'Items' });
    expect(within(table).getAllByRole('row').length).toBeGreaterThanOrEqual(4);
  });

  it('splits new and existing pipe in the Systems panel', async () => {
    setup(
      detail({
        pipes: [
          makePipe({ id: 'g-new', system: 'GAS', size_in: 1, length_ft: 5.5 }),
          makePipe({ id: 'g-old', system: 'GAS', size_in: 1, length_ft: 55.5, existing: true }),
          makePipe({ id: 'v-old', system: 'VENT', size_in: 2, length_ft: 10, existing: true }),
        ],
        fittings: [],
        fixtures: [],
      }),
    );
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    const gas = within(panel).getByRole('button', { name: /Natural Gas/ });
    expect(gas).toHaveTextContent(/\+55'-6" existing/);
    expect(gas).toHaveTextContent(/5'-6"$/);
    // Only existing pipe in a system: nothing counted, the existing length beside it.
    const vent = within(panel).getByRole('button', { name: /^Vent/ });
    expect(vent).toHaveTextContent(/\+10'-0" existing\s*—/);
    expect(vent.textContent).not.toMatch(/(?<!1)0'-0"/);
  });

  it('calls a scale estimated from the lettering "Estimated", not measured', async () => {
    const { user } = setup(
      detail({
        sheet: makeSheet({
          id: SHEET_ID,
          sheet_number: 'P1.0A',
          scale: {
            pts_per_ft: 9,
            text: '1/4" = 1\'-0"',
            source: 'inferred',
            nts: false,
            confidence: 0.45,
            warning: 'This 11x17 sheet looks like a half-size print.',
          },
        }),
      }),
    );
    const chip = await screen.findByRole('button', { name: /sheet scale/ });
    // The name starts with the words on the chip (WCAG 2.5.3).
    expect(chip).toHaveAccessibleName('1/8" = 1\'-0" Estimated, sheet scale, needs attention');
    expect(chip).toHaveTextContent('Estimated');
    expect(chip).not.toHaveTextContent('Measured');
    // Nothing selected: the inspector shows the Scale section; the chip brings it into view.
    await user.click(chip);
    const section = screen.getByRole('region', { name: 'Scale' });
    expect(section).toHaveFocus();
    expect(within(section).getByText(/Estimated from the lettering size/)).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Sheet scale' })).toBeNull();
    // With an item in the inspector, the chip opens the scale card in a popover.
    const table = screen.getByRole('region', { name: 'Items' });
    await user.click(within(table).getAllByRole('row')[1]!);
    await screen.findByRole('complementary', { name: 'Selection' });
    await user.click(screen.getByRole('button', { name: /sheet scale/ }));
    const card = await screen.findByRole('dialog', { name: 'Sheet scale' });
    expect(within(card).getByText(/Estimated from the lettering size/)).toBeInTheDocument();
    expect(within(card).queryByText(/Measured from dimensions/)).toBeNull();
  });

  it('makes a scale change undoable: toast Undo and the toolbar Undo put the old scale state back', async () => {
    const original = detail().sheet;
    const { user, api, state } = setup(detail(), {
      [`POST /api/sheets/${SHEET_ID}/scale/restore`]: ({ body }) => {
        const b = body as Pick<typeof original, 'scale' | 'warnings'>;
        const sheet = { ...state.detail.sheet, scale: b.scale, warnings: b.warnings };
        state.detail = { ...state.detail, sheet };
        return sheet;
      },
      [`POST /api/sheets/${SHEET_ID}/scale`]: ({ body }) => {
        const b = body as { pts_per_ft?: number; preset?: string };
        const ppf = b.pts_per_ft ?? (b.preset === '1/8" = 1\'-0"' ? 9 : 18);
        const sheet = {
          ...state.detail.sheet,
          scale: { ...state.detail.sheet.scale, pts_per_ft: ppf, source: 'calibrated' as const },
        };
        state.detail = { ...state.detail, sheet };
        return sheet;
      },
    });
    await screen.findByRole('heading', { name: 'P1.0A' });
    const tools = screen.getByRole('navigation', { name: 'Tools' });
    expect(within(tools).getByRole('button', { name: /^Undo/ })).toBeDisabled();

    const card = screen.getByRole('region', { name: 'Scale' });
    const presets = within(card).getByRole('group', { name: 'Scale presets' });
    await user.click(within(presets).getByRole('button', { name: '1/8"' }));
    const toast = (await screen.findByText('Scale set to 1/8" = 1\'-0"')).closest('li')!;
    expect(toast).toHaveTextContent('Pipe lengths were recalculated.');
    expect(within(toast).getByRole('button', { name: 'Undo' })).toBeInTheDocument();

    const undo = within(tools).getByRole('button', { name: /^Undo/ });
    await waitFor(() => expect(undo).toBeEnabled());
    await user.click(undo);
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'POST',
          path: `/api/sheets/${SHEET_ID}/scale/restore`,
          body: {
            scale: original.scale,
            views: original.views.map((v) => ({ id: v.id, scale: v.scale })),
            warnings: original.warnings,
          },
        }),
      ),
    );
    expect(await screen.findByText('Scale change undone')).toBeInTheDocument();
  });

  it('warns about a missing scale only on a sheet in the takeoff', async () => {
    const noScale = {
      pts_per_ft: null,
      text: null,
      source: 'none' as const,
      nts: false,
      confidence: 0,
      warning: null,
    };
    // A legend left out of the takeoff, nothing measured: a plain chip and one neutral line.
    const legend = makeSheet({
      id: SHEET_ID,
      sheet_number: 'P0.1',
      title: 'PLUMBING SYMBOLS LEGEND',
      sheet_type: 'legend',
      included: false,
      status: 'skipped',
      scale: noScale,
      counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
    });
    const first = setup(detail({ sheet: legend, pipes: [], fittings: [], fixtures: [] }));
    const chip = await screen.findByRole('button', { name: /sheet scale/ });
    expect(chip).toHaveAccessibleName('Set scale, sheet scale');
    expect(chip).toHaveTextContent('Set scale');
    expect(chip.querySelector('.lucide-triangle-alert')).toBeNull();
    const card = screen.getByRole('region', { name: 'Scale' });
    expect(within(card).queryByText(/Pipe lengths can’t be measured/)).toBeNull();
    expect(within(card).getByText(/Not in the takeoff, so no scale is needed/)).toBeInTheDocument();
    expect(within(card).getByRole('group', { name: 'Scale presets' })).toBeInTheDocument();
    expect(within(card).getByText('Pick the scale printed on the sheet.')).toBeInTheDocument();
    first.unmount();

    // The same sheet in the takeoff: the amber chip and the one scale callout.
    setup(
      detail({ sheet: { ...legend, included: true, status: 'ready' }, pipes: [], fittings: [] }),
    );
    const amber = await screen.findByRole('button', { name: /sheet scale/ });
    expect(amber).toHaveAccessibleName('Set scale, sheet scale, needs attention');
    expect(amber.querySelector('.lucide-triangle-alert')).not.toBeNull();
    const card2 = screen.getByRole('region', { name: 'Scale' });
    expect(within(card2).getAllByText(/Pipe lengths can’t be measured/)).toHaveLength(1);
    expect(within(card2).getByRole('group', { name: 'Scale presets' })).toBeInTheDocument();
  });

  it('flags a view whose scale needs attention and shows each view’s scale and source', async () => {
    const scale = makeSheet().scale;
    const { user } = setup(
      detail({
        sheet: makeSheet({
          id: SHEET_ID,
          sheet_number: 'P1.0A',
          views: [
            {
              id: 1,
              bbox: [0, 0, 400, 400],
              title: 'FLOOR PLAN',
              number: '1',
              kind: 'plan',
              scale,
            },
            {
              id: 2,
              bbox: [400, 0, 800, 400],
              title: 'ENLARGED TOILET ROOM PLAN',
              number: '2',
              kind: 'plan',
              scale: {
                ...scale,
                pts_per_ft: 36,
                text: '1/2" = 1\'-0"',
                source: 'measured',
                warning: 'Measured scale differs from the note.',
              },
            },
          ],
        }),
      }),
    );
    const chip = await screen.findByRole('button', { name: /sheet scale/ });
    expect(chip).toHaveAccessibleName(/a view’s scale needs attention/);
    await user.click(chip);
    const card = screen.getByRole('region', { name: 'Scale' });
    expect(card).toHaveFocus();
    const views = within(card).getByRole('list', { name: 'Scale of each view' });
    expect(within(views).getByText('Floor Plan')).toBeInTheDocument();
    expect(within(views).getByText('Enlarged Toilet Room Plan')).toBeInTheDocument();
    expect(within(views).getByText('Measured scale differs from the note.')).toBeInTheDocument();
    expect(within(views).getByText(/measured from dimensions on the drawing/)).toBeInTheDocument();
    await user.click(within(views).getByRole('button', { name: 'Calibrate this view' }));
    const tools = screen.getByRole('navigation', { name: 'Tools' });
    expect(within(tools).getByRole('button', { name: 'Calibrate scale' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('starts new pipe in the sheet’s main system, not “no system”', async () => {
    const { user } = setup();
    await screen.findByRole('heading', { name: 'P1.0A' });
    await user.keyboard('p');
    expect(await screen.findByRole('button', { name: /^New pipe:/ })).not.toHaveAccessibleName(
      /no system/,
    );
  });

  it('dims reference-only pipe and says where it is counted', async () => {
    const sheet = makeSheet({
      id: SHEET_ID,
      sheet_number: 'P1.0',
      views: [
        {
          id: 2,
          bbox: [0, 0, 400, 400],
          title: 'Enlarged plan area (see P1.1)',
          number: null,
          kind: 'plan',
          scale: makeSheet().scale,
          reference: {
            kind: 'enlarged',
            sheet: 'P1.1',
            view: null,
            items: 'all',
            note: 'This area is drawn enlarged on sheet P1.1.',
          },
        },
      ],
    });
    const { user } = setup(
      detail({
        sheet,
        pipes: [
          makePipe({ id: 'p-ref', system: 'SAN', size_in: 4, length_ft: 28, view_id: 2 }),
          makePipe({ id: 'p-own', system: 'CW', size_in: 1, length_ft: 12, view_id: null }),
        ],
        fittings: [],
        fixtures: [],
      }),
      {
        'GET /api/projects/proj/sheets': () => [
          sheet,
          makeSheet({ id: 'p11', sheet_number: 'P1.1', included: true }),
        ],
      },
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    await waitFor(() => expect(table.querySelectorAll('tr[data-reference="true"]').length).toBe(1));
    const row = table.querySelector<HTMLElement>('tr[data-reference="true"]')!;
    expect(row).toHaveAttribute('title', 'Shown for reference, counted on P1.1');
    // The Systems panel counts only the pipe this sheet's takeoff counts.
    const panel = screen.getByRole('complementary', { name: 'Sheet details' });
    const san = within(panel).getByRole('button', { name: /^Sanitary/ });
    expect(san).toHaveTextContent(/\+28'-0" reference/);
    expect(san).not.toHaveTextContent(/28'-0"$/);
    expect(within(panel).getByRole('button', { name: /^Domestic Cold Water/ })).toHaveTextContent(
      /12'-0"$/,
    );
    await user.click(row);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByRole('note')).toHaveTextContent(
      /Reference only, counted on P1\.1.*Not in this sheet’s takeoff/,
    );
  });

  it('calls a flagged pipe drawn for reference "Reference only", never "Needs review"', async () => {
    const sheet = {
      ...referenceSheet(),
      warnings: ['2 pipes have no size. Review them and set the size.'],
    };
    const { user } = setup(
      detail({
        sheet,
        pipes: [
          makePipe({
            id: 'p-ref',
            system: 'SAN',
            size_in: null,
            size_label: null,
            confidence: 0.61,
            view_id: 2,
          }),
          makePipe({
            id: 'p-own',
            system: 'CW',
            size_in: 1,
            view_id: null,
            points: [
              [600, 600],
              [800, 600],
            ],
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
      {
        'GET /api/projects/proj/sheets': () => [
          sheet,
          makeSheet({ id: 'p11', sheet_number: 'P1.1', included: true }),
        ],
      },
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    await waitFor(() => expect(table.querySelectorAll('tr[data-reference="true"]').length).toBe(1));
    const row = table.querySelector<HTMLElement>('tr[data-reference="true"]')!;
    expect(row).toHaveTextContent('Reference only');
    expect(row).not.toHaveTextContent('Needs review');
    // Nothing to review on this sheet, and the sheet's checks don't count the reference pipe.
    expect(await screen.findByText('Nothing to review')).toBeInTheDocument();
    const panel = screen.getByRole('complementary', { name: 'Sheet details' });
    expect(panel).not.toHaveTextContent(/no size/);
    await user.click(row);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).queryByText('Needs review')).toBeNull();
    expect(within(inspector).getByText('Reference only')).toBeInTheDocument();
    expect(inspector).toHaveTextContent('No size. Fix it on P1.1, where it is counted.');
  });

  it('opens ?review=1 only once the sheet list is in, never on a reference-only item', async () => {
    const sheet = referenceSheet();
    let release: () => void = () => undefined;
    const sheetsLoaded = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup(
      detail({
        sheet,
        pipes: [
          makePipe({
            id: 'p-ref',
            system: 'VENT',
            size_in: null,
            size_label: null,
            view_id: 2,
            points: [
              [50, 50],
              [200, 50],
            ],
          }),
          makePipe({
            id: 'p-own',
            system: 'CW',
            size_in: null,
            size_label: null,
            points: [
              [600, 600],
              [800, 600],
            ],
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
      {
        'GET /api/projects/proj/sheets': async () => {
          await sheetsLoaded;
          return [sheet, makeSheet({ id: 'p11', sheet_number: 'P1.1', included: true })];
        },
      },
      `${PATH}?review=1`,
    );
    await screen.findByRole('heading', { name: 'P1.2' });
    await new Promise((r) => setTimeout(r, 300));
    // Nothing picked while the takeoff scope is unknown.
    expect(screen.queryByRole('complementary', { name: 'Selection' })).toBeNull();
    release();
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    await waitFor(() =>
      expect(within(inspector).getByRole('heading', { level: 2 })).toHaveTextContent('Cold Water'),
    );
  });

  it('shows symbol-detector suggestions in the review loop and accepts them', async () => {
    const suggestion = makeFixture({
      id: 'x-sugg',
      type: 'floor_drain',
      tag: null,
      source: 'detector',
      confidence: 0.44,
      bbox: [600, 600, 620, 620],
    });
    const { user, api } = setup(
      detail({
        pipes: [makePipe({ id: 'p-ok', system: 'SAN', size_in: 4 })],
        fixtures: [suggestion],
      }),
      {
        'PATCH /api/fixtures/:id': ({ params, body }) => ({
          ...suggestion,
          id: params.id,
          ...(body as object),
        }),
      },
    );
    expect(await screen.findByRole('button', { name: /needs review/i })).toHaveTextContent('1');
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(
      within(inspector).getByText(
        /Suggested from a matching symbol\. Not counted until you accept it/,
      ),
    ).toBeInTheDocument();
    expect(within(inspector).getByText(/Found by symbol match/)).toHaveTextContent(
      'Found by symbol match · 44% confidence',
    );
    expect(
      within(inspector).getByRole('button', { name: /Dismiss suggestion/ }),
    ).toBeInTheDocument();
    await user.click(within(inspector).getByRole('button', { name: /Accept suggestion/ }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/fixtures/x-sugg',
          body: { status: 'verified' },
        }),
      ),
    );
  });

  it('Enter after picking a size verifies, moves on and does not reopen the list', async () => {
    const { user, api, state } = setup();
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('nn'); // the unsized cold water pipe (second in reading order)
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByRole('heading', { level: 2 })).toHaveTextContent('Cold Water');
    // Pick 1-1/2" with the mouse: the fix takes the pipe out of the review queue.
    await user.click(within(inspector).getByRole('combobox', { name: 'Size' }));
    await user.click(await screen.findByRole('option', { name: '1-1/2"' }));
    await waitFor(() =>
      expect(state.detail.pipes.find((p) => p.id === 'p-nosize')?.size_in).toBe(1.5),
    );
    const size = within(inspector).getByRole('combobox', { name: 'Size' });
    await waitFor(() => expect(size).toHaveAttribute('aria-expanded', 'false'));
    // Radix gives focus back to the trigger after the mouse pick: the pointer's focus, so
    // Enter verifies (useViewerHotkeys tracks how focus arrived, not :focus-visible).
    expect(size).toHaveFocus();
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/pipes/p-nosize',
          body: { status: 'verified' },
        }),
      ),
    );
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    // The loop moved on to the remaining flagged pipe.
    await waitFor(() =>
      expect(within(inspector).getByText(/System not identified/)).toBeInTheDocument(),
    );
  });

  it('Enter on a closed Size list focused by the mouse verifies the item without opening it', async () => {
    const { user, api } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    // A pipe that is not flagged: verifying it keeps it selected, so an opened list would stay.
    await user.click(within(table).getByRole('row', { name: /Sanitary/ }));
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const size = within(inspector).getByRole('combobox', { name: 'Size' });
    // Focus that follows a pointer press is the mouse's.
    fireEvent.pointerDown(inspector);
    size.focus();
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/pipes/p-ok',
          body: { status: 'verified' },
        }),
      ),
    );
    expect(size).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryAllByRole('option')).toHaveLength(0);
  });

  it('letter shortcuts on a closed Size or Type list never change the value', async () => {
    const { user, api } = setup(
      verifiable({ fittings: [makeFitting({ id: 'f1', type: 'elbow_45', x: 900, y: 900 })] }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('row', { name: /Sanitary/ }));
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const heading = () => within(inspector).getByRole('heading', { level: 2 });
    let size = within(inspector).getByRole('combobox', { name: 'Size' });
    await user.click(size);
    await user.click(await screen.findByRole('option', { name: '1-1/2"' }));
    await waitFor(() => expect(size).toHaveAttribute('aria-expanded', 'false'));
    const patches = () => api.calls.filter((c) => c.method === 'PATCH');
    const before = patches().length;
    size.focus();
    // N: the next item to review, not the "Not set" option.
    await user.keyboard('n');
    await waitFor(() => expect(heading()).toHaveTextContent('Cold Water'));
    expect(patches()).toHaveLength(before);
    size = within(inspector).getByRole('combobox', { name: 'Size' });
    size.focus();
    await user.keyboard('{Shift>}N{/Shift}');
    await waitFor(() => expect(heading()).not.toHaveTextContent('Cold Water'));
    expect(patches()).toHaveLength(before);
    expect(screen.queryAllByRole('option')).toHaveLength(0);

    // T on a fitting's Type list hides the table and leaves the elbow an elbow.
    await user.click(within(table).getByRole('tab', { name: /Fittings/ }));
    await user.click(within(table).getAllByRole('row')[1]!);
    const type = await within(inspector).findByRole('combobox', { name: 'Type' });
    const typeText = type.textContent;
    type.focus();
    await user.keyboard('t');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Show table' })).toBeInTheDocument(),
    );
    expect(type).toHaveTextContent(typeText ?? '');
    expect(patches()).toHaveLength(before);
  });

  it('Enter after clicking a system chip verifies; on a chip reached by keyboard it picks it', async () => {
    const { user, api } = setup(verifiable());
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const systemPatches = () =>
      api.calls.filter((c) => c.method === 'PATCH' && 'system' in (c.body as object));
    await user.click(within(inspector).getByRole('radio', { name: /^CW,/ }));
    await waitFor(() => expect(systemPatches()).toHaveLength(1));
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ path: '/api/pipes/p-low', body: { status: 'verified' } }),
      ),
    );
    // The chip was not picked again.
    expect(systemPatches()).toHaveLength(1);

    // The loop is on the pipe with no size: a chip reached with the arrow keys takes Enter.
    await waitFor(() =>
      expect(within(inspector).getByRole('heading', { level: 2 })).toHaveTextContent('Cold Water'),
    );
    within(inspector).getByRole('radio', { checked: true }).focus();
    await user.keyboard('{ArrowRight}{Enter}');
    await waitFor(() => expect(systemPatches()).toHaveLength(2));
    expect(screen.queryByText('Set a size before you verify this pipe.')).toBeNull();
  });

  it('N from a header control moves focus to the drawing, so Enter verifies there', async () => {
    const three = verifiable();
    three.pipes.push(
      makePipe({
        id: 'p-low2',
        system: 'VENT',
        size_in: 2,
        confidence: 0.3,
        points: [
          [500, 800],
          [700, 800],
        ],
      }),
    );
    const { user, api, router } = setup(three);
    await screen.findByRole('button', { name: /needs review/i });
    screen.getAllByRole('link', { name: 'Back to sheets' })[0]!.focus();
    await user.keyboard('n');
    expect(document.activeElement).toHaveAttribute('data-viewer-drawing');
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ path: '/api/pipes/p-low', body: { status: 'verified' } }),
      ),
    );
    expect(router.state.location.pathname).toBe(PATH);

    // The same from Mark sheet reviewed: it is not toggled.
    const mark = screen.getByRole('button', { name: 'Mark sheet reviewed' });
    mark.focus();
    await user.keyboard('n');
    expect(document.activeElement).toHaveAttribute('data-viewer-drawing');
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(
        api.calls.filter((c) => c.body && (c.body as { status?: string }).status === 'verified'),
      ).toHaveLength(2),
    );
    expect(mark).toHaveAttribute('aria-pressed', 'false');
    expect(
      api.calls.filter((c) => c.method === 'PATCH' && c.path === `/api/sheets/${SHEET_ID}`),
    ).toHaveLength(0);
  });

  it('I moves focus to the selection’s first field, and I again back to the drawing', async () => {
    const { user } = setup(verifiable());
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    await user.keyboard('i');
    expect(within(inspector).getByRole('radio', { name: /^SAN,/ })).toHaveFocus();
    await user.keyboard('i');
    expect(document.activeElement).toHaveAttribute('data-viewer-drawing');
  });

  it('shows the material the takeoff orders with its basis, and the raw label as how it was read', async () => {
    const { user } = setup(
      detail({
        pipes: [
          makePipe({
            id: 'p-mat',
            system: 'SAN',
            size_in: 4,
            material: 'PVC DWV Sch 40',
            material_source: 'Label "4"S PVC" + Spec 22 13 16 2.2 (P3.0)',
            material_label: '4"S PVC',
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('row', { name: /Sanitary/ }));
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('PVC DWV Sch 40')).toBeInTheDocument();
    expect(
      within(inspector).getByText(
        'From the drawing’s label (4"S PVC) and the specification, 22 13 16 2.2 (P3.0).',
      ),
    ).toBeInTheDocument();
    expect(within(inspector).getByText('Label on the drawing: 4"S PVC')).toBeInTheDocument();
  });

  it('keeps the analysis notes neutral once the sheet is reviewed', async () => {
    const warning = 'This area is drawn enlarged on sheet P1.1.';
    setup(
      detail({
        sheet: makeSheet({
          id: SHEET_ID,
          sheet_number: 'P1.0A',
          reviewed: true,
          warnings: [warning],
        }),
      }),
    );
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    expect(within(panel).getByText('Notes from the analysis')).toBeInTheDocument();
    expect(within(panel).queryByText(/things? to check/)).toBeNull();
    // The live count of pipe with no size replaces the analysis's own tally.
    expect(panel).toHaveTextContent('1 pipe has no size.');
  });

  it('steps through flagged items with N and verifies with Enter, then undoes', async () => {
    const { user, api, state } = setup(verifiable());
    await screen.findByRole('button', { name: /needs review/i });

    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    // Reading order: the unclear pipe at the top of the sheet comes first.
    expect(within(inspector).getByText('Needs review')).toBeInTheDocument();
    expect(within(inspector).getByText(/Unclear on the drawing/)).toBeInTheDocument();
    // Screen readers hear the step without focus moving (single-letter keys keep working).
    await waitFor(() =>
      expect(
        screen.getByText(
          'Pipe, 2 inch, Sanitary / Waste. Needs review: unclear on the drawing. 2 left.',
        ),
      ).toHaveAttribute('role', 'status'),
    );
    expect(document.body).toHaveFocus();

    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/pipes/p-low',
          body: { status: 'verified' },
        }),
      ),
    );
    expect(state.detail.pipes.find((p) => p.id === 'p-low')?.status).toBe('verified');
    // The loop moved on to the remaining flagged pipe, and says so.
    await waitFor(() => expect(within(inspector).getByText(/No size/)).toBeInTheDocument());
    await waitFor(() =>
      expect(
        screen.getByText(/^Pipe, no size, Domestic Cold Water\. Needs review: no size\. 1 left\.$/),
      ).toBeInTheDocument(),
    );
    expect(screen.getByRole('button', { name: /needs review/i })).toHaveTextContent('1');

    await user.keyboard('{Control>}z{/Control}');
    await waitFor(() =>
      expect(state.detail.pipes.find((p) => p.id === 'p-low')?.status).toBe('auto'),
    );
    // A past-tense title only (no "Mark verified" line that reads like an instruction), and
    // the item is selected again.
    const toast = (await screen.findByText('Verification undone')).closest('li')!;
    expect(toast).not.toHaveTextContent('Mark verified');
    await waitFor(() =>
      expect(within(inspector).getByText(/Unclear on the drawing/)).toBeInTheDocument(),
    );
  });

  it('will not verify a pipe with no size: it says to set the size and focuses it', async () => {
    const { user, api, state } = setup(verifiable());
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('nn'); // the pipe with no size
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    await waitFor(() =>
      expect(within(inspector).getByRole('heading', { level: 2 })).toHaveTextContent('Cold Water'),
    );
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Set a size before you verify this pipe.')).toBeInTheDocument();
    // Nothing saved, the loop waits here, and the Size list has the focus.
    expect(api.calls.filter((c) => c.method === 'PATCH')).toHaveLength(0);
    expect(state.detail.pipes.find((p) => p.id === 'p-nosize')?.status).toBe('auto');
    expect(within(inspector).getByRole('heading', { level: 2 })).toHaveTextContent('Cold Water');
    expect(within(inspector).getByRole('combobox', { name: 'Size' })).toHaveFocus();
    // Mark verified says the same (the button stays, so Enter explains rather than nothing).
    await user.click(within(inspector).getByRole('button', { name: /Mark verified/ }));
    expect(api.calls.filter((c) => c.method === 'PATCH')).toHaveLength(0);
  });

  it('deleting one item says so, with Undo that restores it', async () => {
    const { user, state } = setup(detail(), {
      [`POST /api/sheets/${SHEET_ID}/items/restore`]: ({ body }) => {
        const b = body as { pipes?: PipeOut[] };
        state.detail = { ...state.detail, pipes: [...state.detail.pipes, ...(b.pipes ?? [])] };
        return state.detail;
      },
    });
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('row', { name: /Sanitary/ }));
    await user.keyboard('{Delete}');
    await waitFor(() => expect(state.detail.pipes.some((p) => p.id === 'p-ok')).toBe(false));
    const toast = (await screen.findByText('Pipe deleted')).closest('li')!;
    await user.click(within(toast).getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(state.detail.pipes.some((p) => p.id === 'p-ok')).toBe(true));
    const undone = (await screen.findByText('Pipe restored')).closest('li')!;
    expect(undone).not.toHaveTextContent(/Delete 1 pipe/);
    // The restored pipe is selected: the inspector shows it, not the sheet panel.
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getAllByText(/Sanitary/).length).toBeGreaterThan(0);
    expect(screen.queryByRole('complementary', { name: 'Sheet details' })).toBeNull();
  });

  it('moves through the items table with the arrow keys, one Tab stop for all rows', async () => {
    const pipes = Array.from({ length: 60 }, (_, i) =>
      makePipe({
        id: `k${i}`,
        system: 'SAN',
        size_in: 4,
        length_ft: i + 1,
        points: [
          [100, 20 + i * 10],
          [300, 20 + i * 10],
        ],
      }),
    );
    const { user } = setup(detail({ pipes }));
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('tab', { name: /Pipes/ }));
    const grid = within(table).getByRole('grid', { name: 'Pipes' });
    expect(grid).toHaveAttribute('aria-rowcount', '61');
    // The resize handle says where it is (axe: a focusable separator needs a value).
    const handle = within(table).getByRole('separator', { name: 'Resize the items table' });
    expect(handle).toHaveAttribute('aria-valuenow');
    expect(handle).toHaveAttribute('aria-valuemax');
    expect(handle).toHaveAttribute('aria-valuetext', expect.stringMatching(/rows? visible$/));
    // Rows are windowed, and only one of them is a Tab stop.
    const tabStops = () => grid.querySelectorAll('tbody tr[tabindex="0"]');
    expect(tabStops()).toHaveLength(1);
    const first = tabStops()[0] as HTMLElement;
    expect(first).toHaveAttribute('aria-rowindex', '2');

    first.focus();
    await user.keyboard('{ArrowDown}');
    const second = grid.querySelector('tr[data-index="1"]');
    expect(second).toHaveFocus();
    expect(second).toHaveAttribute('aria-selected', 'true');
    expect(first).toHaveAttribute('aria-selected', 'false');
    expect(tabStops()).toHaveLength(1);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });

    // One Tab leaves the table for the inspector.
    await user.tab();
    expect(inspector).toContainElement(document.activeElement as HTMLElement);

    // End goes to the last row, rendering it first.
    (grid.querySelector('tr[data-index="1"]') as HTMLElement).focus();
    await user.keyboard('{End}');
    await waitFor(() => expect(grid.querySelector('tr[data-index="59"]')).toHaveFocus());
    expect(grid.querySelector('tr[data-index="59"]')).toHaveAttribute('aria-rowindex', '61');
    // Shift+ArrowUp extends the selection from there.
    await user.keyboard('{Shift>}{ArrowUp}{/Shift}');
    await waitFor(() =>
      expect(grid.querySelectorAll('tbody tr[aria-selected="true"]')).toHaveLength(2),
    );
    expect(screen.getByRole('complementary', { name: 'Selection' })).toHaveTextContent(/2 pipes/);
  });

  it('after deleting the focused row, focuses the next row (or the previous one at the end)', async () => {
    const { user, state } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    const grid = within(table).getByRole('grid', { name: 'Pipes' });
    const rowAt = (i: number) => grid.querySelector<HTMLElement>(`tr[data-index="${i}"]`);
    const keys = () => [...grid.querySelectorAll('tbody tr[data-index]')].map((r) => r.textContent);
    const before = keys();
    await user.click(rowAt(0)!);
    expect(rowAt(0)).toHaveFocus();
    await user.keyboard('{Delete}');
    await waitFor(() => expect(state.detail.pipes).toHaveLength(2));
    await waitFor(() => expect(keys()).toHaveLength(2));
    // The row that was second is now first, focused and selected.
    await waitFor(() => expect(rowAt(0)).toHaveFocus());
    expect(rowAt(0)!.textContent).toBe(before[1]);
    expect(rowAt(0)).toHaveAttribute('aria-selected', 'true');

    // Deleting the last row moves up to the one before it.
    await user.click(rowAt(1)!);
    await user.keyboard('{Delete}');
    await waitFor(() => expect(keys()).toHaveLength(1));
    await waitFor(() => expect(rowAt(0)).toHaveFocus());
    expect(document.activeElement).not.toBe(document.body);
  });

  it('re-analyzes the sheet from More actions after saying what is kept', async () => {
    const posted: unknown[] = [];
    const { user } = setup(detail(), {
      [`POST /api/sheets/${SHEET_ID}/reanalyze`]: ({ body }) => {
        posted.push(body);
        return makeJob({ kind: 'reanalyze_sheet', sheet_id: SHEET_ID, status: 'queued' });
      },
    });
    await screen.findByRole('region', { name: 'Items' });
    await user.click(screen.getByRole('button', { name: 'More actions' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Re-analyze sheet…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Re-analyze P1.0A?' });
    expect(dialog).toHaveTextContent(
      'Detection runs again on this sheet. Your corrections and items you marked verified are kept.',
    );
    expect(posted).toHaveLength(0);
    await user.click(within(dialog).getByRole('button', { name: 'Re-analyze sheet' }));
    await waitFor(() => expect(posted).toEqual([{ keep_reviewed: true }]));
  });

  it('a line style change can be undone, and a changed style stays in the short list', async () => {
    const stat = (style: string, n: number, classification: string | null) => ({
      style,
      width: 1,
      color: '#000000',
      dashes: '',
      layer: '',
      n_segments: n,
      total_length: 900,
      ortho_ratio: 1,
      label_hits: 0,
      classification,
      score: 0.5,
      sample: null,
    });
    const posted: unknown[] = [];
    const others = Array.from({ length: 6 }, (_, i) => stat(`o${i}`, 200 - i, null));
    const { user, state } = setup(detail({ style_stats: [stat('hwr', 40, 'HWR'), ...others] }), {
      [`POST /api/sheets/${SHEET_ID}/reanalyze`]: ({ body }) => {
        posted.push(body);
        // The re-run reads the style as not a pipe and marks it changed on this sheet.
        state.detail = {
          ...state.detail,
          style_stats: [{ ...stat('hwr', 40, null), overridden: 'sheet' }, ...others],
        };
        return makeJob({ kind: 'reanalyze_sheet', sheet_id: SHEET_ID, status: 'done' });
      },
      'GET /api/jobs/:id': makeJob({ kind: 'reanalyze_sheet', sheet_id: SHEET_ID, status: 'done' }),
    });
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    const list = within(panel).getByRole('list', { name: 'Line styles on this sheet' });
    const tools = screen.getByRole('navigation', { name: 'Tools' });
    expect(within(tools).getByRole('button', { name: /^Undo/ })).toBeDisabled();

    await user.click(within(list).getAllByRole('combobox')[0]!);
    await user.click(await screen.findByRole('option', { name: /Not a pipe/ }));
    await waitFor(() => expect(posted).toEqual([{ style_overrides: { hwr: null } }]));

    // Not a pipe now, but it stays in the collapsed list, marked as edited.
    await waitFor(() => expect(within(list).getByText('Edited')).toBeInTheDocument());
    expect(within(list).getAllByRole('listitem')).toHaveLength(5);

    const undo = within(tools).getByRole('button', { name: /^Undo/ });
    await waitFor(() => expect(undo).toBeEnabled());
    await user.click(undo);
    // No sheet override before the change: undo clears it.
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toEqual({ style_overrides: { hwr: '' } });
  });

  it('switches item type with the arrow keys on the tabs', async () => {
    const { user } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    const pipesTab = within(table).getByRole('tab', { name: /Pipes/ });
    expect(pipesTab).toHaveAttribute('tabindex', '0');
    expect(within(table).getByRole('tab', { name: /Fittings/ })).toHaveAttribute('tabindex', '-1');
    expect(within(table).getByRole('tabpanel')).toHaveAccessibleName(/Pipes/);
    pipesTab.focus();
    await user.keyboard('{ArrowRight}');
    const fittings = within(table).getByRole('tab', { name: /Fittings/ });
    expect(fittings).toHaveFocus();
    expect(fittings).toHaveAttribute('aria-selected', 'true');
    expect(within(table).getByRole('grid', { name: 'Fittings' })).toBeInTheDocument();
  });

  it('says "Needs review" in the Status column, as the inspector does', async () => {
    const { user } = setup(
      detail({
        pipes: [
          makePipe({ id: 'p-ok', system: 'SAN', size_in: 4 }),
          makePipe({ id: 'p-done', system: 'CW', size_in: 1, status: 'verified' }),
          makePipe({ id: 'p-nosize', system: 'VENT', size_in: null }),
        ],
      }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    const statusOf = (name: RegExp) => {
      const cells = within(table).getByRole('row', { name }).querySelectorAll('td');
      return cells[cells.length - 1]!;
    };
    await user.click(within(table).getByRole('tab', { name: /Pipes/ }));
    // System names arrive with the vocabulary.
    await within(table).findByRole('row', { name: /Vent/ });
    expect(statusOf(/Vent/)).toHaveTextContent('Needs review');
    expect(statusOf(/Cold Water/)).toHaveTextContent('Verified');
    // The filter beside it says "Unverified" too.
    expect(statusOf(/Sanitary/)).toHaveTextContent('Unverified');
    expect(within(table).getByRole('radio', { name: 'Unverified' })).toBeInTheDocument();
    // Sorting by status brings what needs review to the top.
    await user.click(within(table).getByRole('button', { name: 'Status' }));
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows[0]).toHaveTextContent('Needs review');
    expect(rows.at(-1)).toHaveTextContent('Verified');
  });

  it('opens on the first flagged item from the takeoff’s review link', async () => {
    setup(detail(), {}, `${PATH}?review=1`);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText(/System not identified/)).toBeInTheDocument();
    expect(within(inspector).getByText('Needs review')).toBeInTheDocument();
  });

  it('refreshes the fittings on a pipe after its system changes', async () => {
    const { user, api, state } = setup(detail(), {
      'PATCH /api/pipes/:id': ({ params, body }) => {
        const patch = body as Partial<PipeOut>;
        const pipes = state.detail.pipes.map((p) =>
          p.id === params.id ? { ...p, ...patch, status: 'edited' as const } : p,
        );
        // The server re-derives the elbow at the end of the edited pipe.
        const fittings = state.detail.fittings.map((f) =>
          patch.system ? { ...f, system: patch.system } : f,
        );
        state.detail = { ...state.detail, pipes, fittings };
        return pipes.find((p) => p.id === params.id);
      },
    });
    const sheetGets = () =>
      api.calls.filter((c) => c.method === 'GET' && c.path === `/api/sheets/${SHEET_ID}`).length;
    const table = await screen.findByRole('region', { name: 'Items' });
    expect(sheetGets()).toBe(1);
    await user.click(within(table).getAllByText('Sanitary / Waste')[0]!);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    await user.click(within(inspector).getByRole('radio', { name: 'VENT, Vent' }));
    await waitFor(() => expect(sheetGets()).toBe(2));

    await user.click(within(table).getByRole('tab', { name: /Fittings/ }));
    await waitFor(() => expect(within(table).getByText('Vent')).toBeInTheDocument());
    await user.click(within(table).getByRole('tab', { name: /Pipes/ })); // the tab carries over
  });

  it('edits a pipe from the inspector and deletes it with the keyboard', async () => {
    const { user, api, state } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    // Rows are sorted as returned; click the sanitary pipe.
    await user.click(within(table).getAllByText('Sanitary / Waste')[0]!);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });

    await user.click(within(inspector).getByRole('radio', { name: 'VENT, Vent' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/pipes/p-ok',
          body: { system: 'VENT' },
        }),
      ),
    );
    expect(state.detail.pipes.find((p) => p.id === 'p-ok')?.system).toBe('VENT');

    await user.keyboard('{Delete}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'DELETE', path: '/api/pipes/p-ok' }),
      ),
    );
    // Selection cleared: back to the sheet panel.
    expect(await screen.findByRole('complementary', { name: 'Sheet details' })).toBeInTheDocument();
  });

  it('keeps keyboard focus in the inspector after Mark verified and Delete', async () => {
    const { user } = setup(verifiable());
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const title = within(inspector).getByRole('heading', { level: 2 }).textContent;
    // Mark verified moves on to the next flagged item: a new inspector, focus on its button.
    const verify = within(inspector).getByRole('button', { name: /Mark verified/ });
    verify.focus();
    await user.click(verify);
    await waitFor(() =>
      expect(within(inspector).getByRole('heading', { level: 2 }).textContent).not.toBe(title),
    );
    expect(document.activeElement).not.toBe(document.body);
    expect(inspector).toContainElement(document.activeElement as HTMLElement);
    expect(within(inspector).getByRole('button', { name: /Mark verified/ })).toHaveFocus();

    // Delete: the sheet panel comes back; focus goes to the drawing, not <body>.
    const del = within(inspector).getByRole('button', { name: 'Delete' });
    del.focus();
    await user.click(del);
    await screen.findByRole('complementary', { name: 'Sheet details' });
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toHaveAttribute('data-viewer-drawing');
  });

  it('leaves focus where it is when the selection changes from outside the inspector', async () => {
    const { user } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    const row = within(table).getAllByRole('row')[1]!;
    await user.click(row);
    await screen.findByRole('complementary', { name: 'Selection' });
    const focused = document.activeElement;
    expect(focused).not.toBe(document.body);
    await user.keyboard('n');
    expect(document.activeElement).toBe(focused);
  });

  it('makes the system chips one Tab stop that arrow keys move through without saving', async () => {
    const { user, api } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getAllByText('Sanitary / Waste')[0]!);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const group = within(inspector).getByRole('radiogroup', { name: 'System' });
    const chips = within(group).getAllByRole('radio');
    // The name starts with the code on the chip.
    const san = within(group).getByRole('radio', { name: 'SAN, Sanitary / Waste' });
    expect(san).toHaveTextContent('SAN');
    expect(chips.filter((c) => c.tabIndex === 0)).toEqual([san]);
    const at = chips.indexOf(san);
    san.focus();
    const patches = () => api.calls.filter((c) => c.method === 'PATCH').length;
    const before = patches();
    await user.keyboard('{ArrowRight}');
    expect(chips[(at + 1) % chips.length]).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(chips[(at + 4) % chips.length]).toHaveFocus();
    await user.keyboard('{Home}');
    expect(chips[0]).toHaveFocus();
    await user.keyboard('{End}');
    expect(chips[chips.length - 1]).toHaveFocus();
    expect(patches()).toBe(before);
    expect(san).toHaveAttribute('aria-checked', 'true');
  });

  it('undoing a delete restores the detected item as it was, not as a hand-placed one', async () => {
    const sink = makeFixture({
      id: 'x-js',
      type: 'mop_sink',
      tag: 'JS',
      source: 'auto',
      status: 'auto',
      confidence: 0.95,
      bbox: [600, 600, 640, 640],
    });
    const { user, api, state } = setup(detail({ fixtures: [sink] }), {
      'DELETE /api/fixtures/:id': ({ params }) => {
        state.detail = {
          ...state.detail,
          fixtures: state.detail.fixtures.filter((f) => f.id !== params.id),
        };
        return { status: 204 };
      },
      [`POST /api/sheets/${SHEET_ID}/items/restore`]: ({ body }) => {
        const b = body as { fixtures?: (typeof sink)[] };
        state.detail = {
          ...state.detail,
          fixtures: [...state.detail.fixtures, ...(b.fixtures ?? [])],
        };
        return state.detail;
      },
    });
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('tab', { name: /Fixtures/ }));
    await user.click(within(table).getByRole('row', { name: /JS/ }));
    await user.keyboard('{Delete}');
    await waitFor(() => expect(state.detail.fixtures).toHaveLength(0));

    await user.keyboard('{Control>}z{/Control}');
    await waitFor(() => expect(state.detail.fixtures).toHaveLength(1));
    const restore = api.calls.find((c) => c.path === `/api/sheets/${SHEET_ID}/items/restore`);
    expect(restore?.body).toMatchObject({
      fixtures: [{ id: 'x-js', source: 'auto', status: 'auto', confidence: 0.95 }],
    });
    expect(api.calls.some((c) => c.method === 'POST' && c.path.endsWith('/fixtures'))).toBe(false);
  });

  it('gives the fixture-schedule mismatch as the reason for review, without a double period', async () => {
    const { user } = setup(
      detail({
        pipes: [
          makePipe({
            id: 'p-wco',
            system: 'SAN',
            size_in: 3,
            confidence: 0.55,
            notes: 'Fixture schedule: WCO SAN 4"; drawn 3". Check the branch size.',
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
    );
    await screen.findByRole('button', { name: /needs review/i });
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    // The fixture tag is in the reason; the note itself (raw code, "Check the branch size")
    // is not repeated under How it was read, nor the check's artificial 55% confidence.
    expect(
      within(inspector).getByText(
        'Size differs from the fixture schedule (WCO): 4" scheduled, 3" drawn.',
      ),
    ).toBeInTheDocument();
    expect(within(inspector).queryByText(/Unclear on the drawing/)).toBeNull();
    expect(within(inspector).queryByText(/Check the branch size/)).toBeNull();
    expect(within(inspector).queryByText('How it was read')).toBeNull();
    expect(within(inspector).queryByText(/55%/)).toBeNull();
    expect(within(inspector).getByText('Detected automatically')).toBeInTheDocument();
  });

  it('shows a schedule-flagged pipe resized by an estimator as edited, with nothing amber', async () => {
    const { user } = setup(
      detail({
        pipes: [
          makePipe({
            id: 'p-wco',
            system: 'SAN',
            size_in: 4, // drawn 3", changed to the scheduled 4"
            status: 'edited',
            confidence: 0.55,
            notes:
              'Fixture schedule (P2.0): WCO Sanitary / Waste 4"; drawn 3". Check the branch size.',
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    const row = within(table).getByRole('row', { name: /Sanitary/ });
    expect(within(row).getByText('Edited')).toBeInTheDocument();
    expect(within(row).queryByText('55%')).toBeNull();
    await user.click(row);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('Edited')).toBeInTheDocument();
    expect(within(inspector).queryByText(/Size differs/)).toBeNull();
    expect(within(inspector).queryByText(/Check the branch size/)).toBeNull();
    expect(within(inspector).queryByText(/55%/)).toBeNull();
    expect(inspector.querySelector('.text-warning-fg')).toBeNull();
    // What the schedule said stays on record, muted.
    expect(
      within(inspector).getByText('Original reading: 4" scheduled for WCO on P2.0, 3" drawn.'),
    ).toBeInTheDocument();
  });

  it('shows a verified low-confidence item without amber, in the inspector and the table', async () => {
    const { user } = setup(
      detail({
        pipes: [makePipe({ id: 'p-low', system: 'SAN', confidence: 0.4, status: 'verified' })],
        fittings: [],
        fixtures: [],
      }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    const row = within(table).getByRole('row', { name: /Sanitary/ });
    expect(within(row).getByText('40%')).not.toHaveClass('text-warning-fg');
    await user.click(row);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('40% confidence')).not.toHaveClass('text-warning-fg');
    expect(inspector.querySelector('.text-warning-fg')).toBeNull();
  });

  it('shows a pipe drawn by hand as added, with nothing to verify', async () => {
    const { user } = setup(
      detail({
        pipes: [
          makePipe({ id: 'p-hand', system: 'SAN', source: 'manual', status: 'edited' }),
          makePipe({
            id: 'p-auto',
            system: 'VENT',
            points: [
              [100, 500],
              [300, 500],
            ],
          }),
        ],
        fittings: [],
        fixtures: [],
      }),
    );
    const table = await screen.findByRole('region', { name: 'Items' });
    const row = within(table).getByRole('row', { name: /Sanitary/ });
    expect(within(row).getByText('Added')).toBeInTheDocument();
    await user.click(row);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('Added')).toBeInTheDocument();
    expect(within(inspector).getByText('Added by hand, counts as reviewed')).toBeInTheDocument();
    expect(within(inspector).queryByRole('button', { name: /Mark verified/ })).toBeNull();
    // Unverified leaves it out: it counts as reviewed.
    await user.click(within(table).getByRole('radio', { name: 'Unverified' }));
    expect(within(table).queryByRole('row', { name: /Sanitary/ })).toBeNull();
    expect(within(table).getByRole('row', { name: /Vent/ })).toBeInTheDocument();
  });

  it('explains flattened (raster) sheets and keeps the manual tools', async () => {
    setup(
      makeSheetDetail({
        sheet: makeSheet({
          id: SHEET_ID,
          is_raster: true,
          has_vector: false,
          status: 'skipped',
          scale: {
            pts_per_ft: null,
            text: null,
            source: 'none',
            nts: false,
            confidence: 0,
            warning: null,
          },
        }),
      }),
    );
    expect(await screen.findByText('This sheet is a scanned image')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Draw pipe' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Calibrate scale' })).toBeEnabled();
    expect(screen.getByRole('button', { name: /^Set scale, sheet scale/ })).toBeInTheDocument();
    // No items at all: no review counter.
    expect(screen.queryByRole('button', { name: /needs review/i })).not.toBeInTheDocument();
  });

  it('says a scanned sheet left out of the takeoff is just that, once, without the manual-takeoff advice', async () => {
    window.localStorage.removeItem('estimator.viewer.hints.v1');
    setup(
      makeSheetDetail({
        sheet: makeSheet({
          id: SHEET_ID,
          sheet_number: 'G0.0',
          title: 'COVER SHEET AND SHEET INDEX',
          sheet_type: 'cover',
          is_raster: true,
          has_vector: false,
          included: false,
          status: 'skipped',
          counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
          warnings: [
            'Not analyzed automatically: this looks like a cover sheet. If it has piping to take off, list it under Plumbing or Mechanical on the Sheets tab.',
            'Too little linework was found on this scanned sheet to trace it automatically. Take it off with the manual tools.',
          ],
        }),
      }),
    );
    const banner = (await screen.findAllByText('Not in the takeoff.'))
      .map((el) => el.closest('[role="note"]'))
      .find(Boolean);
    expect(banner).toHaveTextContent(/include it on the Sheets tab/);
    // The empty table says nothing was traced, never "Draw it with Draw pipe".
    const table = screen.getByRole('region', { name: 'Items' });
    expect(table).toHaveTextContent('Nothing was traced on this sheet.');
    expect(table).not.toHaveTextContent(/Draw pipe|yet/);
    expect(screen.queryByText(/take it off by hand/i)).toBeNull();
    expect(screen.queryByText(/Take it off with the manual tools/)).toBeNull();
    expect(screen.queryByText(/Not analyzed automatically/)).toBeNull();
    // No first-run tour here ("Taking off a scanned sheet" least of all): it waits for a
    // sheet in the takeoff.
    expect(screen.queryByRole('complementary', { name: 'How to review this sheet' })).toBeNull();
  });

  it('on a half-size 11x17 scan, leads with calibration and warns that the printed scale is 2x', async () => {
    const noScale = {
      pts_per_ft: null,
      text: null,
      source: 'none' as const,
      nts: false,
      confidence: 0,
      warning: null,
    };
    const scan = makeSheetDetail({
      sheet: makeSheet({
        id: SHEET_ID,
        is_raster: true,
        has_vector: false,
        status: 'skipped',
        width: 1224,
        height: 792,
        scale: noScale,
      }),
    });
    const { user } = setup(scan, {
      'POST /api/sheets/:id/scale': () => ({
        ...scan.sheet,
        scale: { ...noScale, pts_per_ft: 18, text: '1/4" = 1\'-0"', source: 'calibrated' },
      }),
    });
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    // No server warning: the card still explains the half-size trap, not "pick the printed scale".
    expect(
      within(panel).getByText(/a sheet marked 1\/4" = 1'-0" measures at 1\/8" = 1'-0"/),
    ).toBeInTheDocument();
    expect(
      within(panel).queryByText(/Pick the scale printed on the sheet/),
    ).not.toBeInTheDocument();
    expect(within(panel).getByText(/Use half the printed scale/)).toBeInTheDocument();
    const calibrate = within(panel).getByRole('button', { name: /calibrate from a dimension/i });
    expect(calibrate.className).toContain('bg-accent');

    // A preset on a scan is not verified: the toast says to check it, not "done".
    await user.click(within(panel).getByRole('button', { name: '1/4"' }));
    expect(
      await screen.findByText(/on a half-size print use half the printed scale/),
    ).toBeInTheDocument();
  });

  it('asks for the print size when it is not known and shows lengths as provisional', async () => {
    const sizes = [
      { label: 'Full size (11 × 17)', factor: 1 },
      { label: 'Half size (22 × 34)', factor: 0.5 },
      { label: '30 × 42 (ARCH E1) fitted to the page', factor: 0.3667 },
    ];
    const provisional = {
      pts_per_ft: 9,
      text: '1/4" = 1\'-0"',
      source: 'inferred' as const,
      nts: false,
      confidence: 0.3,
      warning:
        'Lengths here are provisional: the print size of this 11 × 17 sheet is not known. They use 1/8" = 1\'-0", half the printed 1/4" = 1\'-0", until you calibrate a known dimension, such as a door, or pick the print size.',
      needs_calibration: true,
      printed_pts_per_ft: 18,
      print_sizes: sizes,
    };
    const initial = detail({
      sheet: makeSheet({
        id: SHEET_ID,
        width: 1224,
        height: 792,
        scale: provisional,
        views: [
          {
            id: 1,
            bbox: [0, 0, 1224, 792],
            title: 'PLUMBING PLAN',
            number: '1',
            kind: 'plan',
            scale: provisional,
          },
        ],
      }),
      pipes: [makePipe({ id: 'p-ok', view_id: 1, length_ft: 20 })],
    });
    const { user, api } = setup(initial, {
      'POST /api/sheets/:id/scale': () => ({
        ...initial.sheet,
        scale: {
          ...provisional,
          pts_per_ft: 18 * 0.3667,
          source: 'calibrated',
          warning: null,
          needs_calibration: false,
        },
        views: [],
      }),
    });
    // The banner says so and offers both ways out.
    const banner = (await screen.findByText('Print size not known.')).closest('[role="note"]');
    expect(banner).toHaveTextContent(/Lengths on this sheet are provisional/);
    expect(within(banner as HTMLElement).getByRole('button', { name: 'Calibrate' })).toBeEnabled();
    expect(
      within(banner as HTMLElement).getByRole('button', { name: 'Pick print size' }),
    ).toBeEnabled();
    // The scale card leads with calibration and lists the print sizes with their scale.
    const panel = screen.getByRole('complementary', { name: 'Sheet details' });
    expect(within(panel).getByText(/Provisional: the print size isn’t known/)).toBeInTheDocument();
    const calibrate = within(panel).getByRole('button', { name: /calibrate from a dimension/i });
    expect(calibrate.className).toContain('bg-accent');
    const sizesGroup = within(panel).getByRole('group', { name: 'Print sizes' });
    const half = within(sizesGroup).getByRole('button', { name: /Half size \(22 × 34\)/ });
    expect(half).toHaveTextContent('1/8" = 1\'-0"');
    expect(half).toHaveAttribute('aria-pressed', 'false');
    // The items table marks the length as approximate.
    const table = screen.getByRole('region', { name: 'Items' });
    expect(within(table).getByText(/^≈ 20'/)).toBeInTheDocument();
    // Picking a size sends the factor; the server applies it to every view.
    await user.click(within(sizesGroup).getByRole('button', { name: /ARCH E1/ }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', body: { print_factor: 0.3667 } }),
      ),
    );
    expect(
      await screen.findByText('Print size set to 30 × 42 (ARCH E1) fitted to the page'),
    ).toBeInTheDocument();
  });

  it('keeps the plain scale card on vector sheets', async () => {
    setup();
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    const calibrate = within(panel).getByRole('button', { name: /calibrate from a dimension/i });
    expect(calibrate.className).not.toContain('bg-accent');
    expect(within(panel).getByText('Pick the scale printed on the sheet.')).toBeInTheDocument();
  });

  it('renders only the pipes near the view on a big sheet once zoomed in', async () => {
    // 40 x 40 short pipes spread over the 2592 x 1728 sheet: above the culling threshold.
    const pipes = Array.from({ length: 1600 }, (_, i) => {
      const x = 30 + (i % 40) * 63;
      const y = 30 + Math.floor(i / 40) * 42;
      return makePipe({
        id: `p${i}`,
        system: 'SAN',
        size_in: 4,
        points: [
          [x, y],
          [x + 20, y],
        ],
      });
    });
    const rect = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 1000, height: 700 }));
    try {
      const { user, container } = setup(detail({ pipes, fittings: [], fixtures: [] }));
      await screen.findByRole('heading', { name: 'P1.0A' });
      const count = () => container.querySelectorAll('.sv-pipe').length;
      // Fit: the whole sheet is in view, every pipe is drawn.
      await waitFor(() => expect(count()).toBe(1600));
      const zoomIn = screen.getByRole('button', { name: 'Zoom in' });
      for (let i = 0; i < 8; i += 1) await user.click(zoomIn);
      // After the view settles, only pipes in (and near) the view are in the DOM.
      await waitFor(() => expect(count()).toBeLessThan(800), { timeout: 3000 });
      expect(count()).toBeGreaterThan(0);
    } finally {
      rect.mockRestore();
    }
  });

  it('pans the drawing with the arrow keys when it has focus, never from the table', async () => {
    const rect = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 1000, height: 700 }));
    try {
      const { user, container } = setup();
      await screen.findByRole('heading', { name: 'P1.0A' });
      const drawing = screen.getByRole('group', { name: /^Drawing P1\.0A\. Arrow keys pan/ });
      expect(drawing).toHaveAttribute('tabindex', '0');
      expect(drawing).toHaveAttribute('aria-roledescription', 'drawing');
      const svg = container.querySelector<SVGSVGElement>('svg.sv-canvas')!;
      const viewBox = () => svg.getAttribute('viewBox');
      await waitFor(() => expect(viewBox()).not.toBeNull());
      // Zoom in so there is somewhere to pan to.
      const zoomIn = screen.getByRole('button', { name: 'Zoom in' });
      for (let i = 0; i < 4; i += 1) await user.click(zoomIn);
      let before = viewBox();
      await waitFor(
        () => {
          const now = viewBox();
          expect(now).toBe(before);
          before = now;
        },
        { timeout: 2000, interval: 300 },
      );
      const origin = () => viewBox()!.split(' ').slice(0, 2).map(Number) as [number, number];
      const start = origin();

      drawing.focus();
      await user.keyboard('{ArrowRight}');
      await waitFor(() => expect(origin()[0]).toBeGreaterThan(start[0]));
      const afterRight = origin();
      await user.keyboard('{Shift>}{ArrowDown}{/Shift}');
      await waitFor(() => expect(origin()[1]).toBeGreaterThan(afterRight[1]));
      const panned = viewBox();

      // Arrow keys in the items table move the active row and leave the drawing alone.
      const table = screen.getByRole('region', { name: 'Items' });
      await user.click(within(table).getByRole('tab', { name: /Pipes/ }));
      const grid = within(table).getByRole('grid', { name: 'Pipes' });
      const first = grid.querySelector<HTMLElement>('tbody tr[tabindex="0"]')!;
      first.focus();
      await user.keyboard('{ArrowDown}');
      expect(grid.querySelector('tr[data-index="1"]')).toHaveFocus();
      await new Promise((r) => setTimeout(r, 300));
      expect(viewBox()).toBe(panned);
    } finally {
      rect.mockRestore();
    }
  });

  it('marking a sheet reviewed offers the next sheet to review; unmarking is silent', async () => {
    const initial = detail();
    let current = initial.sheet;
    const next = makeSheet({ id: 'p-next', sheet_number: 'P1.0B', reviewed: false });
    const done = makeSheet({ id: 'p-done', sheet_number: 'P1.0C', reviewed: true });
    const { user, router, state } = setup(initial, {
      'GET /api/projects/proj/sheets': () => [current, next, done],
      [`PATCH /api/sheets/${SHEET_ID}`]: ({ body }) => {
        current = { ...current, ...(body as Partial<typeof current>) };
        state.detail = { ...state.detail, sheet: current };
        return current;
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Mark sheet reviewed' }));
    const toast = (await screen.findByText('Sheet reviewed', { selector: 'li *' })).closest('li')!;
    // Two flagged pipes are still open here: said in the toast, without a confirm dialog.
    expect(toast).toHaveTextContent('2 items still need review. 1 sheet left to review.');

    // Unmarking raises no toast (the one above is dismissed first).
    await user.click(within(toast).getByRole('button', { name: /dismiss|close/i }));
    await waitFor(() =>
      expect(screen.queryByText('Sheet reviewed', { selector: 'li *' })).toBeNull(),
    );
    await user.click(await screen.findByRole('button', { name: 'Sheet reviewed', pressed: true }));
    await waitFor(() => expect(current.reviewed).toBe(false));
    expect(screen.queryByText('Sheet reviewed', { selector: 'li *' })).toBeNull();

    // Marked again: the toast's action opens the next sheet in review mode.
    await user.click(await screen.findByRole('button', { name: 'Mark sheet reviewed' }));
    const again = (await screen.findByText('Sheet reviewed', { selector: 'li *' })).closest('li')!;
    await user.click(within(again).getByRole('button', { name: 'Review next sheet' }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/projects/proj/sheets/p-next'),
    );
    expect(router.state.location.search).toBe('?review=1');
  });

  it('shows a clear message when the sheet no longer exists', async () => {
    mockApi({
      'GET /api/meta': makeMeta(),
      [`GET /api/sheets/${SHEET_ID}`]: { status: 404, body: { detail: 'Sheet not found' } },
      'GET /api/projects/proj/sheets': [],
      'GET /api/projects/proj/jobs': [],
    });
    const { user, router } = renderRoute(PATH);
    expect(await screen.findByText('This sheet no longer exists')).toBeInTheDocument();
    // The header's back link and the empty state's action both lead to the sheet list.
    const links = screen.getAllByRole('link', { name: 'Back to sheets' });
    expect(links).toHaveLength(2);
    for (const link of links) expect(link).toHaveAttribute('href', '/projects/proj/sheets');
    // ... naming the sheet, so the list comes back to its card (Sheets then clears it).
    const states: unknown[] = [];
    const unsubscribe = router.subscribe((s) => states.push(s.location.state));
    await user.click(links[1]!);
    await waitFor(() => expect(router.state.location.pathname).toBe('/projects/proj/sheets'));
    expect(states).toContainEqual({ fromSheet: SHEET_ID });
    unsubscribe();
  });

  it('shows first-time hints once', async () => {
    resetHints();
    const { user } = setup();
    const hints = await screen.findByRole('complementary', { name: 'How to review this sheet' });
    // Tips, not the sheet queue.
    expect(hints).toHaveTextContent('Tips · Step 1 of 4');
    for (let step = 2; step <= 4; step++) {
      await user.click(within(hints).getByRole('button', { name: 'Next' }));
      expect(hints).toHaveTextContent(`${step} of 4`);
    }
    await user.click(within(hints).getByRole('button', { name: 'Got it' }));
    expect(
      screen.queryByRole('complementary', { name: 'How to review this sheet' }),
    ).not.toBeInTheDocument();
    expect(window.localStorage.getItem('estimator.viewer.hints.v1')).toBe('dismissed');
  });

  it('closes the first-time hints from any step, leaving focus on the drawing', async () => {
    resetHints();
    const { user } = setup();
    const hints = await screen.findByRole('complementary', { name: 'How to review this sheet' });
    await user.click(within(hints).getByRole('button', { name: 'Next' }));
    // Back to the first step: Back goes away, Next keeps the focus.
    await user.click(within(hints).getByRole('button', { name: 'Back' }));
    expect(within(hints).getByRole('button', { name: 'Next' })).toHaveFocus();
    await user.click(within(hints).getByRole('button', { name: 'Close tips' }));
    expect(
      screen.queryByRole('complementary', { name: 'How to review this sheet' }),
    ).not.toBeInTheDocument();
    expect(window.localStorage.getItem('estimator.viewer.hints.v1')).toBe('dismissed');
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toHaveAttribute('data-viewer-drawing');
  });

  it('moves the tips on when a step is done, and folds them into a pill', async () => {
    resetHints();
    const { user } = setup();
    const hints = await screen.findByRole('complementary', { name: 'How to review this sheet' });
    // Selecting an item is step 1's action.
    const table = screen.getByRole('region', { name: 'Items' });
    await user.click(within(table).getAllByRole('row')[1]!);
    await waitFor(() => expect(hints).toHaveTextContent('Step 2 of 4'));
    await user.click(within(hints).getByRole('button', { name: 'Hide tips' }));
    const pill = screen.getByRole('button', { name: /Tips/ });
    expect(pill).toHaveFocus();
    expect(pill).toHaveTextContent('2 of 4');
    expect(screen.queryByRole('complementary', { name: 'How to review this sheet' })).toBeNull();
    await user.click(pill);
    const again = screen.getByRole('complementary', { name: 'How to review this sheet' });
    expect(within(again).getByRole('button', { name: 'Next' })).toHaveFocus();
  });

  it('starts the tips at step 1 when ?review=1 opens on an item', async () => {
    resetHints();
    setup(detail(), {}, `${PATH}?review=1`);
    await screen.findByRole('complementary', { name: 'Selection' });
    await new Promise((r) => setTimeout(r, 200));
    const hints = screen.getByRole('complementary', { name: 'How to review this sheet' });
    expect(hints).toHaveTextContent('Step 1 of 4');
  });

  it('opens the shortcuts dialog with ?', async () => {
    const { user } = setup();
    await screen.findByRole('heading', { name: 'P1.0A' });
    await user.keyboard('?');
    expect(await screen.findByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
  });
});
