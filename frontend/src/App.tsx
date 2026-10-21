import { useState } from 'react';
import { createBrowserRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from '@/app/AppProviders';
import { routerFuture, routes } from '@/app/routes';
import { AuthGate } from '@/features/auth/AuthGate';

export function App() {
  const [router] = useState(() => createBrowserRouter(routes, { future: routerFuture }));
  return (
    <AppProviders>
      <AuthGate>
        <RouterProvider router={router} future={{ v7_startTransition: true }} />
      </AuthGate>
    </AppProviders>
  );
}
