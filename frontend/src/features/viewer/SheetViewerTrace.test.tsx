/**
 * Viewer traceability: `?highlight=` from a takeoff line or the activity log, and the
 * History sections of the inspector (item and sheet).
 */
import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SheetDetail } from '@/api/types';
import { makeEvent } from '@/features/history/testData';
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

const SHEET_ID = 'sheet';
const PATH = `/projects/proj/sheets/${SHEET_ID}`;

function detail(): SheetDetail {
  return makeSheetDetail({
    sheet: makeSheet({ id: SHEET_ID, sheet_number: 'P1.0A' }),
    pipes: [
      makePipe({
        id: 'pa',
        system: 'SAN',
        size_in: 4,
        points: [
          [100, 100],
          [300, 100],
        ],
      }),
      makePipe({
        id: 'pb',
        system: 'SAN',
        size_in: 4,
        points: [
          [100, 300],
          [300, 300],
        ],
      }),
      makePipe({
        id: 'pc',
        system: 'VENT',
        size_in: 2,
        points: [
          [500, 300],
          [700, 300],
        ],
      }),
    ],
    fittings: [makeFitting({ id: 'f1', x: 300, y: 100 })],
    fixtures: [makeFixture({ id: 'x1', tag: 'WC' })],
  });
}

function setup(path: string, history: Parameters<typeof mockApi>[0] = {}) {
  const api = mockApi({
    'GET /api/meta': makeMeta(),
    [`GET /api/sheets/${SHEET_ID}`]: detail(),
    'GET /api/projects/proj/sheets': [detail().sheet],
    'GET /api/projects/proj/jobs': [],
    [`GET /api/sheets/${SHEET_ID}/history`]: [],
    ...history,
  });
  return { ...renderRoute(path), api };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Show on drawing', () => {
  it('selects and traces the items from a takeoff line, and clears on dismiss', async () => {
    const label = encodeURIComponent('4" PVC DWV Sch 40 — Sanitary / Waste');
    const { user, router, container } = setup(`${PATH}?highlight=pa,pb&label=${label}&review=1`);

    expect(await screen.findByText('Showing 2 items from the takeoff')).toBeInTheDocument();
    expect(screen.getByText(/4" PVC DWV Sch 40 — Sanitary \/ Waste/)).toBeInTheDocument();
    // Both pipes are selected (the inspector shows the multi-selection) and traced.
    expect(await screen.findByRole('complementary', { name: 'Selection' })).toBeInTheDocument();
    expect(container.querySelectorAll('[data-layer="highlight"] polyline')).toHaveLength(2);

    await user.click(screen.getByRole('button', { name: 'Stop showing these items' }));
    expect(screen.queryByText('Showing 2 items from the takeoff')).toBeNull();
    expect(container.querySelector('[data-layer="highlight"]')).toBeNull();
    expect(screen.getByRole('complementary', { name: 'Sheet details' })).toBeInTheDocument();
    // The link parameters are dropped, the rest of the URL kept.
    await waitFor(() => expect(router.state.location.search).toBe('?review=1'));
  });

  it('says when some items are no longer on the sheet', async () => {
    setup(`${PATH}?highlight=pa,gone1,gone2&from=activity`);
    expect(
      await screen.findByText(
        'Showing 1 of 3 items from the activity log. The others were changed or removed since.',
      ),
    ).toBeInTheDocument();
    // One item: the item inspector opens on it.
    expect(await screen.findByRole('complementary', { name: 'Selection' })).toHaveTextContent(
      'Pipe',
    );
  });

  it('handles ids of every kind', async () => {
    const { container } = setup(`${PATH}?highlight=f1,x1`);
    expect(await screen.findByText('Showing 2 items from the takeoff')).toBeInTheDocument();
    expect(container.querySelectorAll('[data-layer="highlight"] circle')).toHaveLength(1);
    expect(container.querySelectorAll('[data-layer="highlight"] rect')).toHaveLength(1);
  });
});

describe('Inspector history', () => {
  it('shows the sheet’s history when nothing is selected', async () => {
    setup(PATH, {
      [`GET /api/sheets/${SHEET_ID}/history`]: [
        makeEvent({
          entity_type: 'scale',
          action: 'scale',
          summary: 'Set the scale of P1.0A to 1/8" = 1\'-0"',
          before: { scale: '1/4" = 1\'-0"' },
          after: { scale: '1/8" = 1\'-0"' },
        }),
      ],
    });
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    const list = await within(panel).findByRole('list', { name: 'Sheet history' });
    expect(list).toHaveTextContent('Set the scale of P1.0A to 1/8" = 1\'-0"');
    expect(list).toHaveTextContent('Dana Estimator');
    expect(list).toHaveTextContent('Scale1/4" = 1\'-0"→1/8" = 1\'-0"');
  });

  it('shows the selected item’s history, including bulk edits that touched it', async () => {
    const { api } = setup(`${PATH}?highlight=pc`, {
      [`GET /api/sheets/${SHEET_ID}/history`]: ({ query }) =>
        query.get('entity_id') === 'pc'
          ? [
              makeEvent({
                entity_type: 'pipe',
                action: 'bulk',
                entity_id: null,
                summary: 'Changed 3 pipes to Vent',
                item_ids: ['pa', 'pb', 'pc'],
                item_count: 3,
                before: { pc: { system: 'SAN' }, pa: { system: 'CW' } },
                after: { system: 'VENT' },
              }),
            ]
          : [],
    });
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    const list = await within(inspector).findByRole('list', { name: 'Item history' });
    expect(list).toHaveTextContent('Changed 3 pipes to Vent');
    expect(list).toHaveTextContent('SystemSanitary / Waste→Vent');
    expect(
      api.calls.some((c) => c.path.endsWith('/history') && c.query.get('entity_id') === 'pc'),
    ).toBe(true);
  });

  it('says when an item was never changed', async () => {
    setup(`${PATH}?highlight=pa`);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(await within(inspector).findByText('Not changed since it was detected.')).toBeVisible();
  });
});
