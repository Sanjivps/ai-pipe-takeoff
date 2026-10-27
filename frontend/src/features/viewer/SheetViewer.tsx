/**
 * The sheet review workspace: header, tool rail, drawing canvas, inspector and items table.
 *
 * `SheetViewer` loads the sheet and handles loading/error states; `ViewerWorkspace` (keyed by
 * sheet) owns the per-sheet services: UI store, viewport controller, editor (undo history)
 * and the derived model (indexes, review queue).
 */
import { ArrowLeft, FileQuestion } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Link } from 'react-router-dom';

import { isApiError } from '@/api/client';
import { useProjectSettings, useSheetDetail, useSheets } from '@/api/hooks';
import type { ItemKind, SheetDetail } from '@/api/types';
import { ErrorPanel } from '@/components/layout';
import { buttonClasses, EmptyState, Skeleton, useToastPlacement } from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { referenceRule } from '@/lib/referenceViews';
import { displayTitle, sheetLabel } from '@/lib/sheetLabel';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { CalibrateDialog, ExampleDialog } from './components/ToolDialogs';
import { FirstRunHints } from './components/FirstRunHints';
import { HighlightBar } from './components/HighlightBar';
import { SheetBanners } from './components/Banners';
import { ShortcutsDialog } from './components/ShortcutsDialog';
import { Toolbar } from './components/Toolbar';
import { ToolHint } from './components/ToolHint';
import { ViewerHeader, type SheetNav } from './components/ViewerHeader';
import { SheetCanvas } from './canvas/SheetCanvas';
import { Inspector } from './inspector/Inspector';
import type { HighlightRequest } from './lib/highlight';
import { buildHitIndex, type ItemFilter } from './lib/hitTest';
import { ItemLookup, type AnyItem } from './lib/items';
import { buildReviewQueue } from './lib/review';
import { countsInTakeoff, takeoffScope } from './lib/takeoffScope';
import { buildVertexIndex } from './lib/snapping';
import { ItemsTable } from './table/ItemsTable';
import {
  useViewerModel,
  useViewerServices,
  ViewerModelContext,
  ViewerServicesContext,
  type ViewerModel,
  type ViewerServices,
} from './state/context';
import {
  createStore,
  initialViewerState,
  loadPrefs,
  savePrefs,
  useViewer,
  ViewerStoreContext,
  type ViewerState,
  type ViewerStore,
} from './state/store';
import { useEditor } from './state/useEditor';
import { useApplyHighlight } from './state/useHighlight';
import { useJobWatcher } from './state/useJobProgress';
import { useViewerActions } from './state/useViewerActions';
import { useViewerHotkeys } from './state/useViewerHotkeys';
import { ViewportController } from './state/viewportController';

export type { SheetNav };

export interface SheetViewerProps {
  projectId: string;
  sheetId: string;
  nav: SheetNav;
  /** Open on the first item that needs review (as if N was pressed). */
  startReview?: boolean;
  /** Items to trace and frame ("Show on drawing" from the takeoff or the activity log). */
  highlight?: HighlightRequest | null;
  /** The estimator closed the highlight bar. */
  onHighlightDismiss?: () => void;
}

/**
 * View settings carried from one sheet to the next within the session (visibility, chosen
 * types, table tab), so paging through a set doesn't reset the estimator's setup.
 */
let carryOver: Partial<ViewerState> = {};

function carry(state: ViewerState): Partial<ViewerState> {
  return {
    hiddenSystems: state.hiddenSystems,
    hiddenKinds: state.hiddenKinds,
    fixtureType: state.fixtureType,
    fittingType: state.fittingType,
    tableTab: state.tableTab,
    tableFilter: state.tableFilter,
  };
}

export function SheetViewer({
  projectId,
  sheetId,
  nav,
  startReview = false,
  highlight = null,
  onHighlightDismiss,
}: SheetViewerProps) {
  const query = useSheetDetail(sheetId);

  const titled = query.data?.sheet;
  // Read by the route announcer when ] / [ open the next sheet.
  useDocumentTitle(
    titled ? `${sheetLabel(titled)}${titled.title ? ` ${displayTitle(titled.title)}` : ''}` : null,
  );

  if (query.isPending) return <ViewerSkeleton nav={nav} />;
  if (query.isError) {
    const notFound = isApiError(query.error) && query.error.isNotFound;
    return (
      <div className="flex h-dvh flex-col bg-canvas">
        <BareHeader nav={nav} />
        <div className="flex flex-1 items-start justify-center overflow-y-auto px-6 pt-[8vh]">
          {notFound ? (
            <EmptyState
              headingLevel={1}
              icon={<FileQuestion />}
              title="This sheet no longer exists"
              description="It may have been removed with its drawing set."
              action={
                <Link
                  to={nav.backHref}
                  state={nav.backState}
                  className={buttonClasses({ variant: 'primary' })}
                >
                  Back to sheets
                </Link>
              }
            />
          ) : (
            <ErrorPanel
              headingLevel={1}
              title="This sheet couldn’t be opened"
              error={query.error}
              onRetry={() => void query.refetch()}
              showHomeLink={false}
              secondaryAction={
                <Link
                  to={nav.backHref}
                  state={nav.backState}
                  className={buttonClasses({ variant: 'secondary' })}
                >
                  <ArrowLeft aria-hidden="true" />
                  Back to sheets
                </Link>
              }
            />
          )}
        </div>
      </div>
    );
  }
  return (
    <ViewerWorkspace
      key={sheetId}
      detail={query.data}
      projectId={projectId}
      sheetId={sheetId}
      nav={nav}
      startReview={startReview}
      highlight={highlight}
      onHighlightDismiss={onHighlightDismiss}
    />
  );
}

function BareHeader({ nav }: { nav: SheetNav }) {
  return (
    <header className="flex h-[52px] shrink-0 items-center gap-3 border-b border-line bg-surface px-3">
      <Link
        to={nav.backHref}
        state={nav.backState}
        aria-label="Back to sheets"
        className={buttonClasses({ variant: 'ghost', size: 'sm' })}
      >
        <ArrowLeft aria-hidden="true" />
        Sheets
      </Link>
    </header>
  );
}

/** The workspace's shape while the sheet loads: header, tool rail, sheet, inspector, table. */
function ViewerSkeleton({ nav }: { nav: SheetNav }) {
  return (
    <div className="flex h-dvh flex-col bg-canvas" aria-busy="true" aria-label="Loading sheet">
      <header className="flex h-[52px] shrink-0 items-center gap-3 border-b border-line bg-surface px-3">
        <Link
          to={nav.backHref}
          state={nav.backState}
          aria-label="Back to sheets"
          className={buttonClasses({ variant: 'ghost', size: 'sm' })}
        >
          <ArrowLeft aria-hidden="true" />
          Sheets
        </Link>
        <span aria-hidden="true" className="mx-1 h-5 w-px shrink-0 bg-line" />
        <Skeleton className="h-4 w-10" />
        <Skeleton className="h-4 w-48" />
        <div className="ml-auto flex items-center gap-2">
          <Skeleton className="h-8 w-36" />
          <Skeleton className="h-7 w-28" />
          <Skeleton className="h-7 w-40" />
        </div>
      </header>
      <div className="flex min-h-0 flex-1">
        <div className="flex w-[52px] shrink-0 flex-col items-center gap-2 border-r border-line bg-surface py-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="size-8" />
          ))}
        </div>
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 items-center justify-center p-10">
            <Skeleton className="aspect-[17/11] max-h-full w-full max-w-4xl rounded-sm bg-surface shadow-sm" />
          </div>
          <div className="flex h-10 shrink-0 items-center gap-4 border-t border-line bg-surface px-3">
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-4 w-20" />
            <Skeleton className="h-4 w-20" />
          </div>
        </div>
        <div className="flex w-[320px] shrink-0 flex-col gap-3 border-l border-line bg-surface p-4 max-lg:w-[280px]">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-5 w-16" />
          <Skeleton className="h-4 w-48" />
          <Skeleton className="mt-6 h-4 w-14" />
          <Skeleton className="h-6 w-32" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="mt-6 h-4 w-20" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-3/4" />
        </div>
      </div>
    </div>
  );
}

/** Visibility filter from the store's hidden systems/kinds. */
function useVisibility(store: ViewerStore): ItemFilter {
  const hiddenSystems = useSyncExternalStore(store.subscribe, () => store.get().hiddenSystems);
  const hiddenKinds = useSyncExternalStore(store.subscribe, () => store.get().hiddenKinds);
  return useMemo<ItemFilter>(
    () => (kind: ItemKind, system: string | null) => {
      if (hiddenKinds.has(kind)) return false;
      if (kind === 'fixture' || hiddenSystems.size === 0) return true;
      return !hiddenSystems.has((system || 'UNKNOWN').toUpperCase());
    },
    [hiddenSystems, hiddenKinds],
  );
}

function ViewerWorkspace({
  detail,
  projectId,
  sheetId,
  nav,
  startReview,
  highlight,
  onHighlightDismiss,
}: {
  detail: SheetDetail;
  projectId: string;
  sheetId: string;
  nav: SheetNav;
  startReview: boolean;
  highlight: HighlightRequest | null;
  onHighlightDismiss?: () => void;
}) {
  const [store] = useState(() =>
    createStore(
      initialViewerState({
        ...loadPrefs(),
        ...carryOver,
        // The table shows the flagged item's row (its filter stays the estimator's choice).
        ...(startReview ? { tableOpen: true } : {}),
      }),
    ),
  );
  const [controller] = useState(() => new ViewportController());
  useEffect(() => () => controller.dispose(), [controller]);

  // Persist preferences and carry view settings to the next sheet.
  useEffect(() => {
    let timer = 0;
    const unsubscribe = store.subscribe(() => {
      carryOver = carry(store.get());
      window.clearTimeout(timer);
      timer = window.setTimeout(() => savePrefs(store.get()), 400);
    });
    return () => {
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [store]);

  const editor = useEditor(sheetId, projectId, store);
  const visible = useVisibility(store);

  const indexes = useMemo(
    () => ({
      lookup: new ItemLookup(detail),
      hitIndex: buildHitIndex(detail),
      vertexIndex: buildVertexIndex(detail.pipes),
    }),
    [detail],
  );
  // The takeoff's reference-only rule needs the sheet numbers in the takeoff (a string key,
  // so a sheet list refetch with the same numbers keeps the model).
  const sheetsQuery = useSheets(projectId);
  const projectSheets = sheetsQuery.data;
  const includedKey = projectSheets
    ? projectSheets
        .filter((s) => s.included)
        .map((s) => s.sheet_number ?? '')
        .join('\n')
    : null;
  const reference = useMemo(
    () => (includedKey == null ? undefined : referenceRule(detail.sheet, includedKey.split('\n'))),
    [detail.sheet, includedKey],
  );
  // The review queue (and the header's Needs review count) holds the flagged items the
  // takeoff counts, the sheet card's number. Riser and reference-only repeats and excluded
  // existing work are not in it, and every status display says so (`countsForReview`).
  const settings = useProjectSettings(projectId);
  const includeExisting = settings.data?.include_existing ?? false;
  // Settings that failed to load fall back to the default (existing work left out).
  const scopeReady = (reference !== undefined || sheetsQuery.isError) && !settings.isPending;
  const scope = useMemo(
    () =>
      takeoffScope(detail.sheet.views ?? [], reference, includeExisting, detail.diagram_items ?? []),
    [detail.sheet.views, reference, includeExisting, detail.diagram_items],
  );
  const countsForReview = useCallback((e: AnyItem) => countsInTakeoff(e, scope), [scope]);
  const reviewQueue = useMemo(
    () =>
      buildReviewQueue(
        detail,
        detail.sheet.height,
        (e) => countsForReview(e) && visible(e.kind, e.kind === 'fixture' ? null : e.item.system),
      ),
    [detail, visible, countsForReview],
  );
  const model = useMemo<ViewerModel>(
    () => ({
      detail,
      ...indexes,
      reviewQueue,
      visible,
      reference,
      scope,
      countsForReview,
      scopeReady,
    }),
    [detail, indexes, reviewQueue, visible, reference, scope, countsForReview, scopeReady],
  );

  const readOnly = !useCanEdit();
  const actions = useViewerActions(store, controller, editor, model, readOnly);
  const services = useMemo<ViewerServices>(
    () => ({ sheetId, projectId, store, controller, editor, actions, readOnly }),
    [sheetId, projectId, store, controller, editor, actions, readOnly],
  );

  return (
    <ViewerStoreContext.Provider value={store}>
      <ViewerServicesContext.Provider value={services}>
        <ViewerModelContext.Provider value={model}>
          <WorkspaceLayout
            nav={nav}
            startReview={startReview}
            highlight={highlight}
            onHighlightDismiss={onHighlightDismiss}
          />
        </ViewerModelContext.Provider>
      </ViewerServicesContext.Provider>
    </ViewerStoreContext.Provider>
  );
}

/**
 * Go to the first flagged item once the drawing is fitted on screen (`?review=1`), and only
 * once the takeoff scope is final (`scopeReady`): before the sheet list loads, a
 * reference-only item would still look like one to review.
 */
function useStartReview(enabled: boolean, scopeReady: boolean, services: ViewerServices) {
  const started = useRef(false);
  const { actions, controller, store } = services;
  useEffect(() => {
    if (!enabled || !scopeReady || started.current) return;
    let frame = 0;
    let tries = 0;
    const tick = () => {
      // Framing needs the measured canvas; give up waiting after about a second.
      if (!controller.ready && tries++ < 60) {
        frame = requestAnimationFrame(tick);
        return;
      }
      started.current = true;
      actions.stepReview(1);
      // Picked for the person, not by them: the tips don't count it as their first step.
      store.set({ autoReviewKey: store.get().reviewKey });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [enabled, scopeReady, actions, controller, store]);
}

function WorkspaceLayout({
  nav,
  startReview,
  highlight,
  onHighlightDismiss,
}: {
  nav: SheetNav;
  startReview: boolean;
  highlight: HighlightRequest | null;
  onHighlightDismiss?: () => void;
}) {
  const services = useViewerServices();
  const model = useViewerModel();
  const { detail } = model;
  useViewerHotkeys(services, nav);
  useJobWatcher();
  useStartReview(startReview && !highlight, model.scopeReady, services);
  useApplyHighlight(highlight, services, model);
  const tool = useViewer((s) => s.tool);
  const sheet = detail.sheet;
  // Toasts sit above the items table, clear of the inspector's footer.
  useToastPlacement('bottom-center');

  return (
    <div className="relative flex h-dvh flex-col overflow-hidden bg-canvas" data-tool={tool}>
      <ViewerHeader nav={nav} />
      <div className="flex min-h-0 flex-1">
        <Toolbar />
        <main className="flex min-w-0 flex-1 flex-col" aria-label="Drawing">
          <SheetBanners sheet={sheet} />
          <HighlightBar onDismiss={onHighlightDismiss} />
          <div className="relative min-h-0 flex-1">
            <SheetCanvas sheet={sheet} />
            <ToolHint />
            <FirstRunHints />
          </div>
          <ItemsTable />
        </main>
        <Inspector />
      </div>
      <CalibrateDialog sheet={sheet} />
      <ExampleDialog sheet={sheet} />
      <ShortcutsDialog />
    </div>
  );
}
