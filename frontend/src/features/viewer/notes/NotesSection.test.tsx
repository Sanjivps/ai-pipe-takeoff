/**
 * The viewer's Notes section: general and keyed notes from the API, keyed notes located on
 * the drawing, schedule flags that select their pipe.
 */
import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { SheetDetail } from '@/api/types';
import type { SheetNotesOut } from '@/features/specs/types';
import { makeMeta, makePipe, makeSheet, makeSheetDetail } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

const SHEET_ID = 'sheet';
const PATH = `/projects/proj/sheets/${SHEET_ID}`;

function detail(): SheetDetail {
  return makeSheetDetail({
    sheet: makeSheet({ id: SHEET_ID, sheet_number: 'P1.1', title: 'ENLARGED RESTROOM PLANS' }),
    pipes: [
      makePipe({
        id: 'branch',
        system: 'CW',
        size_in: 0.75,
        confidence: 0.55,
        notes: 'Schedule: WC CW 1"; drawn 3/4". Check the branch size.',
        points: [
          [100, 100],
          [300, 100],
        ],
      }),
    ],
    fittings: [],
    fixtures: [],
  });
}

const NOTES: SheetNotesOut = {
  sheet_id: SHEET_ID,
  read: true,
  blocks: [
    {
      heading: 'PLUMBING GENERAL NOTES:',
      kind: 'general',
      bbox: [800, 40, 1000, 120],
      items: [1, 2, 3, 4, 5, 6].map((n) => ({
        number: String(n),
        text: `GENERAL NOTE ${n}.`,
        bbox: [800, 40 + 10 * n, 1000, 48 + 10 * n],
        markers: [],
      })),
    },
    {
      heading: 'PLUMBING PLAN NOTES:',
      kind: 'keyed',
      bbox: [800, 140, 1000, 200],
      items: [
        {
          number: '1',
          text: '4" BUILDING DRAIN CONTINUES.',
          bbox: [800, 150, 1000, 158],
          markers: [0],
        },
        { number: '2', text: 'CW FROM RISER WR-1.', bbox: [800, 162, 1000, 170], markers: [1, 2] },
        { number: '3', text: 'SEE CIVIL.', bbox: [800, 174, 1000, 182], markers: [] },
      ],
    },
  ],
  markers: [
    { number: '1', bbox: [400, 300, 415, 313], shape: 'hexagon', block: 1, item: 0 },
    { number: '2', bbox: [200, 500, 215, 513], shape: 'hexagon', block: 1, item: 1 },
    { number: '2', bbox: [600, 500, 615, 513], shape: 'hexagon', block: 1, item: 1 },
  ],
  specifications: [],
  schedule_flags: [
    {
      pipe_id: 'branch',
      fixture_tag: 'WC',
      fixture_type: 'water_closet',
      system: 'CW',
      schedule_size_in: 1,
      drawn_size_in: 0.75,
      reason: 'Schedule: WC CW 1"; drawn 3/4". Check the branch size.',
      fixture_bbox: [305, 95, 325, 110],
      resolved: false,
    },
  ],
};

function setup(notes: SheetNotesOut | { status: number } = NOTES) {
  const api = mockApi({
    'GET /api/meta': makeMeta(),
    [`GET /api/sheets/${SHEET_ID}`]: detail(),
    [`GET /api/sheets/${SHEET_ID}/notes`]: notes,
    'GET /api/projects/proj/sheets': [detail().sheet],
    'GET /api/projects/proj/jobs': [],
    'GET /api/projects/proj': { status: 404, body: { detail: 'not needed' } },
  });
  return { ...renderRoute(PATH), api };
}

describe('NotesSection', () => {
  it('lists general and keyed notes and collapses long general blocks', async () => {
    const { user } = setup();
    const panel = await screen.findByRole('complementary', { name: 'Sheet details' });
    expect(await within(panel).findByText('Plumbing General Notes')).toBeInTheDocument();
    expect(within(panel).getByText('GENERAL NOTE 4.')).toBeInTheDocument();
    expect(within(panel).queryByText('GENERAL NOTE 5.')).not.toBeInTheDocument();
    await user.click(within(panel).getByRole('button', { name: 'Show all 6 notes' }));
    expect(within(panel).getByText('GENERAL NOTE 6.')).toBeInTheDocument();
    // a keyed note whose number is not on the plan says so
    expect(within(panel).getByText('Not found on the drawing')).toBeInTheDocument();
    expect(within(panel).getByText('9 notes')).toBeInTheDocument();
  });

  it('rings a keyed note’s numbers on the drawing', async () => {
    const { user } = setup();
    // The drawing's capitals in title case, and one period before "Show".
    const note = await screen.findByRole('button', {
      name: 'Keyed note 2: CW From Riser WR-1. Show 2 places on the drawing',
    });
    expect(note).toHaveAccessibleName(/Show 2 places on the drawing/);
    expect(document.querySelector('[data-layer="note-markers"]')).toBeNull();
    await user.click(note);
    await waitFor(() =>
      expect(document.querySelectorAll('[data-layer="note-markers"] rect')).toHaveLength(2),
    );
    expect(note).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Clear the marked notes' }));
    expect(document.querySelector('[data-layer="note-markers"]')).toBeNull();
  });

  it('selects the pipe of a schedule flag', async () => {
    const { user } = setup();
    const flag = await screen.findByRole('button', { name: /WC .*schedule 1", drawn 3\/4"/ });
    await user.click(flag);
    expect(await screen.findByRole('complementary', { name: 'Selection' })).toBeInTheDocument();
  });

  it('shows nothing when the server has no notes for the sheet', async () => {
    setup({ status: 404 });
    await screen.findByRole('complementary', { name: 'Sheet details' });
    await waitFor(() => expect(screen.queryByText('Plumbing General Notes')).toBeNull());
    expect(screen.queryByRole('heading', { name: 'Notes' })).toBeNull();
  });
});
