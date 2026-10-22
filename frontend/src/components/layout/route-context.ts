import { matchPath, useLocation } from 'react-router-dom';

/** Route context: the project (and sheet) the user is looking at, if any. */
export function useRouteContext(): { projectId?: string; sheetId?: string; inViewer: boolean } {
  const { pathname } = useLocation();
  const sheet = matchPath('/projects/:projectId/sheets/:sheetId', pathname);
  if (sheet) {
    return { projectId: sheet.params.projectId, sheetId: sheet.params.sheetId, inViewer: true };
  }
  const project = matchPath('/projects/:projectId/*', pathname);
  return { projectId: project?.params.projectId, inViewer: pathname.startsWith('/dev/viewer') };
}

/** The transition key for a pathname: one key per page; a project's tabs share one. */
export function pageKey(pathname: string): string {
  const project = /^\/projects\/[^/]+/.exec(pathname);
  return project ? project[0] : pathname;
}
