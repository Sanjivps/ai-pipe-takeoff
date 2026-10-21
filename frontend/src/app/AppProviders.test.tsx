import { screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeDocument, makeHealth, makeSheet } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

afterEach(() => {
  vi.unstubAllGlobals();
});

const UNAUTHORIZED = { status: 401, body: { detail: 'Sign in required' } };

describe('sign-in required (APP_PASSWORD)', () => {
  it('replaces the page with a plain reload instruction when the server answers 401', async () => {
    mockApi({
      'GET /api/health': makeHealth(),
      'GET /api/meta': UNAUTHORIZED,
      'GET /api/projects': UNAUTHORIZED,
    });
    renderRoute('/');
    expect(await screen.findByRole('heading', { name: 'Sign-in required' })).toBeInTheDocument();
    expect(screen.getByText(/Reload the page and enter the team password/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload page' })).toBeInTheDocument();
    // Not an error panel with a retry that would just ask again.
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('stops polling, so the browser does not keep asking for the password', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: [makeSheet({ id: 's1', project_id: PROJECT_ID, status: 'analyzing' })],
    });
    renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('article', { name: 'Sheet P1.0A' });

    // The password changes on the server while the sheet list polls.
    mockApi({ 'GET /api/projects/:pid/sheets': UNAUTHORIZED });
    expect(
      await screen.findByRole('heading', { name: 'Sign-in required' }, { timeout: 5000 }),
    ).toBeInTheDocument();
    const fetch = globalThis.fetch as unknown as { mock: { calls: unknown[] } };
    const fetches = fetch.mock.calls.length;
    // Longer than the 2 s poll interval: nothing asks the server again.
    await new Promise((r) => setTimeout(r, 2500));
    expect(fetch.mock.calls).toHaveLength(fetches);
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
  }, 15_000);
});
