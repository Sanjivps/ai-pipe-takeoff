import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { setAccountSignIn } from '@/api/auth';
import { makeAuthStatus, makeAuthUser, renderApp } from '@/features/auth/testUtils';
import { makeHealth, makeMeta } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';

import type { UserOut } from './api';

afterEach(() => {
  vi.unstubAllGlobals();
  setAccountSignIn(false);
});

function makeUser(overrides: Partial<UserOut> = {}): UserOut {
  return {
    id: 'u1',
    email: 'avery@example.com',
    name: 'Avery Admin',
    role: 'admin',
    active: true,
    must_change_password: false,
    locked_until: null,
    created_at: '2026-10-01T12:00:00Z',
    last_login_at: '2026-10-21T11:00:00Z',
    ...overrides,
  };
}

function usersServer(initial: UserOut[], me = makeAuthUser()) {
  let users = [...initial];
  const api = mockApi({
    'GET /api/auth/status': makeAuthStatus({ user: me }),
    'GET /api/health': makeHealth(),
    'GET /api/meta': makeMeta(),
    'GET /api/users': () => users,
    'POST /api/users': ({ body }) => {
      const b = body as { email: string; name: string; role: UserOut['role'] };
      const created = makeUser({
        id: 'new',
        ...b,
        must_change_password: true,
        last_login_at: null,
      });
      users = [...users, created];
      return { status: 201, body: { user: created, temporary_password: 'Tmp7Kp9xQw2Zab' } };
    },
    'PATCH /api/users/:id': ({ params, body }) => {
      const patch = body as Partial<UserOut> & { reset_password?: boolean };
      users = users.map((u) =>
        u.id === params.id
          ? {
              ...u,
              ...(patch.role ? { role: patch.role } : {}),
              ...(patch.active !== undefined ? { active: patch.active } : {}),
              ...(patch.reset_password ? { must_change_password: true, locked_until: null } : {}),
            }
          : u,
      );
      const user = users.find((u) => u.id === params.id);
      return { user, temporary_password: patch.reset_password ? 'Rst3Hj8kLm4Nop' : null };
    },
    'DELETE /api/users/:id': ({ params }) => {
      users = users.map((u) => (u.id === params.id ? { ...u, active: false } : u));
      return { status: 204 };
    },
  });
  return api;
}

const ERIN = makeUser({
  id: 'u2',
  email: 'erin@example.com',
  name: 'Erin Estimator',
  role: 'estimator',
});

describe('UsersPage', () => {
  it('lists users with their role and status', async () => {
    usersServer([
      makeUser(),
      ERIN,
      makeUser({
        id: 'u3',
        name: 'Lou Locked',
        email: 'lou@example.com',
        role: 'viewer',
        locked_until: '2099-01-01T00:00:00Z',
      }),
      makeUser({
        id: 'u4',
        name: 'Dee Gone',
        email: 'dee@example.com',
        role: 'viewer',
        active: false,
      }),
    ]);
    renderApp('/admin/users');
    expect(await screen.findByRole('heading', { name: 'Users' })).toBeInTheDocument();
    expect(await screen.findByText('Dee Gone')).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Users' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(4);
    expect(within(rows[0]!).getByText('(you)')).toBeInTheDocument();
    // You can't change your own role or deactivate yourself from here.
    expect(within(rows[0]!).queryByRole('combobox')).not.toBeInTheDocument();
    expect(within(rows[0]!).queryByRole('button', { name: /Actions for/ })).not.toBeInTheDocument();
    expect(
      within(rows[1]!).getByRole('combobox', { name: 'Role for Erin Estimator' }),
    ).toHaveTextContent('Estimator');
    expect(within(rows[2]!).getByText('Locked')).toBeInTheDocument();
    expect(within(rows[3]!).getByText('Deactivated')).toBeInTheDocument();
    expect(screen.getByText('3 active users')).toBeInTheDocument();
  });

  it('adds a user and shows the temporary password once', async () => {
    const api = usersServer([makeUser()]);
    const { user } = renderApp('/admin/users');
    await user.click(await screen.findByRole('button', { name: 'Add user' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add user' });
    await user.click(within(dialog).getByRole('button', { name: 'Add user' }));
    expect(within(dialog).getByText('Enter their name.')).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Name/), 'Vic Viewer');
    await user.type(within(dialog).getByLabelText(/^Email/), 'vic@example.com');
    await user.click(within(dialog).getByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Viewer/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Add user' }));

    const shown = await screen.findByRole('dialog', { name: 'User added' });
    expect(within(shown).getByLabelText('Temporary password')).toHaveTextContent('Tmp7Kp9xQw2Zab');
    expect(api.calls.find((c) => c.method === 'POST' && c.path === '/api/users')?.body).toEqual({
      name: 'Vic Viewer',
      email: 'vic@example.com',
      role: 'viewer',
    });
    await user.click(within(shown).getByRole('button', { name: 'Done' }));
    expect(await screen.findByText('Vic Viewer')).toBeInTheDocument();
    expect(screen.getByText('Temporary password')).toBeInTheDocument();
  });

  it('changes a role, resets a password and deactivates', async () => {
    const api = usersServer([makeUser(), ERIN]);
    const { user } = renderApp('/admin/users');

    await user.click(await screen.findByRole('combobox', { name: 'Role for Erin Estimator' }));
    await user.click(await screen.findByRole('option', { name: /Viewer/ }));
    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ role: 'viewer' }),
    );

    await user.click(screen.getByRole('button', { name: 'Actions for Erin Estimator' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Reset password' }));
    const confirm = await screen.findByRole('dialog', { name: /Reset Erin/ });
    await user.click(within(confirm).getByRole('button', { name: 'Reset password' }));
    const shown = await screen.findByRole('dialog', { name: 'Password reset' });
    expect(within(shown).getByLabelText('Temporary password')).toHaveTextContent('Rst3Hj8kLm4Nop');
    await user.click(within(shown).getByRole('button', { name: 'Done' }));

    await user.click(screen.getByRole('button', { name: 'Actions for Erin Estimator' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Deactivate' }));
    const confirmDeactivate = await screen.findByRole('dialog', { name: /Deactivate Erin/ });
    await user.click(within(confirmDeactivate).getByRole('button', { name: 'Deactivate' }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.method === 'DELETE' && c.path === '/api/users/u2')).toBe(true),
    );
    expect(await screen.findByText('Deactivated')).toBeInTheDocument();
  });

  it('tells non-admins to ask an admin', async () => {
    const api = usersServer([], makeAuthUser({ role: 'estimator', name: 'Erin Estimator' }));
    renderApp('/admin/users');
    expect(await screen.findByText('Only admins can manage users')).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/api/users')).toBe(false);
  });
});
