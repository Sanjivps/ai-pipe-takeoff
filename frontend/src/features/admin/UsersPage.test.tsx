import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { setAccountSignIn } from '@/api/auth';
import { makeAuthStatus, makeAuthUser, renderApp } from '@/features/auth/testUtils';
import { makeEvent } from '@/features/history/testData';
import type { AuditEventOut } from '@/features/history/types';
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

const SIGN_IN_ACTIONS: AuditEventOut['action'][] = [
  'sign_in',
  'sign_out',
  'sign_in_failed',
  'lock',
];

function usersServer(initial: UserOut[], me = makeAuthUser(), history: AuditEventOut[] = []) {
  let users = [...initial];
  const api = mockApi({
    'GET /api/users/history': ({ query }) => {
      const before = Number(query.get('before') ?? Infinity);
      const limit = Number(query.get('limit') ?? 20);
      const kind = query.get('kind');
      const signIn = (e: AuditEventOut) => SIGN_IN_ACTIONS.includes(e.action);
      const ofKind = (e: AuditEventOut) =>
        kind === null ||
        (kind === 'projects' && e.entity_type === 'project') ||
        (kind === 'sign_ins' && e.entity_type === 'user' && signIn(e)) ||
        (kind === 'accounts' && e.entity_type === 'user' && !signIn(e));
      return history.filter((e) => e.id < before && ofKind(e)).slice(0, limit);
    },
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
      makeUser({
        id: 'u5',
        name: 'Old Pat',
        email: 'pat@example.com',
        role: 'estimator',
        must_change_password: true,
        password_change_reason: 'policy',
      }),
    ]);
    const { user } = renderApp('/admin/users');
    expect(await screen.findByRole('heading', { name: 'Users' })).toBeInTheDocument();
    expect(await screen.findByText('Dee Gone')).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Users' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(5);
    // A password that no longer meets the rules is not called temporary.
    const pat = rows.find((r) => within(r).queryByText('Old Pat'))!;
    expect(within(pat).getByText('New password needed')).toBeInTheDocument();
    expect(within(pat).queryByText('Temporary password')).not.toBeInTheDocument();
    expect(within(rows[0]!).getByText('(you)')).toBeInTheDocument();
    // You can't change your own role or deactivate yourself from here.
    expect(within(rows[0]!).queryByRole('combobox')).not.toBeInTheDocument();
    expect(within(rows[0]!).queryByRole('button', { name: /Actions for/ })).not.toBeInTheDocument();
    // Other users' ⋯ menus are always visible (not only on hover).
    expect(
      within(rows[1]!).getByRole('button', { name: 'Actions for Erin Estimator' }).parentElement,
    ).toHaveClass('opacity-100');
    expect(
      within(rows[1]!).getByRole('combobox', { name: 'Role for Erin Estimator' }),
    ).toHaveTextContent('Estimator');
    expect(within(rows[2]!).getByText('Locked')).toBeInTheDocument();
    expect(within(rows[3]!).getByText('Deactivated')).toBeInTheDocument();
    expect(screen.getByText('4 active users')).toBeInTheDocument();
    // What each role can do (matches docs/ADMIN_GUIDE.md: estimators can approve) is one click
    // away from the Role column.
    await user.click(screen.getByRole('button', { name: 'What each role can do' }));
    expect(
      await screen.findByText('Add drawings, review and edit takeoffs, approve, export.'),
    ).toBeInTheDocument();
    // The role is named the way the badge names it.
    expect(screen.getByText('View only', { selector: 'dt' })).toBeInTheDocument();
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
    await user.click(await screen.findByRole('option', { name: /View only/ }));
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
    await user.click(await screen.findByRole('option', { name: /View only/ }));
    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ role: 'viewer' }),
    );
    // Same wording as the View only badge, not "a viewer".
    expect(await screen.findByText('Erin Estimator is now view-only.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Actions for Erin Estimator' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Reset password…' }));
    const confirm = await screen.findByRole('dialog', { name: /Reset Erin/ });
    await user.click(within(confirm).getByRole('button', { name: 'Reset password' }));
    const shown = await screen.findByRole('dialog', { name: 'Password reset' });
    expect(within(shown).getByLabelText('Temporary password')).toHaveTextContent('Rst3Hj8kLm4Nop');
    await user.click(within(shown).getByRole('button', { name: 'Done' }));

    await user.click(screen.getByRole('button', { name: 'Actions for Erin Estimator' }));
    // Deactivating signs the person out at once, so it asks first; Undo stays in the toast.
    await user.click(await screen.findByRole('menuitem', { name: 'Deactivate…' }));
    const ask = await screen.findByRole('dialog', { name: 'Deactivate Erin Estimator?' });
    expect(api.calls.some((c) => c.method === 'DELETE')).toBe(false);
    await user.click(within(ask).getByRole('button', { name: 'Deactivate' }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.method === 'DELETE' && c.path === '/api/users/u2')).toBe(true),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText('Deactivated')).toBeInTheDocument();
    expect(screen.getByText('User deactivated')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'Undo' }).at(-1)!);
    await waitFor(() =>
      expect(api.calls.filter((c) => c.method === 'PATCH').at(-1)?.body).toEqual({ active: true }),
    );
  });

  it('asks before making someone an admin, and keeps the role until confirmed', async () => {
    const api = usersServer([makeUser(), ERIN]);
    const { user } = renderApp('/admin/users');
    const role = await screen.findByRole('combobox', { name: 'Role for Erin Estimator' });

    // Cancel: nothing sent, the select still says Estimator.
    await user.click(role);
    await user.click(await screen.findByRole('option', { name: /Admin/ }));
    let ask = await screen.findByRole('dialog', { name: 'Make Erin Estimator an admin?' });
    expect(api.calls.some((c) => c.method === 'PATCH')).toBe(false);
    expect(role).toHaveTextContent('Estimator');
    await user.click(within(ask).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.calls.some((c) => c.method === 'PATCH')).toBe(false);
    expect(screen.getByRole('combobox', { name: 'Role for Erin Estimator' })).toHaveTextContent(
      'Estimator',
    );

    // Confirm: the change goes through, with Undo.
    await user.click(screen.getByRole('combobox', { name: 'Role for Erin Estimator' }));
    await user.click(await screen.findByRole('option', { name: /Admin/ }));
    ask = await screen.findByRole('dialog', { name: 'Make Erin Estimator an admin?' });
    await user.click(within(ask).getByRole('button', { name: 'Make admin' }));
    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ role: 'admin' }),
    );
    expect(await screen.findByText('Erin Estimator is now an admin.')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Undo' }).length).toBeGreaterThan(0);
  });

  it('lists account changes, newest first, with older ones on request', async () => {
    const account = (n: number, summary: string, overrides: Partial<AuditEventOut> = {}) =>
      makeEvent({
        id: n,
        project_id: null,
        sheet_id: null,
        sheet_label: null,
        entity_type: 'user',
        entity_id: 'u2',
        action: 'update',
        summary,
        before: null,
        after: null,
        actor_id: 'u1',
        actor_name: 'Avery Admin',
        ...overrides,
      });
    const history = [
      account(
        30,
        'Deactivated Erin Estimator’s account (signed out everywhere; kept for the history)',
        {
          action: 'deactivate',
          before: { active: true },
          after: { active: false },
        },
      ),
      account(29, 'Changed Erin Estimator’s role from Estimator to View only', {
        before: { role: 'estimator' },
        after: { role: 'viewer' },
      }),
      ...Array.from({ length: 19 }, (_, i) =>
        account(28 - i, `Renamed someone ${i}`, {
          before: { name: `A${i}` },
          after: { name: `B${i}` },
        }),
      ),
      account(
        9,
        'Added Erin Estimator (erin@example.com) as an estimator, with a temporary password',
        {
          action: 'create',
        },
      ),
    ];
    const api = usersServer([makeUser(), ERIN], makeAuthUser(), history);
    const { user } = renderApp('/admin/users');

    const list = await screen.findByRole('list', { name: 'Activity' });
    const entries = within(list).getAllByRole('listitem');
    // The latest few, compact; the rest on request.
    expect(entries).toHaveLength(5);
    expect(entries[0]).toHaveTextContent(/^Account: Deactivated Erin Estimator’s account/);
    expect(entries[0]).toHaveTextContent('Avery Admin');
    // The headlines say the one change each ("Deactivated …", "from Estimator to View
    // only"): no before → after line repeats them.
    expect(entries[0]).not.toHaveTextContent('AccessActive→Deactivated');
    expect(entries[1]).toHaveTextContent('role from Estimator to View only');
    expect(entries[1]).not.toHaveTextContent('RoleEstimator→View only');

    await user.click(screen.getByRole('button', { name: 'Show older activity' }));
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(20));
    await user.click(screen.getByRole('button', { name: 'Show older activity' }));
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(22));
    expect(within(list).getByText(/^Added Erin Estimator/)).toBeInTheDocument();
    expect(
      api.calls.filter((c) => c.path === '/api/users/history').map((c) => c.query.get('before')),
    ).toEqual([null, '11']);
  });

  it('shows sign-ins and deleted projects, filtered by kind', async () => {
    const event = (n: number, overrides: Partial<AuditEventOut>) =>
      makeEvent({
        id: n,
        project_id: null,
        sheet_id: null,
        sheet_label: null,
        entity_type: 'user',
        entity_id: 'u2',
        before: null,
        after: null,
        actor_id: null,
        actor_name: 'Unknown user',
        ...overrides,
      });
    const history = [
      event(5, {
        entity_type: 'project',
        entity_id: 'p1',
        action: 'delete',
        summary: 'Deleted the project “Clinic” (client “Redwood”) with 2 sheets',
        before: { name: 'Clinic', client: 'Redwood', sheets: 2 },
        actor_id: 'u1',
        actor_name: 'Avery Admin',
      }),
      event(4, {
        action: 'lock',
        summary: 'Locked Erin Estimator’s account for 15 minutes after repeated failed sign-ins',
      }),
      event(3, {
        action: 'sign_in_failed',
        summary: 'Failed sign-in to Erin Estimator’s account (wrong password)',
        after: { ip: '203.0.113.7', user_agent: 'Firefox', reason: 'wrong_password' },
      }),
      event(2, {
        action: 'sign_in',
        summary: 'Erin Estimator signed in',
        actor_id: 'u2',
        actor_name: 'Erin Estimator',
      }),
      event(1, { action: 'create', summary: 'Added Erin Estimator (erin@example.com)' }),
    ];
    const api = usersServer([makeUser(), ERIN], makeAuthUser(), history);
    const { user } = renderApp('/admin/users');

    const list = await screen.findByRole('list', { name: 'Activity' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(5);
    expect(within(list).getByText(/^Deleted the project “Clinic”/)).toBeInTheDocument();

    const filter = screen.getByRole('radiogroup', { name: 'Show' });
    await user.click(within(filter).getByRole('radio', { name: 'Sign-ins' }));
    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Activity' })).getAllByRole('listitem'),
      ).toHaveLength(3),
    );
    const failed = screen.getByText(/^Failed sign-in to Erin/).closest('li')!;
    await user.click(within(failed).getByRole('button', { name: 'Details' }));
    expect(failed).toHaveTextContent('203.0.113.7');
    expect(failed).toHaveTextContent('Firefox');

    await user.click(within(filter).getByRole('radio', { name: 'Deleted projects' }));
    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Activity' })).getAllByRole('listitem'),
      ).toHaveLength(1),
    );
    expect(
      api.calls.filter((c) => c.path === '/api/users/history').map((c) => c.query.get('kind')),
    ).toEqual([null, 'sign_ins', 'projects']);
  });

  it('tells non-admins to ask an admin', async () => {
    const api = usersServer([], makeAuthUser({ role: 'estimator', name: 'Erin Estimator' }));
    renderApp('/admin/users');
    expect(await screen.findByText('Only admins can manage users')).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/api/users')).toBe(false);
    expect(api.calls.some((c) => c.path === '/api/users/history')).toBe(false);
  });
});
