import { screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { makeHealth, makeProject, makeSheet, makeSheetDetail } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

afterEach(() => {
  vi.unstubAllGlobals();
});

function mockServer(health: object = makeHealth()) {
  return mockApi({
    'GET /api/health': health,
    'GET /api/projects/:pid': ({ params }) =>
      params.pid === 'missing'
        ? { status: 404, body: { detail: 'Project not found' } }
        : makeProject({ id: params.pid, name: 'Redwood Elementary' }),
  });
}

describe('app routes', () => {
  it('renders the projects page at /', async () => {
    mockServer();
    renderRoute('/');
    expect(await screen.findByRole('heading', { level: 1, name: 'Projects' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Estimator' })).toHaveAttribute('href', '/');
  });

  it('redirects a project to its sheets tab and shows breadcrumbs', async () => {
    mockServer();
    const { router } = renderRoute('/projects/p1');
    await waitFor(() => expect(router.state.location.pathname).toBe('/projects/p1/sheets'));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Redwood Elementary' }),
    ).toBeInTheDocument();
    // The tab's active state can land a render after the heading when the suite runs in parallel.
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'Sheets' })).toHaveAttribute('aria-current', 'page'),
    );
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' });
    await waitFor(() => expect(crumbs).toHaveTextContent('Redwood Elementary'));
    expect(crumbs).toHaveTextContent('Projects');
  });

  it('renders each project tab', async () => {
    mockServer();
    renderRoute('/projects/p1/takeoff');
    expect(await screen.findByRole('heading', { name: 'Takeoff' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Takeoff' })).toHaveAttribute('aria-current', 'page');
  });

  it('opens the viewer full screen without the top bar', async () => {
    mockApi({
      'GET /api/health': makeHealth(),
      'GET /api/sheets/s1': makeSheetDetail({
        sheet: makeSheet({ id: 's1', project_id: 'p1', sheet_number: 'P1.0A' }),
      }),
    });
    renderRoute('/projects/p1/sheets/s1');
    expect(await screen.findByRole('heading', { name: 'P1.0A' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Estimator' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Back to sheets/ })).toHaveAttribute(
      'href',
      '/projects/p1/sheets',
    );
  });

  it('shows 404 for unknown paths and missing projects', async () => {
    mockServer();
    renderRoute('/nope/nothing');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Page not found' }),
    ).toBeInTheDocument();
  });

  it('shows 404 for a project the server does not know', async () => {
    mockServer();
    renderRoute('/projects/missing/sheets');
    expect(await screen.findByRole('heading', { name: 'Project not found' })).toBeInTheDocument();
  });

  it('keeps the top bar quiet while the server is reachable', async () => {
    const api = mockServer(makeHealth({ llm_available: false }));
    renderRoute('/');
    await waitFor(() => expect(api.calls.some((c) => c.path === '/api/health')).toBe(true));
    await screen.findByRole('button', { name: /Search or jump to/ });
    // No AI-assist icon for everyone: the status lives in the account menu and settings.
    expect(screen.queryByRole('button', { name: /Server status/ })).not.toBeInTheDocument();
  });

  it('shows the server as offline when health fails', async () => {
    mockServer({ status: 503, body: { detail: 'down' } });
    renderRoute('/');
    expect(
      await screen.findByRole('button', { name: 'Server status: Server offline' }),
    ).toBeInTheDocument();
  });
});
