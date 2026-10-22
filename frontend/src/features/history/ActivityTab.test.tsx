import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSheet } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { HISTORY_PAGE } from './api';
import { makeEvent } from './testData';
import type { AuditEventOut } from './types';

const URL = `/projects/${PROJECT_ID}/activity`;
const sheets = [makeSheet({ id: 's1', sheet_number: 'P1.0A', title: 'PLUMBING PLAN' })];

// A fixed afternoon, so "Today" and "Yesterday" never straddle midnight.
const NOW = new Date(2026, 9, 21, 15, 0);
const iso = (hoursAgo: number) => new Date(NOW.getTime() - hoursAgo * 3600_000).toISOString();

function feed(): AuditEventOut[] {
  return [
    makeEvent({ id: 50, created_at: iso(0.1) }),
    makeEvent({
      id: 49,
      entity_type: 'fitting',
      action: 'bulk',
      entity_id: null,
      summary: 'Deleted 4 fittings',
      item_ids: ['f1', 'f2', 'f3', 'f4'],
      item_count: 4,
      created_at: iso(0.2),
    }),
    makeEvent({
      id: 48,
      entity_type: 'sheet',
      entity_id: 'gone',
      sheet_id: 'gone',
      sheet_label: 'P9.9',
      action: 'update',
      summary: 'Excluded P9.9 from the takeoff',
      before: { included: true },
      after: { included: false },
      actor_name: 'Ari Admin',
      actor_id: 'u2',
      created_at: iso(0.3),
    }),
    makeEvent({
      id: 47,
      entity_type: 'document',
      entity_id: 'd1',
      sheet_id: null,
      sheet_label: null,
      action: 'analyze',
      summary: 'Analyzed Plumbing Set.pdf: 7 sheets, 4 analyzed, found 120 pipes',
      before: null,
      after: { sheets: 7, pipes: 120 },
      actor_id: null,
      actor_name: 'System',
      created_at: iso(30),
    }),
  ];
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('ActivityTab', () => {
  it('lists the project history by day with who, what, values and links', async () => {
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': () => feed(),
        'GET /api/projects/:pid/history/people': [],
      },
    );
    renderRoute(URL);

    expect(await screen.findByRole('heading', { name: 'Activity' })).toBeInTheDocument();
    const todayGroup = await screen.findByRole('region', { name: 'Today' });
    const items = within(todayGroup).getAllByRole('listitem');
    expect(items).toHaveLength(3);

    const first = items[0]!;
    expect(first).toHaveTextContent('Changed 2" Vent pipe to 3"');
    expect(first).toHaveTextContent('Dana Estimator');
    expect(within(first).getByText('Size').nextSibling).toHaveTextContent('2"→3"');
    expect(within(first).getByRole('link', { name: 'P1.0A' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s1`,
    );
    // Named after its entry, so several rows' links don't read alike.
    const show = within(first).getByRole('link', {
      name: 'Show on drawing: Changed 2" Vent pipe to 3"',
    });
    expect(show.getAttribute('href')).toContain('highlight=pipe-1');
    expect(show.getAttribute('href')).toContain('from=activity');

    // A bulk entry links every item it touched.
    const bulk = items[1]!;
    expect(bulk).toHaveTextContent('4 items');
    expect(
      within(bulk)
        .getByRole('link', { name: /^Show on drawing: / })
        .getAttribute('href'),
    ).toContain('highlight=f1%2Cf2%2Cf3%2Cf4');

    // A sheet that is gone is named, not linked.
    const gone = items[2]!;
    expect(within(gone).queryByRole('link', { name: 'P9.9' })).not.toBeInTheDocument();
    expect(within(gone).getByText('P9.9')).toBeInTheDocument();
    // The summary names the sheet: it isn't repeated after it.
    expect(gone).toHaveTextContent('Excluded P9.9 from the takeoff');
    expect(gone.textContent.match(/P9\.9/g)).toHaveLength(1);
    // The headline already says the one change: no "Takeoff Included → Excluded" under it.
    expect(gone).not.toHaveTextContent('TakeoffIncluded→Excluded');

    const yesterday = screen.getByRole('region', { name: 'Yesterday' });
    expect(yesterday).toHaveTextContent('System');
    expect(screen.getByText('That’s everything.')).toBeInTheDocument();
  });

  it('links the sheet where the summary names it, once', async () => {
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': () => [
          makeEvent({
            entity_type: 'sheet',
            entity_id: 's1',
            summary: 'Marked P1.0A as reviewed',
            before: { reviewed: false },
            after: { reviewed: true },
            created_at: iso(0.1),
          }),
        ],
        'GET /api/projects/:pid/history/people': [],
      },
    );
    renderRoute(URL);
    const today = await screen.findByRole('region', { name: 'Today' });
    const row = within(today).getAllByRole('listitem')[0]!;
    await waitFor(() => expect(row).toHaveTextContent('Marked P1.0A as reviewed'));
    expect(row.textContent.match(/P1\.0A/g)).toHaveLength(1);
    expect(within(row).getByRole('link', { name: 'P1.0A' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/s1`,
    );
  });

  it('keeps long before → after values behind Details', async () => {
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': () => [
          makeEvent({
            id: 60,
            action: 'delete',
            summary: 'Deleted 3" Sanitary / Waste 90° Elbow',
            entity_type: 'fitting',
            before: { type: 'elbow_90', system: 'SAN', size_in: 3, existing: false },
            after: null,
            created_at: iso(0.1),
          }),
        ],
        'GET /api/projects/:pid/history/people': [],
      },
    );
    const { user } = renderRoute(URL);
    const today = await screen.findByRole('region', { name: 'Today' });
    const row = within(today).getByRole('listitem');
    expect(row).toHaveTextContent('Deleted 3" Sanitary / Waste 90° Elbow');
    expect(within(row).queryByText('Size')).not.toBeInTheDocument();
    // Named after its entry, the visible word first.
    const details = within(row).getByRole('button', {
      name: 'Details: Deleted 3" Sanitary / Waste 90° Elbow',
    });
    expect(details).toHaveAttribute('aria-expanded', 'false');
    // It points at the change table only while that is shown.
    expect(details).not.toHaveAttribute('aria-controls');
    await user.click(details);
    expect(details).toHaveAttribute('aria-expanded', 'true');
    expect(document.getElementById(details.getAttribute('aria-controls')!)).toBeInTheDocument();
    expect(within(row).getByText('Size')).toBeInTheDocument();
    expect(within(row).getByText('Work')).toBeInTheDocument();
  });

  it('sends the filters to the server and keeps them in the URL', async () => {
    const { api } = mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': () => feed().slice(0, 1),
        'GET /api/projects/:pid/history/people': [
          { actor_id: 'u1', actor_name: 'Dana Estimator', events: 3 },
        ],
      },
    );
    const { router } = renderRoute(`${URL}?type=sheet&sheet=s1&person=u1`);
    await screen.findByRole('region', { name: 'Today' });
    const call = api.calls.find((c) => c.path.endsWith('/history'))!;
    expect(call.query.get('entity_type')).toBe('sheet,scale');
    expect(call.query.get('sheet_id')).toBe('s1');
    expect(call.query.get('actor')).toBe('u1');

    screen.getAllByRole('button', { name: 'Clear filters' })[0]!.click();
    await waitFor(() => expect(router.state.location.search).toBe(''));
    await waitFor(() =>
      expect(
        api.calls.some((c) => c.path.endsWith('/history') && !c.query.get('entity_type')),
      ).toBe(true),
    );
  });

  it('pages back through older activity', async () => {
    const page = Array.from({ length: HISTORY_PAGE }, (_, i) =>
      makeEvent({ id: 500 - i, summary: `Edit ${i}`, created_at: iso(0.1) }),
    );
    const { api } = mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': ({ query }) =>
          query.get('before') === String(500 - HISTORY_PAGE + 1)
            ? [makeEvent({ id: 3, summary: 'The oldest change', created_at: iso(0.2) })]
            : page,
        'GET /api/projects/:pid/history/people': [],
      },
    );
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Show older activity' }));
    expect(await screen.findByText('The oldest change')).toBeInTheDocument();
    expect(api.calls.filter((c) => c.path.endsWith('/history'))).toHaveLength(2);
    expect(screen.getByText('That’s everything.')).toBeInTheDocument();
  });

  it('explains an empty log and an empty filter', async () => {
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': [],
        'GET /api/projects/:pid/history/people': [],
      },
    );
    renderRoute(URL);
    expect(await screen.findByText('No activity yet')).toBeInTheDocument();
  });

  it('is a tab of the project', async () => {
    mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/history': [],
        'GET /api/projects/:pid/history/people': [],
      },
    );
    renderRoute(`${URL}?type=approval`);
    expect(await screen.findByText('No changes match these filters')).toBeInTheDocument();
    const tabs = screen.getByRole('navigation', { name: 'Project sections' });
    expect(within(tabs).getByRole('link', { name: 'Activity' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});
