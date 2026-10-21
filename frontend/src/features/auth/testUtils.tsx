/** Render the app the way `App.tsx` does (providers, sign-in gate, router) for auth tests. */
import { render } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from '@/app/AppProviders';
import { routerFuture, routes } from '@/app/routes';
import { mockApi, type MockReply, type MockRequest } from '@/test/mockApi';
import { createTestQueryClient } from '@/test/utils';

import type { AuthStatus, AuthUser } from './api';
import { AuthGate } from './AuthGate';

export function makeAuthUser(overrides: Partial<AuthUser> = {}): AuthUser {
  return {
    id: 'u1',
    email: 'avery@example.com',
    name: 'Avery Admin',
    role: 'admin',
    must_change_password: false,
    ...overrides,
  };
}

export function makeAuthStatus(overrides: Partial<AuthStatus> = {}): AuthStatus {
  return {
    mode: 'accounts',
    auth_required: true,
    setup_required: false,
    user: makeAuthUser(),
    ...overrides,
  };
}

export function renderApp(path = '/') {
  const queryClient = createTestQueryClient();
  const router = createMemoryRouter(routes, { initialEntries: [path], future: routerFuture });
  const user = userEvent.setup();
  const result = render(
    <AppProviders queryClient={queryClient}>
      <AuthGate>
        <RouterProvider router={router} future={{ v7_startTransition: true }} />
      </AuthGate>
    </AppProviders>,
  );
  return { ...result, user, router, queryClient };
}

type Handlers = Parameters<typeof mockApi>[0];

const isReply = (value: unknown): value is MockReply =>
  typeof value === 'object' &&
  value !== null &&
  typeof (value as MockReply).status === 'number' &&
  Object.keys(value).every((k) => ['status', 'body', 'headers'].includes(k));

/**
 * `mockApi` plus a `GET /api/auth/status` that follows the session like the server does: a
 * successful login or setup signs the returned user in, a logout signs out.
 */
export function mockAuthApi(initial: AuthStatus | MockReply, handlers: Handlers = {}) {
  let current: AuthStatus | MockReply = initial;
  const withSession: Handlers = { ...handlers };
  const track = (key: string, signedIn: boolean) => {
    const handler = withSession[key];
    if (handler === undefined) return;
    withSession[key] = async (req: MockRequest) => {
      const value: unknown =
        typeof handler === 'function'
          ? await (handler as (r: MockRequest) => unknown)(req)
          : handler;
      const reply = isReply(value) ? value : { status: 200, body: value };
      if (reply.status < 300) {
        current = signedIn
          ? makeAuthStatus({ user: reply.body as AuthUser })
          : { ...(current as AuthStatus), user: null };
      }
      return value as MockReply;
    };
  };
  track('POST /api/auth/login', true);
  track('POST /api/auth/setup', true);
  track('POST /api/auth/logout', false);
  return mockApi({ 'GET /api/auth/status': () => current, ...withSession });
}
