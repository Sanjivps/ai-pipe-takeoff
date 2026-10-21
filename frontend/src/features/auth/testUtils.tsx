/** Render the app the way `App.tsx` does (providers, sign-in gate, router) for auth tests. */
import { render } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from '@/app/AppProviders';
import { routerFuture, routes } from '@/app/routes';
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
