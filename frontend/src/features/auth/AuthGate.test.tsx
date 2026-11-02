import { act, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { setAccountSignIn } from '@/api/auth';
import { apiFetch } from '@/api/client';
import { createQueryClient } from '@/api/queryClient';
import { makeHealth, makeMeta, makeProject } from '@/test/fixtures';
import { type mockApi } from '@/test/mockApi';

import { forgetTemporaryPassword, type AuthStatus } from './api';
import { makeAuthStatus, makeAuthUser, mockAuthApi, renderApp } from './testUtils';

afterEach(() => {
  vi.unstubAllGlobals();
  setAccountSignIn(false);
  forgetTemporaryPassword();
});

const PROJECT = makeProject({ name: 'Redwood Clinic' });

/** The app's own endpoints, plus whatever the test needs. */
function server(
  status: AuthStatus | { status: number; body?: unknown },
  extra: Parameters<typeof mockApi>[0] = {},
) {
  return mockAuthApi(status, {
    'GET /api/health': makeHealth(),
    'GET /api/meta': makeMeta(),
    'GET /api/projects': [PROJECT],
    ...extra,
  });
}

describe('AuthGate', () => {
  it('shows the app as before on an install without sign-in, with an offer to set it up', async () => {
    server(
      makeAuthStatus({ mode: 'open', auth_required: false, setup_required: true, user: null }),
    );
    renderApp('/');
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    // Sign-in setup is an admin task: it sits in the account menu, not in the bar itself.
    expect(screen.getByRole('button', { name: 'Workspace: sign-in is off' })).toBeInTheDocument();
  });

  it('falls back to the app when the server has no sign-in endpoint', async () => {
    server({ status: 404, body: { detail: 'Not Found' } });
    renderApp('/');
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
  });

  it('keeps the shared-password screen for APP_PASSWORD installs', async () => {
    server({ status: 401, body: { detail: 'Sign in required' } });
    renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Sign-in required' })).toBeInTheDocument();
  });

  it('runs first-run setup and then shows the app signed in', async () => {
    const api = server(
      makeAuthStatus({ mode: 'setup', auth_required: true, setup_required: true, user: null }),
      {
        'POST /api/auth/setup': ({ body }) => ({
          status: 201,
          body: makeAuthUser({ ...(body as object), role: 'admin' }),
        }),
      },
    );
    const { user } = renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Set up Estimator' })).toBeInTheDocument();

    // Mistakes are caught before anything is sent.
    await user.click(screen.getByRole('button', { name: 'Create admin account' }));
    expect(screen.getByText('Enter your name.')).toBeInTheDocument();
    expect(screen.getByText('Use at least 12 characters.')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Your name'), 'Pat Admin');
    await user.type(screen.getByLabelText('Email'), 'pat@example.com');
    await user.type(screen.getByLabelText('Password'), 'long enough pw');
    await user.type(screen.getByLabelText('Confirm password'), 'long enough pw');
    await user.click(screen.getByRole('button', { name: 'Create admin account' }));

    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(api.calls.find((c) => c.path === '/api/auth/setup')?.body).toEqual({
      name: 'Pat Admin',
      email: 'pat@example.com',
      password: 'long enough pw',
    });
    expect(screen.getByRole('button', { name: 'Account: Pat Admin (Admin)' })).toBeInTheDocument();
  });

  it('signs in, showing the server’s message for a wrong password', async () => {
    const api = server(makeAuthStatus({ user: null }), {
      'POST /api/auth/login': ({ body }) =>
        (body as { password: string }).password === 'right password'
          ? makeAuthUser({ name: 'Erin Estimator', role: 'estimator' })
          : { status: 401, body: { detail: 'Email or password is incorrect.' } },
    });
    const { user } = renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/api/projects')).toBe(false);

    await user.type(screen.getByLabelText('Email'), 'erin@example.com');
    await user.type(screen.getByLabelText('Password'), 'wrong password');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.');
    // A wrong password is not a "session ended" 401.
    expect(screen.queryByRole('heading', { name: 'Sign-in required' })).not.toBeInTheDocument();

    await user.clear(screen.getByLabelText('Password'));
    await user.type(screen.getByLabelText('Password'), 'right password');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Account: Erin Estimator (Estimator)' }),
    ).toBeInTheDocument();
  });

  it('shows the lockout message', async () => {
    server(makeAuthStatus({ user: null }), {
      'POST /api/auth/login': {
        status: 429,
        body: { detail: 'Too many failed sign-ins. Try again in 15 minutes.' },
      },
    });
    const { user } = renderApp('/');
    await user.type(await screen.findByLabelText('Email'), 'a@example.com');
    await user.type(screen.getByLabelText('Password'), 'whatever pw');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again in 15 minutes');
  });

  it('sends you to sign in when the session ends and back to the same page afterwards', async () => {
    let sessionValid = true;
    const project = makeProject({ id: 'p1', name: 'Redwood Clinic' });
    server(makeAuthStatus(), {
      'GET /api/projects': () =>
        sessionValid ? [project] : { status: 401, body: { detail: 'Sign in required' } },
      'GET /api/projects/:id': () =>
        sessionValid ? project : { status: 401, body: { detail: 'Sign in required' } },
      'GET /api/projects/:id/sheets': [],
      'GET /api/projects/:id/documents': [],
      'GET /api/projects/:id/jobs': [],
      'POST /api/auth/login': () => {
        sessionValid = true;
        return makeAuthUser();
      },
    });
    const { user, router, queryClient } = renderApp('/');
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();

    sessionValid = false;
    await queryClient.invalidateQueries({ queryKey: ['projects'] });
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByText(/Your session has ended/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');

    await user.type(screen.getByLabelText('Email'), 'avery@example.com');
    await user.type(screen.getByLabelText('Password'), 'my password');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');
  });

  it('says a change made as the session ended was not saved, on the sign-in page and after', async () => {
    let sessionValid = true;
    const project = makeProject({ id: 'p1', name: 'Redwood Clinic' });
    server(makeAuthStatus(), {
      'GET /api/projects': () =>
        sessionValid ? [project] : { status: 401, body: { detail: 'Sign in required' } },
      'PATCH /api/projects/:id': { status: 401, body: { detail: 'Sign in required' } },
      'POST /api/auth/login': () => {
        sessionValid = true;
        return makeAuthUser();
      },
    });
    // The app's own client: its mutation cache is what remembers the refused change.
    const { user, queryClient } = renderApp('/', createQueryClient());
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();

    sessionValid = false;
    const save = queryClient.getMutationCache().build(queryClient, {
      mutationFn: () => apiFetch('/projects/p1', { method: 'PATCH', body: { client: 'ACME' } }),
      meta: { errorMessage: 'Couldn’t update the project' },
    });
    await act(() => save.execute(undefined).catch(() => undefined));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(
      screen.getByText(/your last change \(update the project\) wasn’t saved/),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText('Email'), 'avery@example.com');
    await user.type(screen.getByLabelText('Password'), 'my password');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(await screen.findByText('Your last change wasn’t saved')).toBeInTheDocument();
    expect(screen.getByText(/\(update the project\)\. Make it again\./)).toBeInTheDocument();
  });

  it('asks for a new password after signing in with a temporary one', async () => {
    const api = server(makeAuthStatus({ user: makeAuthUser({ must_change_password: true }) }), {
      'POST /api/auth/password': { status: 204 },
    });
    const { user } = renderApp('/');
    expect(
      await screen.findByRole('heading', { name: 'Choose a new password' }),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText('Temporary password'), 'Tmp4567abcdEF');
    await user.type(screen.getByLabelText('New password'), 'my own passphrase');
    await user.type(screen.getByLabelText('Confirm new password'), 'my own passphrase');
    await user.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(api.calls.find((c) => c.path === '/api/auth/password')?.body).toEqual({
      current_password: 'Tmp4567abcdEF',
      new_password: 'my own passphrase',
    });
  });
});

describe('AuthGate: password rules', () => {
  it('uses the install’s minimum length in the hint and the check', async () => {
    server(
      makeAuthStatus({
        mode: 'setup',
        auth_required: true,
        setup_required: true,
        user: null,
        password_min_length: 16,
      }),
    );
    const { user } = renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Set up Estimator' })).toBeInTheDocument();
    expect(screen.getByText(/At least 16 characters/)).toBeInTheDocument();
    await user.type(screen.getByLabelText('Password'), 'fifteen chars!!');
    await user.click(screen.getByRole('button', { name: 'Create admin account' }));
    expect(screen.getByText('Use at least 16 characters.')).toBeInTheDocument();
  });

  it('asks for a new password when the old one no longer meets the rules', async () => {
    const api = server(makeAuthStatus({ user: null, password_min_length: 12 }), {
      'POST /api/auth/login': makeAuthUser({
        must_change_password: true,
        password_change_reason: 'policy',
      }),
      'POST /api/auth/password': { status: 204 },
    });
    const { user } = renderApp('/');
    await user.type(await screen.findByLabelText('Email'), 'avery@example.com');
    await user.type(screen.getByLabelText('Password'), 'old pw 8');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(
      await screen.findByRole('heading', { name: 'Choose a new password' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/no longer meets this workspace’s password rules/)).toHaveTextContent(
      'at least 12 characters',
    );
    expect(screen.queryByText(/temporary password/i)).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('New password'), 'my own passphrase');
    await user.type(screen.getByLabelText('Confirm new password'), 'my own passphrase');
    await user.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(api.calls.find((c) => c.path === '/api/auth/password')?.body).toEqual({
      current_password: 'old pw 8',
      new_password: 'my own passphrase',
    });
  });

  it('asks for the current password (not a temporary one) after a reload', async () => {
    server(
      makeAuthStatus({
        user: makeAuthUser({ must_change_password: true, password_change_reason: 'policy' }),
      }),
    );
    renderApp('/');
    await screen.findByRole('heading', { name: 'Choose a new password' });
    expect(screen.getByLabelText('Current password')).toBeInTheDocument();
    expect(screen.queryByLabelText('Temporary password')).not.toBeInTheDocument();
  });
});

describe('AuthGate: first sign-in with a temporary password', () => {
  it('doesn’t ask again for the temporary password just typed', async () => {
    const api = server(makeAuthStatus({ user: null }), {
      'POST /api/auth/login': makeAuthUser({ must_change_password: true }),
      'POST /api/auth/password': { status: 204 },
    });
    const { user } = renderApp('/');
    await user.type(await screen.findByLabelText('Email'), 'avery@example.com');
    await user.type(screen.getByLabelText('Password'), 'Tmp4567abcdEF');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(
      await screen.findByRole('heading', { name: 'Choose a new password' }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Temporary password')).not.toBeInTheDocument();
    expect(screen.getByLabelText('New password')).toHaveFocus();
    await user.type(screen.getByLabelText('New password'), 'my own passphrase');
    await user.type(screen.getByLabelText('Confirm new password'), 'my own passphrase');
    await user.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByText('Redwood Clinic')).toBeInTheDocument();
    expect(api.calls.find((c) => c.path === '/api/auth/password')?.body).toEqual({
      current_password: 'Tmp4567abcdEF',
      new_password: 'my own passphrase',
    });
  });

  it('asks for it when the server turns the kept one down', async () => {
    server(makeAuthStatus({ user: null }), {
      'POST /api/auth/login': makeAuthUser({ must_change_password: true }),
      'POST /api/auth/password': {
        status: 400,
        body: { detail: 'Your current password is incorrect.' },
      },
    });
    const { user } = renderApp('/');
    await user.type(await screen.findByLabelText('Email'), 'avery@example.com');
    await user.type(screen.getByLabelText('Password'), 'Tmp4567abcdEF');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    await screen.findByRole('heading', { name: 'Choose a new password' });
    await user.type(screen.getByLabelText('New password'), 'my own passphrase');
    await user.type(screen.getByLabelText('Confirm new password'), 'my own passphrase');
    await user.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your current password is incorrect.',
    );
    expect(screen.getByLabelText('Temporary password')).toBeInTheDocument();
  });
});

describe('UserMenu', () => {
  it('shows name and role, links admins to user management and signs out', async () => {
    const api = server(makeAuthStatus(), {
      'POST /api/auth/logout': { status: 204 },
      'GET /api/users': [],
    });
    const { user, router } = renderApp('/');
    const trigger = await screen.findByRole('button', { name: 'Account: Avery Admin (Admin)' });
    expect(screen.queryByText('View only')).not.toBeInTheDocument();

    await user.click(trigger);
    const menu = await screen.findByRole('menu');
    expect(within(menu).getByText('avery@example.com')).toBeInTheDocument();
    await user.click(within(menu).getByRole('menuitem', { name: 'Manage users' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/users'));

    await user.click(screen.getByRole('button', { name: 'Account: Avery Admin (Admin)' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === 'POST' && c.path === '/api/auth/logout')).toBe(true);
    // The next person to sign in starts on Projects, not on the admin-only page left open.
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
  });

  it('marks view-only accounts and hides user management', async () => {
    server(makeAuthStatus({ user: makeAuthUser({ name: 'Vic Viewer', role: 'viewer' }) }));
    const { user } = renderApp('/');
    expect(await screen.findByText('View only')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Account: Vic Viewer (View only)' }));
    const menu = await screen.findByRole('menu');
    expect(within(menu).queryByRole('menuitem', { name: 'Manage users' })).not.toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: 'Change password…' })).toBeInTheDocument();
    // AI assist and the server version sit at the foot of the menu, not as a top-bar icon.
    expect(within(menu).getByText(/^AI assist (on|off)/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Server status/ })).not.toBeInTheDocument();
  });

  it('changes the password from the menu', async () => {
    const api = server(makeAuthStatus(), {
      'POST /api/auth/password': ({ body }) =>
        (body as { current_password: string }).current_password === 'old password'
          ? { status: 204 }
          : { status: 422, body: { detail: 'Your current password is incorrect.' } },
    });
    const { user } = renderApp('/');
    await user.click(await screen.findByRole('button', { name: 'Account: Avery Admin (Admin)' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Change password…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Change password' });
    // Focus starts in the first field, not on the close button.
    expect(within(dialog).getByLabelText('Current password')).toHaveFocus();

    await user.type(within(dialog).getByLabelText('Current password'), 'not it');
    await user.type(within(dialog).getByLabelText('New password'), 'a new passphrase');
    await user.type(within(dialog).getByLabelText('Confirm new password'), 'a new passphrase');
    await user.click(within(dialog).getByRole('button', { name: 'Change password' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Your current password is incorrect.',
    );

    await user.clear(within(dialog).getByLabelText('Current password'));
    await user.type(within(dialog).getByLabelText('Current password'), 'old password');
    await user.click(within(dialog).getByRole('button', { name: 'Change password' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText('Password changed')).toBeInTheDocument();
    expect(api.calls.filter((c) => c.path === '/api/auth/password')).toHaveLength(2);
  });

  it('sets up sign-in from the top bar on an install without accounts', async () => {
    const api = server(
      makeAuthStatus({ mode: 'open', auth_required: false, setup_required: true, user: null }),
      {
        'POST /api/auth/setup': {
          status: 201,
          body: makeAuthUser({ name: 'Pat Admin', email: 'pat@example.com' }),
        },
        'POST /api/auth/logout': { status: 204 },
      },
    );
    const { user } = renderApp('/');
    await user.click(await screen.findByRole('button', { name: 'Workspace: sign-in is off' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Set up sign-in…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Set up sign-in' });
    await user.type(within(dialog).getByLabelText('Your name'), 'Pat Admin');
    await user.type(within(dialog).getByLabelText('Email'), 'pat@example.com');
    await user.type(within(dialog).getByLabelText('Password'), 'long enough pw');
    await user.type(within(dialog).getByLabelText('Confirm password'), 'long enough pw');
    await user.click(within(dialog).getByRole('button', { name: 'Create admin account' }));
    expect(
      await screen.findByRole('button', { name: 'Account: Pat Admin (Admin)' }),
    ).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/api/auth/setup')).toBe(true);
    expect(await screen.findByText('Sign-in is set up')).toBeInTheDocument();

    // From now on this install requires sign-in: signing out shows the sign-in page.
    await user.click(screen.getByRole('button', { name: 'Account: Pat Admin (Admin)' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });
});
