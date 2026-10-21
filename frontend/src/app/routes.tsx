/**
 * Route table. Feature pages are code-split: each route lazily imports a module and picks
 * its named export (the file name), e.g. `features/projects/ProjectsPage.tsx` must export
 * `ProjectsPage`.
 *
 *   /                                        ProjectsPage
 *   /projects/:projectId                     ProjectPage (header + tabs, renders <Outlet/>)
 *     index                                  -> redirect to "sheets"
 *     sheets | takeoff | activity | settings SheetsTab | TakeoffTab | ActivityTab | SettingsTab
 *   /admin/users                             UsersPage (admins: accounts and roles)
 *   /projects/:projectId/sheets/:sheetId     SheetViewerPage (full screen, no top bar)
 *   *                                        404
 */
import type { ComponentType } from 'react';
import { Navigate, Outlet, type RouteObject } from 'react-router-dom';

import { AppLayout, FullPageSpinner, NotFoundPage, RouteErrorPage } from '@/components/layout';
import { devViewerRoutes } from '@/features/viewer/devRoutes';

/** Lazy route module that renders the named export `name` of the imported module. */
function page<K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) {
  return async () => ({ Component: (await load())[name] });
}

export const routes: RouteObject[] = [
  {
    element: <Outlet />,
    errorElement: <RouteErrorPage />,
    HydrateFallback: FullPageSpinner,
    children: [
      {
        element: <AppLayout />,
        children: [
          {
            index: true,
            lazy: page(() => import('@/features/projects/ProjectsPage'), 'ProjectsPage'),
          },
          { path: 'projects', element: <Navigate to="/" replace /> },
          {
            path: 'projects/:projectId',
            lazy: page(() => import('@/features/projects/ProjectPage'), 'ProjectPage'),
            children: [
              { index: true, element: <Navigate to="sheets" replace /> },
              {
                path: 'sheets',
                lazy: page(() => import('@/features/projects/SheetsTab'), 'SheetsTab'),
              },
              {
                path: 'takeoff',
                lazy: page(() => import('@/features/takeoff/TakeoffTab'), 'TakeoffTab'),
              },
              {
                path: 'compare',
                lazy: page(() => import('@/features/compare/CompareTab'), 'CompareTab'),
              },
              {
                path: 'activity',
                lazy: page(() => import('@/features/history/ActivityTab'), 'ActivityTab'),
              },
              {
                path: 'settings',
                lazy: page(() => import('@/features/settings/SettingsTab'), 'SettingsTab'),
              },
            ],
          },
          {
            path: 'admin/users',
            lazy: page(() => import('@/features/admin/UsersPage'), 'UsersPage'),
          },
          // Dev-only UI kit gallery; compiled out of production builds.
          ...(import.meta.env.DEV
            ? [{ path: '__ui', lazy: page(() => import('@/dev/UiGallery'), 'UiGallery') }]
            : []),
          { path: '*', element: <NotFoundPage /> },
        ],
      },
      {
        path: 'projects/:projectId/sheets/:sheetId',
        lazy: page(() => import('@/features/viewer/SheetViewerPage'), 'SheetViewerPage'),
      },
      // Dev-only viewer on bundled demo data; compiled out of production builds.
      ...(import.meta.env.DEV ? devViewerRoutes : []),
    ],
  },
];

/** React Router v7 behaviours opted into now, so the upgrade is a no-op and logs stay clean. */
export const routerFuture = {
  v7_fetcherPersist: true,
  v7_normalizeFormMethod: true,
  v7_partialHydration: true,
  v7_relativeSplatPath: true,
  v7_skipActionErrorRevalidation: true,
} as const;
