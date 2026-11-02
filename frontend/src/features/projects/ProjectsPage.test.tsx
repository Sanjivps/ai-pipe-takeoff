import { renderHook, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { recordRecent, useRecentItems } from '@/components/layout';
import { makeProject } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { mockProjectServer, PROJECT_ID } from './testServer';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ProjectsPage', () => {
  it('explains the three steps on first run and creates a project', async () => {
    const { api, state } = mockProjectServer(
      {},
      {
        'GET /api/projects': () => [],
        'POST /api/projects': ({ body }) => ({
          status: 201,
          body: { ...state.project, ...(body as object) },
        }),
      },
    );
    const { user, router } = renderRoute('/');

    expect(
      await screen.findByRole('heading', { name: 'Start your first takeoff' }),
    ).toBeInTheDocument();
    const intro = screen.getByRole('region', { name: 'Start your first takeoff' });
    const steps = within(intro).getAllByRole('listitem');
    expect(steps.map((s) => within(s).getByRole('heading').textContent)).toEqual([
      'Add drawings',
      'Review sheets',
      'Approve and export',
    ]);

    await user.click(screen.getByRole('button', { name: 'New project' }));
    const dialog = await screen.findByRole('dialog', { name: 'New project' });
    await user.click(within(dialog).getByRole('button', { name: 'Create project' }));
    expect(within(dialog).getByText('Enter a project name.')).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === 'POST')).toBe(false);

    await user.type(within(dialog).getByLabelText(/Project name/), '  Riverside MOB ');
    await user.type(within(dialog).getByLabelText('Client'), 'Hartwell');
    await user.click(within(dialog).getByRole('button', { name: 'Create project' }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/sheets`),
    );
    const post = api.calls.find((c) => c.method === 'POST' && c.path === '/api/projects');
    expect(post?.body).toEqual({ name: 'Riverside MOB', client: 'Hartwell' });
  });

  it('shows measured pipe (plan + vertical) like the project header, and analysis from the server', async () => {
    const base = {
      documents: 1,
      sheets: 7,
      sheets_analyzed: 7,
      sheets_reviewed: 0,
      sheets_included: 4,
      sheets_included_reviewed: 0,
      pipes: 100,
      fittings: 50,
      fixtures: 10,
      total_pipe_ft: 1333,
      existing_pipe_ft: 0,
    };
    mockProjectServer(
      {},
      {
        'GET /api/projects': () => [
          makeProject({
            id: 'a',
            name: 'Northgate Medical',
            stats: { ...base, measured_pipe_ft: 1445, vertical_pipe_ft: 112, analyzing: true },
          }),
          makeProject({ id: 'b', name: 'Older server', stats: base }),
        ],
      },
    );
    renderRoute('/');
    expect(
      await screen.findByRole('columnheader', { name: /Measured pipe \(LF\)/ }),
    ).toBeInTheDocument();
    const northgate = (await screen.findByRole('link', { name: 'Northgate Medical' })).closest(
      'tr',
    )!;
    expect(northgate).toHaveTextContent('1,445 LF');
    expect(northgate).toHaveTextContent('1,333 LF on the plans + 112 LF vertical');
    expect(northgate).toHaveTextContent('Analyzing');
    // No measured_pipe_ft (an older server): the plan pipe is shown.
    const older = screen.getByRole('link', { name: 'Older server' }).closest('tr')!;
    expect(older).toHaveTextContent('1,333 LF');
    expect(older).toHaveTextContent('To review');
  });

  it('lists projects with sheets, review progress and pipe length, and searches them', async () => {
    mockProjectServer(
      {},
      {
        'GET /api/projects': () => [
          makeProject({
            id: 'a',
            name: 'Redwood Elementary',
            client: 'Acme Mechanical',
            stats: {
              documents: 1,
              sheets: 18,
              sheets_analyzed: 12,
              // Reviews on excluded sheets (cover, legend) don't count toward progress.
              sheets_reviewed: 9,
              sheets_included: 12,
              sheets_included_reviewed: 3,
              pipes: 400,
              fittings: 200,
              fixtures: 60,
              total_pipe_ft: 2875.5,
              existing_pipe_ft: 412.4,
            },
          }),
          makeProject({
            id: 'b',
            name: 'Lakeview Addition',
            client: null,
            stats: {
              documents: 0,
              sheets: 0,
              sheets_analyzed: 0,
              sheets_reviewed: 0,
              sheets_included: 0,
              sheets_included_reviewed: 0,
              pipes: 0,
              fittings: 0,
              fixtures: 0,
              total_pipe_ft: 0,
              existing_pipe_ft: 0,
            },
          }),
        ],
      },
    );
    const { user, router } = renderRoute('/');

    const redwood = (await screen.findByRole('link', { name: 'Redwood Elementary' })).closest(
      'tr',
    )!;
    expect(redwood).toHaveTextContent('Acme Mechanical');
    expect(redwood).toHaveTextContent('18');
    expect(redwood).toHaveTextContent('3 of 12 reviewed');
    expect(redwood).toHaveTextContent('2,876 LF');
    expect(redwood).toHaveTextContent('In review');
    expect(redwood).toHaveTextContent('+412 LF existing');
    const lakeview = screen.getByRole('link', { name: 'Lakeview Addition' }).closest('tr')!;
    expect(lakeview).toHaveTextContent('No client');
    expect(lakeview).toHaveTextContent('No drawings yet');
    expect(lakeview).not.toHaveTextContent('existing');

    await user.type(screen.getByRole('searchbox', { name: 'Search projects' }), 'acme');
    expect(screen.queryByRole('link', { name: 'Lakeview Addition' })).not.toBeInTheDocument();
    expect(screen.getByText('1 of 2 projects')).toBeInTheDocument();

    await user.clear(screen.getByRole('searchbox', { name: 'Search projects' }));
    await user.type(screen.getByRole('searchbox', { name: 'Search projects' }), 'zzz');
    expect(screen.getByText('No projects match “zzz”')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(screen.getByRole('link', { name: 'Lakeview Addition' })).toBeInTheDocument();

    // Filter by status: nothing is approved yet.
    await user.click(screen.getByRole('radio', { name: /Approved/ }));
    expect(screen.getByText('No approved projects yet')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Show all projects' }));
    expect(screen.getByRole('link', { name: 'Lakeview Addition' })).toBeInTheDocument();

    // Clicking a row (not the link) opens the project.
    const row = screen.getByRole('link', { name: 'Redwood Elementary' }).closest('tr')!;
    await user.click(within(row).getByText('2,876'));
    await waitFor(() => expect(router.state.location.pathname).toBe('/projects/a/sheets'));
  });

  it('sorts by name', async () => {
    mockProjectServer(
      {},
      {
        'GET /api/projects': () => [
          makeProject({ id: 'a', name: 'Zephyr Labs' }),
          makeProject({ id: 'b', name: 'Alpha Clinic' }),
        ],
      },
    );
    const { user } = renderRoute('/');
    await screen.findByRole('link', { name: 'Zephyr Labs' });
    const names = () =>
      screen
        .getAllByRole('link')
        .map((l) => l.textContent)
        .filter((t) => t === 'Zephyr Labs' || t === 'Alpha Clinic');
    await user.click(screen.getByRole('button', { name: /Project/ }));
    expect(names()).toEqual(['Alpha Clinic', 'Zephyr Labs']);
    await user.click(screen.getByRole('button', { name: /Project/ }));
    expect(names()).toEqual(['Zephyr Labs', 'Alpha Clinic']);
  });

  it('deletes a project after confirmation', async () => {
    let projects = [makeProject({ id: 'a', name: 'Redwood Elementary' })];
    recordRecent({
      kind: 'project',
      id: 'a',
      projectId: 'a',
      label: 'Redwood Elementary',
      href: '/projects/a',
    });
    recordRecent({
      kind: 'sheet',
      id: 's1',
      projectId: 'a',
      label: 'P1.0',
      href: '/projects/a/sheets/s1',
    });
    const { api } = mockProjectServer(
      {},
      {
        'GET /api/projects': () => projects,
        'DELETE /api/projects/:pid': () => {
          projects = [];
          return { status: 204 };
        },
      },
    );
    const { user } = renderRoute('/');

    await user.click(await screen.findByRole('button', { name: 'Actions for Redwood Elementary' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Delete project…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Delete Redwood Elementary?' });
    await user.click(within(dialog).getByRole('button', { name: 'Delete project' }));

    await waitFor(() =>
      expect(api.calls.some((c) => c.method === 'DELETE' && c.path === '/api/projects/a')).toBe(
        true,
      ),
    );
    expect(await screen.findByText('Project deleted')).toBeInTheDocument();
    // Cmd+K's Recent forgets the project and its sheets.
    expect(
      renderHook(() => useRecentItems()).result.current.filter((i) => i.projectId === 'a'),
    ).toEqual([]);
    const heading = await screen.findByRole('heading', { name: 'Start your first takeoff' });
    // The last one gone: focus lands on the first-run heading, not <body>.
    await waitFor(() => expect(document.activeElement).toBe(heading));
  });

  it('moves focus to the next row after deleting one', async () => {
    let projects = [
      makeProject({ id: 'a', name: 'Alpha Clinic' }),
      makeProject({ id: 'b', name: 'Bravo School' }),
      makeProject({ id: 'c', name: 'Cedar Ridge' }),
    ];
    mockProjectServer(
      {},
      {
        'GET /api/projects': () => projects,
        'DELETE /api/projects/:pid': ({ params }) => {
          projects = projects.filter((p) => p.id !== params.pid);
          return { status: 204 };
        },
      },
    );
    const { user } = renderRoute('/');
    await screen.findByRole('link', { name: 'Bravo School' });
    // Sorted by name so the order on screen is known.
    await user.click(screen.getByRole('button', { name: /Project/ }));
    const order = () =>
      screen
        .getAllByRole('link')
        .map((l) => l.textContent)
        .filter((t) => /Alpha|Bravo|Cedar/.test(t ?? ''));
    expect(order()).toEqual(['Alpha Clinic', 'Bravo School', 'Cedar Ridge']);

    await user.click(screen.getByRole('button', { name: 'Actions for Bravo School' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Delete project…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Delete Bravo School?' });
    await user.click(within(dialog).getByRole('button', { name: 'Delete project' }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('link', { name: 'Cedar Ridge' })),
    );

    // The last row: focus goes to the one before it.
    await user.click(screen.getByRole('button', { name: 'Actions for Cedar Ridge' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Delete project…' }));
    await user.click(
      within(await screen.findByRole('dialog', { name: 'Delete Cedar Ridge?' })).getByRole(
        'button',
        { name: 'Delete project' },
      ),
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('link', { name: 'Alpha Clinic' })),
    );
  });

  it('shows an error with retry when projects fail to load', async () => {
    let fail = true;
    mockProjectServer(
      {},
      {
        'GET /api/projects': () =>
          fail ? { status: 500, body: { detail: 'Database is locked' } } : [],
      },
    );
    const { user, queryClient } = renderRoute('/');
    queryClient.setDefaultOptions({ queries: { retry: false } });
    expect(await screen.findByText('Couldn’t load projects')).toBeInTheDocument();
    expect(screen.getByText('Database is locked')).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(
      await screen.findByRole('heading', { name: 'Start your first takeoff' }),
    ).toBeInTheDocument();
  });
});
