/**
 * Render helpers that mount the real app providers (query cache, tooltips, toasts,
 * breadcrumbs) around a component, optionally inside a memory router.
 */
import { QueryClient } from '@tanstack/react-query';
import { render, type RenderOptions } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement, ReactNode } from 'react';
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router-dom';

import { AppProviders } from '@/app/AppProviders';
import { routerFuture, routes as appRoutes } from '@/app/routes';

/** QueryClient for tests: no retries, no garbage collection during the test. */
export function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Infinity, staleTime: 0, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

export interface ProvidersOptions {
  queryClient?: QueryClient;
}

export function createWrapper({ queryClient = createTestQueryClient() }: ProvidersOptions = {}) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <AppProviders queryClient={queryClient}>{children}</AppProviders>;
  };
}

/** Render a component with providers (no router). */
export function renderWithProviders(
  ui: ReactElement,
  {
    queryClient = createTestQueryClient(),
    ...options
  }: ProvidersOptions & Omit<RenderOptions, 'wrapper'> = {},
) {
  const user = userEvent.setup();
  const result = render(ui, { wrapper: createWrapper({ queryClient }), ...options });
  return { ...result, user, queryClient };
}

/** Render routes (default: the app's) at `path` inside a memory router with providers. */
export function renderRoute(
  path: string,
  {
    routes = appRoutes,
    queryClient = createTestQueryClient(),
  }: ProvidersOptions & { routes?: RouteObject[] } = {},
) {
  const router = createMemoryRouter(routes, { initialEntries: [path], future: routerFuture });
  const user = userEvent.setup();
  const result = render(
    <AppProviders queryClient={queryClient}>
      <RouterProvider router={router} future={{ v7_startTransition: true }} />
    </AppProviders>,
  );
  return { ...result, user, router, queryClient };
}
