/** Takeoff tab: approval status and approving, and "Show on drawing" for each line. */
import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ApprovalInfo, Takeoff, TakeoffLine } from '@/api/types';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSheet, makeTakeoff } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

const URL = `/projects/${PROJECT_ID}/takeoff`;
const sheets = [
  makeSheet({ id: 's1', sheet_number: 'P1.0A', reviewed: true }),
  makeSheet({ id: 's2', sheet_number: 'P1.0B' }),
];

const FLAGGED =
  '3 items are still flagged for review (P1.0A: 3). Open the sheet and check them before you export.';
const UNREVIEWED = '1 sheet in the takeoff is not marked reviewed yet (P1.0B).';

function approval(overrides: Partial<ApprovalInfo> = {}): ApprovalInfo {
  return {
    approved: true,
    stale: false,
    approved_by: 'Dana Estimator',
    approved_at: '2026-10-21T15:04:00Z',
    note: 'Bid set rev B',
    takeoff_hash: 'h1',
    ...overrides,
  };
}

function takeoff(overrides: Partial<Takeoff> = {}): Takeoff {
  const base = makeTakeoff({ project_id: PROJECT_ID });
  const pipe: TakeoffLine = {
    ...base.lines[0]!,
    item_refs: [
      { sheet_id: 's1', sheet_label: 'P1.0A', kind: 'pipe', id: 'pa' },
      { sheet_id: 's1', sheet_label: 'P1.0A', kind: 'pipe', id: 'pb' },
    ],
  };
  const tee: TakeoffLine = {
    ...base.lines[0]!,
    category: 'fitting',
    description: '4" Tee — Sanitary / Waste',
    item_type: 'tee',
    material: null,
    unit: 'EA',
    quantity: 3,
    quantity_with_waste: 3,
    waste_pct: 0,
    sticks: null,
    sheets: ['P1.0A', 'P1.0B'],
    by_sheet: { 'P1.0A': 1, 'P1.0B': 2 },
    item_refs: [
      { sheet_id: 's2', sheet_label: 'P1.0B', kind: 'fitting', id: 'f2' },
      { sheet_id: 's1', sheet_label: 'P1.0A', kind: 'fitting', id: 'f1' },
      { sheet_id: 's2', sheet_label: 'P1.0B', kind: 'fitting', id: 'f3' },
    ],
  };
  return { ...base, lines: [pipe, tee], warnings: [FLAGGED, UNREVIEWED], ...overrides };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Takeoff approval', () => {
  it('approves the takeoff with a note after showing the open review work', async () => {
    const { api, state } = mockProjectServer(
      { sheets, takeoff: takeoff() },
      {
        'POST /api/projects/:pid/approve': ({ body }) => {
          const note = (body as { note: string | null }).note;
          state.takeoff = { ...state.takeoff, approval: approval({ note }) };
          return { approval: approval({ note }), warnings: [UNREVIEWED] };
        },
      },
    );
    const { user } = renderRoute(URL);

    const panel = await screen.findByRole('region', { name: 'Not approved yet' });
    await user.click(within(panel).getByRole('button', { name: 'Approve takeoff' }));

    const dialog = await screen.findByRole('dialog', { name: 'Approve the takeoff' });
    const alert = within(dialog).getByRole('alert');
    // The open review work in one line, not the warnings again.
    expect(alert).toHaveTextContent('Review isn’t finished');
    expect(alert).toHaveTextContent(
      '3 items that need review and 1 sheet not reviewed are still open.',
    );
    await user.type(within(dialog).getByRole('textbox', { name: /note/i }), 'Bid set rev B');
    await user.click(within(dialog).getByRole('button', { name: 'Approve takeoff' }));

    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'POST')?.body).toEqual({ note: 'Bid set rev B' }),
    );
    // Approved with review still open: an amber badge, and the sentence says what is open.
    const approved = await screen.findByRole('region', { name: 'Approved, review open' });
    expect(approved).toHaveTextContent(
      /Approved by Dana Estimator on .*, with 3 items that need review and 1 sheet not reviewed still open\./,
    );
    expect(approved).toHaveTextContent('“Bid set rev B”');
    expect(within(approved).getByText('Approved, review open')).toHaveAttribute(
      'data-status',
      'needs_review',
    );
    expect(await screen.findByText('Takeoff approved with open review work')).toBeInTheDocument();
    // The button that opened the dialog is gone; focus lands on the approval heading, not <body>.
    await waitFor(() =>
      expect(document.activeElement).toBe(document.getElementById('takeoff-approval')),
    );
  });

  it('says when the takeoff changed since approval and re-approves', async () => {
    const { api } = mockProjectServer(
      { sheets, takeoff: takeoff({ approval: approval({ stale: true }) }) },
      {
        'POST /api/projects/:pid/approve': { approval: approval(), warnings: [] },
      },
    );
    const { user } = renderRoute(URL);
    const panel = await screen.findByRole('region', {
      name: 'Changed since approval',
    });
    expect(panel).toHaveTextContent('The quantities have changed since.');
    expect(within(panel).getByRole('link', { name: 'See what changed' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/activity`,
    );
    await user.click(within(panel).getByRole('button', { name: 'Re-approve takeoff' }));
    const dialog = await screen.findByRole('dialog', { name: 'Re-approve the takeoff' });
    // The approval's note carries over unless the estimator changes it.
    expect(within(dialog).getByRole('textbox', { name: /Note/ })).toHaveValue('Bid set rev B');
    await user.click(within(dialog).getByRole('button', { name: 'Re-approve takeoff' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', body: { note: 'Bid set rev B' } }),
      ),
    );
  });

  it('withdraws an approval after confirmation', async () => {
    const { api, state } = mockProjectServer(
      { sheets, takeoff: takeoff({ approval: approval(), warnings: [] }) },
      {
        'DELETE /api/projects/:pid/approve': () => {
          state.takeoff = { ...state.takeoff, approval: null };
          return { status: 204 };
        },
      },
    );
    const { user } = renderRoute(URL);
    // Nothing left to review: the plain green approval.
    const panel = await screen.findByRole('region', { name: 'Approved' });
    expect(panel).toHaveTextContent(
      /Approved by Dana Estimator on [^,]+, [^,]+, [^,]+\.“Bid set rev B”/,
    );
    expect(within(panel).getByText('Approved')).toHaveAttribute('data-status', 'approved');
    expect(within(panel).queryByRole('button', { name: /approve takeoff/i })).toBeNull();
    await user.click(within(panel).getByRole('button', { name: 'Withdraw approval' }));
    const dialog = await screen.findByRole('dialog', { name: 'Withdraw the approval?' });
    await user.click(within(dialog).getByRole('button', { name: 'Withdraw approval' }));
    await waitFor(() => expect(api.calls.some((c) => c.method === 'DELETE')).toBe(true));
    expect(await screen.findByRole('region', { name: 'Not approved yet' })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.activeElement).toBe(document.getElementById('takeoff-approval')),
    );
  });

  it('shows a refused approval as an error', async () => {
    mockProjectServer(
      { sheets, takeoff: takeoff() },
      {
        'POST /api/projects/:pid/approve': {
          status: 403,
          body: { detail: 'Only an estimator or an admin can approve the takeoff.' },
        },
      },
    );
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Approve takeoff' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Approve takeoff' }));
    expect(
      await screen.findByText('Only an estimator or an admin can approve the takeoff.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument(); // stays open to retry
  });
});

describe('Show on drawing', () => {
  it('links a line on one sheet straight to its items', async () => {
    mockProjectServer({ sheets, takeoff: takeoff() });
    renderRoute(URL);
    const link = await screen.findByRole('link', {
      name: 'Show 4" PVC DWV Sch 40 — Sanitary / Waste on the drawing',
    });
    const href = link.getAttribute('href')!;
    expect(href.startsWith(`/projects/${PROJECT_ID}/sheets/s1?`)).toBe(true);
    const params = new URLSearchParams(href.split('?')[1]);
    expect(params.get('highlight')).toBe('pa,pb');
    expect(params.get('label')).toBe('4" PVC DWV Sch 40 — Sanitary / Waste');
  });

  it('asks which sheet when a line spans several', async () => {
    mockProjectServer(
      { sheets, takeoff: takeoff() },
      {
        'GET /api/sheets/:sid': { status: 404, body: { detail: 'Sheet not found' } },
      },
    );
    const { user, router } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'Show 4" Tee — Sanitary / Waste on the drawing' }),
    );
    const menu = await screen.findByRole('menu');
    const items = within(menu).getAllByRole('menuitem');
    // Each sheet with the line's quantity on it.
    expect(items.map((i) => i.textContent)).toEqual(['P1.0A1 EA', 'P1.0B2 EA']);
    await user.click(items[1]!);
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/sheets/s2`),
    );
    expect(new URLSearchParams(router.state.location.search).get('highlight')).toBe('f2,f3');
  });

  it('offers nothing for a line without items (older server)', async () => {
    const t = takeoff();
    mockProjectServer({
      sheets,
      takeoff: { ...t, lines: t.lines.map((l) => ({ ...l, item_refs: [] })) },
    });
    renderRoute(URL);
    await screen.findByRole('region', { name: 'Not approved yet' });
    expect(screen.queryByRole('link', { name: /on the drawing/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /on the drawing/ })).toBeNull();
  });
});
