import { useQueryClient } from '@tanstack/react-query';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Outlet, ScrollRestoration } from 'react-router-dom';

import { queryKeys } from '@/api/queryKeys';
import type { ProjectOut, SheetDetail, SheetOut } from '@/api/types';
import { displayTitle, sheetLabel } from '@/lib/sheetLabel';
import { isEditableTarget, isMacPlatform, matchesHotkey, parseHotkey } from '@/lib/useHotkeys';

import { CommandPalette } from './CommandPalette';
import { setCommandPaletteOpen, useCommandPaletteOpen } from './command-store';
import { recordRecent } from './recent-items';
import { RouteAnnouncer } from './RouteAnnouncer';
import { useRouteContext } from './route-context';
import { openShortcutsDialog, useShortcutsDialogOpen } from './shortcuts-store';

const MOD_K = parseHotkey('mod+k');

/** The shortcut sheet (and the viewer's key list it shows) loads the first time it opens. */
const ShortcutsDialog = lazy(() =>
  import('./ShortcutsDialog').then((m) => ({ default: m.ShortcutsDialog })),
);

/** Mounts the shortcut sheet on first open and keeps it, so later closes still animate. */
function LazyShortcutsDialog() {
  const open = useShortcutsDialogOpen();
  const [wanted, setWanted] = useState(open);
  if (open && !wanted) setWanted(true);
  if (!wanted) return null;
  return (
    <Suspense fallback={null}>
      <ShortcutsDialog />
    </Suspense>
  );
}

/**
 * App-wide keys: ⌘K / Ctrl+K toggles the command palette (even while typing), "?" opens the
 * shortcut sheet (the viewer has its own), "/" focuses the page's search field: an input
 * marked `data-page-search`.
 */
function useGlobalShortcuts(inViewer: boolean) {
  const paletteOpen = useCommandPaletteOpen();
  const state = useRef({ inViewer, paletteOpen });
  useEffect(() => {
    state.current = { inViewer, paletteOpen };
  }, [inViewer, paletteOpen]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing) return;
      if (matchesHotkey(event, MOD_K, isMacPlatform())) {
        event.preventDefault();
        setCommandPaletteOpen(!state.current.paletteOpen);
        return;
      }
      if (event.defaultPrevented || isEditableTarget(event.target)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      // Leave keys to an open dialog or menu.
      if (document.querySelector('[role=dialog], [role=alertdialog], [role=menu]')) return;
      if (event.key === '?' && !state.current.inViewer) {
        event.preventDefault();
        openShortcutsDialog();
      } else if (event.key === '/') {
        const search = document.querySelector<HTMLInputElement>('[data-page-search]');
        if (search) {
          event.preventDefault();
          search.focus();
          search.select();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}

/** Remembers the projects and sheets the user opens, for "Recent" in the palette. */
function useRecentTracking(projectId: string | undefined, sheetId: string | undefined) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!projectId) return;
    const record = (): boolean => {
      const project =
        qc.getQueryData<ProjectOut>(queryKeys.projectDetail(projectId)) ??
        qc.getQueryData<ProjectOut[]>(queryKeys.projects())?.find((p) => p.id === projectId);
      if (sheetId) {
        const sheet =
          qc.getQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId))?.sheet ??
          qc.getQueryData<SheetOut[]>(queryKeys.sheets(projectId))?.find((s) => s.id === sheetId);
        if (!sheet || !project) return false;
        recordRecent({
          kind: 'sheet',
          id: sheetId,
          projectId,
          label: sheet.title
            ? `${sheetLabel(sheet)} · ${displayTitle(sheet.title)}`
            : sheetLabel(sheet),
          hint: project.name,
          href: `/projects/${projectId}/sheets/${sheetId}`,
        });
        return true;
      }
      if (!project) return false;
      recordRecent({
        kind: 'project',
        id: projectId,
        projectId,
        label: project.name,
        hint: project.client ?? undefined,
        href: `/projects/${projectId}`,
      });
      return true;
    };
    if (record()) return;
    const unsubscribe = qc.getQueryCache().subscribe((event) => {
      if (event.type === 'updated' && record()) unsubscribe();
    });
    return unsubscribe;
  }, [qc, projectId, sheetId]);
}

/**
 * Root of every route (app pages and the full-screen viewer): the command palette, the
 * shortcut sheet, the app-wide keys and the screen-reader announcement of page changes.
 */
export function RootLayout() {
  const { projectId, sheetId, inViewer } = useRouteContext();
  useGlobalShortcuts(inViewer);
  useRecentTracking(projectId, sheetId);
  return (
    <>
      <Outlet />
      <CommandPalette />
      <RouteAnnouncer />
      <LazyShortcutsDialog />
      {/* Here, not in AppLayout: it stays mounted through the viewer, so Back from a sheet
          returns the list to where it was. */}
      <ScrollRestoration />
    </>
  );
}
