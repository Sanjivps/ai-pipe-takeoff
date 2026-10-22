/**
 * The sheet viewer for a view-only account: the drawing, items, history and the Measure tool;
 * no editing tools, inspector edits, verify/delete, sheet review, re-analysis or scale
 * changes, and the editing shortcuts do nothing. Also the "Back to comparison" link of a
 * comparison row opened on the drawing.
 */
import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { SheetDetail } from '@/api/types';
import {
  makeFitting,
  makeFixture,
  makeMeta,
  makePipe,
  makeSheet,
  makeSheetDetail,
} from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCanEdit: () => false,
}));

const SHEET_ID = 'sheet';
const PATH = `/projects/proj/sheets/${SHEET_ID}`;

function detail(): SheetDetail {
  return makeSheetDetail({
    sheet: makeSheet({ id: SHEET_ID, sheet_number: 'P1.0A' }),
    pipes: [
      makePipe({
        id: 'pa',
        system: 'UNKNOWN',
        size_in: 4,
        points: [
          [100, 100],
          [300, 100],
        ],
      }),
    ],
    fittings: [makeFitting({ id: 'f1', x: 300, y: 100 })],
    fixtures: [makeFixture({ id: 'x1', tag: 'WC' })],
    style_stats: [
      {
        style: 's1',
        width: 1,
        color: '#000000',
        dashes: '',
        layer: '',
        n_segments: 12,
        total_length: 900,
        ortho_ratio: 1,
        label_hits: 3,
        classification: 'SAN',
        score: 0.9,
        sample: null,
      },
    ],
  });
}

function setup(path = PATH) {
  const api = mockApi({
    'GET /api/meta': makeMeta(),
    [`GET /api/sheets/${SHEET_ID}`]: detail(),
    'GET /api/projects/proj/sheets': [detail().sheet],
    'GET /api/projects/proj/jobs': [],
    [`GET /api/sheets/${SHEET_ID}/history`]: [],
  });
  return { ...renderRoute(path), api };
}

const changes = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.method !== 'GET');

describe('SheetViewer (view-only account)', () => {
  it('offers only the tools that change nothing', async () => {
    const { api } = setup();
    expect(await screen.findByRole('heading', { name: 'P1.0A' })).toBeInTheDocument();
    const tools = screen.getByRole('navigation', { name: 'Tools' });
    for (const name of ['Select', 'Pan', 'Measure']) {
      expect(within(tools).getByRole('button', { name })).toBeInTheDocument();
    }
    for (const name of [
      'Draw pipe',
      'Count fixture',
      'Add fitting',
      'Count by example',
      'Calibrate scale',
      /^Undo/,
      /^Redo/,
    ]) {
      expect(within(tools).queryByRole('button', { name })).not.toBeInTheDocument();
    }

    // Header: the account is view-only; no sheet review or re-analysis.
    expect(screen.getByText('View only')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /sheet reviewed/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /re-analyze/i })).not.toBeInTheDocument();

    // Sheet panel: the scale is shown, not set; line styles are listed, not changed.
    const panel = screen.getByRole('complementary', { name: 'Sheet details' });
    expect(within(panel).getByText('Read from the drawing')).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: /Calibrate/ })).not.toBeInTheDocument();
    expect(within(panel).queryByText('Set the sheet scale')).not.toBeInTheDocument();
    expect(
      within(panel).queryByRole('button', { name: 'Edit sheet number and title' }),
    ).not.toBeInTheDocument();
    // Line styles: what each line was read as, as text (no disabled selects).
    expect(within(panel).queryByRole('combobox', { name: /What the/ })).not.toBeInTheDocument();
    expect(within(panel).getByRole('heading', { name: 'Line styles' })).toBeInTheDocument();
    expect(
      within(within(panel).getByRole('list', { name: 'Line styles on this sheet' })).getByText(
        'Sanitary / Waste',
      ),
    ).toBeInTheDocument();
    expect(changes(api)).toEqual([]);
  });

  it('shows an item without editing controls, and the editing keys do nothing', async () => {
    const { user, api } = setup();
    // The header's count is a plain status for a view-only account, not a review button.
    expect(await screen.findByText(/needs? review$/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /needs review/i })).not.toBeInTheDocument();

    // N still steps through flagged items.
    await user.keyboard('n');
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('Needs review')).toBeInTheDocument();
    // Values are shown as text, not as disabled controls.
    expect(within(inspector).getByText('System').nextElementSibling).toHaveTextContent('No system');
    expect(within(inspector).getByText('Size').nextElementSibling).toHaveTextContent('4"');
    expect(within(inspector).getByText('Existing').nextElementSibling).toHaveTextContent('No');
    expect(within(inspector).queryByRole('radio', { name: /Vent/ })).not.toBeInTheDocument();
    expect(within(inspector).queryByRole('combobox', { name: 'Size' })).not.toBeInTheDocument();
    expect(within(inspector).queryByRole('switch', { name: /Existing/ })).not.toBeInTheDocument();
    expect(
      within(inspector).queryByRole('button', { name: /Mark verified/ }),
    ).not.toBeInTheDocument();
    expect(within(inspector).queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument();

    // Enter (verify), Delete, P (draw pipe), K (calibrate), Ctrl+Z: nothing happens.
    await user.keyboard('{Enter}');
    await user.keyboard('{Delete}');
    await user.keyboard('p');
    await user.keyboard('k');
    await user.keyboard('{Control>}z{/Control}');
    const tools = screen.getByRole('navigation', { name: 'Tools' });
    expect(within(tools).getByRole('button', { name: 'Select' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    // M (measure) is allowed.
    await user.keyboard('m');
    await waitFor(() =>
      expect(within(tools).getByRole('button', { name: 'Measure' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    expect(changes(api)).toEqual([]);
  });

  it('links a comparison row back to its manual takeoff', async () => {
    setup(`${PATH}?highlight=pa&label=4%22+Sanitary&from=compare&ref=b1`);
    expect(await screen.findByText('Showing 1 item from the comparison')).toBeInTheDocument();
    const back = screen.getByRole('link', { name: 'Back to comparison' });
    expect(back).toHaveAttribute('href', '/projects/proj/compare?takeoff=b1');
  });
});
