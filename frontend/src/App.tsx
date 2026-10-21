import { useState } from 'react';
import { createBrowserRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from '@/app/AppProviders';
import { routerFuture, routes } from '@/app/routes';

export function App() {
  const [router] = useState(() => createBrowserRouter(routes, { future: routerFuture }));
  return (
    <AppProviders>
      <RouterProvider router={router} future={{ v7_startTransition: true }} />
    </AppProviders>
  );
}
