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

const VIEWER = /^\/projects\/[^/]+\/sheets\/[^/]+/;

/**
 * One key per announced page (RouteAnnouncer): a page, a project (its tabs share one key: the
 * focused tab link already says where the user is) or one sheet in the viewer, so ] and [ are
 * announced.
 */
export function announcementKey(pathname: string): string {
  return VIEWER.exec(pathname)?.[0] ?? pageKey(pathname);
}

/** Whether an `announcementKey` is a sheet in the viewer. */
export const isViewerKey = (key: string): boolean => VIEWER.test(key);
