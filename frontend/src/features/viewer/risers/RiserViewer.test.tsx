/**
 * Riser marks and in-line components in the viewer: the riser label on the drawing with the
 * vertical pipe it adds, the inspector's Riser section (measured length and basis, override),
 * and a valve's tag field.
 */
import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { FittingOut, RiserReport, SheetDetail } from '@/api/types';
import { runForMark } from '@/features/risers/api';

import { placeRiserLabels } from './placeLabels';
import { riserLabel, verticalText } from './riserText';
import { makeFitting, makeMeta, makeSheet, makeSheetDetail } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

const SHEET_ID = 'sheet';
const PATH = `/projects/proj/sheets/${SHEET_ID}`;

const RISER = makeFitting({
  id: 'r1',
  type: 'riser',
  system: 'SAN',
  size_in: 4,
  x: 200,
  y: 200,
  tag: 'WS-1',
  riser: { note: '4"S UP', direction: 'up', kind: 'turn', level: 'LEVEL 1', roof: false },
});
const VALVE = makeFitting({
  id: 'v1',
  type: 'ball_valve',
  system: 'HWR',
  size_in: 0.5,
  x: 400,
  y: 300,
  tag: 'BV-1',
});

const REPORT: RiserReport = {
  levels: [
    { name: 'LEVEL 1', elevation_ft: 0, source: 'drawing', sheet: 'P2.1' },
    { name: 'LEVEL 2', elevation_ft: 14, source: 'drawing', sheet: 'P2.1' },
  ],
  runs: [
    {
      key: 'WS1',
      tag: 'WS-1',
      system: 'SAN',
      size_in: 4,
      size_label: '4"',
      existing: false,
      material: 'Cast Iron No-Hub (CISPI 301)',
      bottom_level: 'LEVEL 1',
      top_level: 'LEVEL 2',
      bottom_elevation_ft: 0,
      top_elevation_ft: 14,
      vertical_ft: 14,
      basis: 'Riser WS-1: LEVEL 1 0\'-0" to LEVEL 2 14\'-0" = 14 LF',
      problem: null,
      mark_ids: ['r1'],
      sheets: ['P1.0'],
      levels: ['LEVEL 1'],
      counted: true,
    },
  ],
  warnings: [],
  total_vertical_ft: 14,
};

function detail(fittings: FittingOut[] = [RISER, VALVE]): SheetDetail {
  return makeSheetDetail({
    sheet: makeSheet({ id: SHEET_ID, sheet_number: 'P1.0', title: 'PLUMBING PLAN - LEVEL 1' }),
    pipes: [],
    fittings,
    fixtures: [],
  });
}

function setup(fittings?: FittingOut[]) {
  const state = { detail: detail(fittings) };
  const api = mockApi({
    'GET /api/meta': makeMeta(),
    [`GET /api/sheets/${SHEET_ID}`]: () => state.detail,
    'GET /api/projects/proj/sheets': () => [state.detail.sheet],
    'GET /api/projects/proj/jobs': [],
    'GET /api/projects/proj': { status: 404, body: { detail: 'not needed' } },
    'GET /api/projects/proj/risers': REPORT,
    [`GET /api/sheets/${SHEET_ID}/history`]: [],
    'PATCH /api/fittings/:id': ({ params, body }) => {
      const fittings = state.detail.fittings.map((f) =>
        f.id === params.id
          ? ({ ...f, ...(body as Partial<FittingOut>), status: 'edited' } as FittingOut)
          : f,
      );
      state.detail = { ...state.detail, fittings };
      return fittings.find((f) => f.id === params.id);
    },
  });
  return { ...renderRoute(PATH), api };
}

describe('riser helpers', () => {
  it('labels a riser with its tag, direction and vertical pipe', () => {
    expect(runForMark(REPORT, 'r1')?.key).toBe('WS1');
    expect(runForMark(REPORT, 'nope')).toBeNull();
    expect(verticalText(REPORT.runs[0]!)).toBe(`14'-0"`);
    expect(verticalText({ ...REPORT.runs[0]!, vertical_ft: 13.5 })).toBe(`13'-6"`);
    expect(verticalText(null)).toBe('—');
    expect(riserLabel(RISER, REPORT)).toEqual({ text: `WS-1 ↑ 14'-0"`, ok: true });
    expect(riserLabel({ ...RISER, riser: { direction: 'down' } }, undefined)).toEqual({
      text: 'WS-1 ↓ —',
      ok: false,
    });
  });
});

/** A riser label's box in sheet units (mk = 1 in tests): marker position + rect offset. */
function labelBox(container: HTMLElement, id: string) {
  const g = container.querySelector<SVGGElement>(`[data-riser-label="${id}"]`)!;
  const rect = g.querySelector('rect')!;
  const x = parseFloat(g.style.getPropertyValue('--x')) + Number(rect.getAttribute('x'));
  const y = parseFloat(g.style.getPropertyValue('--y')) + Number(rect.getAttribute('y'));
  return {
    x0: x,
    y0: y,
    x1: x + Number(rect.getAttribute('width')),
    y1: y + Number(rect.getAttribute('height')),
  };
}

describe('riser label placement', () => {
  const at = (id: string, x: number, y: number, text: string) => ({
    id,
    x,
    y,
    text,
    short: text.split(' ').slice(0, 2).join(' '),
    ok: true,
  });

  it('keeps the default spot right of the marker when nothing is in the way', () => {
    const [a] = placeRiserLabels([at('a', 100, 100, `WS-1 ↑ 14'-0"`)], 1);
    expect(a).toMatchObject({ dx: 8, dy: -7, hidden: false, text: `WS-1 ↑ 14'-0"` });
  });

  it('shortens, then hides, a label with no free spot', () => {
    // A ring of risers boxing the middle one in on every side.
    const ring = [-40, -20, 0, 20, 40].flatMap((dx) =>
      [-30, -16, 0, 16, 30].map((dy) => at(`r${dx},${dy}`, 200 + dx, 200 + dy, 'X')),
    );
    const placed = placeRiserLabels(
      [...ring.filter((r) => r.id !== 'r0,0'), at('mid', 200, 200, `WR-1 ↑ 14'-0"`)],
      1,
    );
    const mid = placed.find((p) => p.id === 'mid')!;
    expect(mid.hidden || mid.text === 'WR-1 ↑').toBe(true);
  });
});

describe('Risers and valves in the viewer', () => {
  it('places labels of risers next to each other so they do not cover each other', async () => {
    const WR2 = { ...RISER, id: 'r2', tag: 'WS-2', x: 220, y: 200 };
    const { container } = setup([RISER, WR2]);
    await waitFor(() =>
      expect(container.querySelector('[data-riser-label="r1"]')?.textContent).toBe(`WS-1 ↑ 14'-0"`),
    );
    const a = labelBox(container, 'r1');
    const b = labelBox(container, 'r2');
    expect([a.x0, a.y1, b.x0, b.y1].every(Number.isFinite)).toBe(true);
    expect(a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1).toBe(false);
    // One of the two moved off the default spot (flipped left or stepped down/up).
    const moved = ['r1', 'r2'].some(
      (id) =>
        container.querySelector(`[data-riser-label="${id}"] rect`)?.getAttribute('x') !== '8' ||
        container.querySelector(`[data-riser-label="${id}"] rect`)?.getAttribute('y') !== '-7',
    );
    expect(moved).toBe(true);
    // WS-2 is not in the riser report: still the amber, unmeasured label.
    expect(container.querySelector('[data-riser-label="r2"]')).toHaveAttribute('data-unmeasured');
    expect(container.querySelector('[data-riser-label="r2"]')?.textContent).toBe('WS-2 ↑ —');
  });

  it('shows the riser label on the drawing and edits the riser from the inspector', async () => {
    const { user, api, container } = setup();
    await waitFor(() =>
      expect(container.querySelector('[data-riser-label="r1"]')?.textContent).toBe(`WS-1 ↑ 14'-0"`),
    );

    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('tab', { name: /Fittings/ }));
    await user.click(within(table).getAllByText('Sanitary / Waste')[0]!);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getAllByText('Riser').length).toBeGreaterThan(0);
    expect(await within(inspector).findByText(`14'-0"`)).toBeInTheDocument();
    expect(
      within(inspector).getByText(/LEVEL 1 0'-0" to LEVEL 2 14'-0" = 14 LF/),
    ).toBeInTheDocument();

    const length = within(inspector).getByLabelText(/Vertical length/);
    await user.type(length, '9{Enter}');
    await waitFor(() => {
      const patch = api.calls.find((c) => c.method === 'PATCH' && c.path === '/api/fittings/r1');
      expect((patch?.body as { riser?: unknown } | undefined)?.riser).toMatchObject({
        length_ft: 9,
        level: 'LEVEL 1',
        direction: 'up',
      });
    });
  });

  it('edits a valve tag', async () => {
    const { user, api } = setup();
    const table = await screen.findByRole('region', { name: 'Items' });
    await user.click(within(table).getByRole('tab', { name: /Fittings/ }));
    await user.click(within(table).getAllByText('Hot Water Return')[0]!);
    const inspector = await screen.findByRole('complementary', { name: 'Selection' });
    expect(within(inspector).getByText('Valve / in-line component')).toBeInTheDocument();
    const tag = within(inspector).getByRole('textbox', { name: 'Tag' });
    await user.clear(tag);
    await user.type(tag, 'bv-2{Enter}');
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/fittings/v1',
          body: { tag: 'BV-2' },
        }),
      ),
    );
  });
});
