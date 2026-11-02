/**
 * Deleting a project is for admins: estimators keep editing, and the row menu shows the
 * delete action disabled with the reason instead of an action the server would refuse.
 */
import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockProjectServer } from '@/features/projects/testServer';
import { makeProject } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCanEdit: () => true,
  useCanDeleteProjects: () => false,
}));

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('estimator account', () => {
  it('can edit a project but sees Delete as admins only', async () => {
    const { api } = mockProjectServer(
      {},
      { 'GET /api/projects': () => [makeProject({ id: 'a', name: 'Redwood Elementary' })] },
    );
    const { user } = renderRoute('/');

    expect(await screen.findByRole('button', { name: 'New project' })).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Actions for Redwood Elementary' }));
    const menu = await screen.findByRole('menu');
    expect(within(menu).getByRole('menuitem', { name: 'Edit details…' })).toBeInTheDocument();
    expect(within(menu).queryByRole('menuitem', { name: 'Delete project…' })).toBeNull();
    const blocked = within(menu).getByRole('menuitem', { name: 'Delete project (admins only)' });
    expect(blocked).toHaveAttribute('aria-disabled', 'true');
    await user.click(blocked);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(api.calls.some((c) => c.method === 'DELETE')).toBe(false);
  });
});
