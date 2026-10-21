/**
 * Dev-only routes of the viewer feature. `app/routes.tsx` includes these when
 * `import.meta.env.DEV` is true, so they are compiled out of production builds.
 *
 *   /dev/viewer              demo plan sheet on bundled data (no backend needed)
 *   /dev/viewer/:sheetId     a specific demo sheet (legend, plan, raster)
 *   /dev/viewer?stress       adds a 5,000+ pipe sheet for performance checks
 */
import type { RouteObject } from 'react-router-dom';

export const devViewerRoutes: RouteObject[] = [
  {
    path: 'dev/viewer/:sheetId?',
    lazy: async () => ({ Component: (await import('./dev/DevViewerPage')).DevViewerPage }),
  },
];
