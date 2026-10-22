/**
 * UI state of one open sheet viewer (tool, selection, hover, visibility, draft geometry...).
 *
 * A tiny external store instead of React state so high-frequency updates (hover, the rubber
 * band while drawing, the marquee) only re-render the components that select that slice —
 * never the overlay layers with thousands of pipes.
 */
import { createContext, useContext, useSyncExternalStore } from 'react';

import type { BBox, ItemKind, Point } from '@/api/types';

import type { ItemKey } from '../lib/items';
import type { SnapKind } from '../lib/snapping';

export type Tool =
  | 'select'
  | 'pan'
  | 'pipe'
  | 'fixture'
  | 'fitting'
  | 'example'
  | 'calibrate'
  | 'measure';

export type TableFilter = 'all' | 'review' | 'unverified';

export interface Draft {
  /** Committed points of the polyline being drawn (pipe, measure, calibrate). */
  points: Point[];
  /** Snapped cursor position (rubber band end), when over the canvas. */
  cursor: Point | null;
  snap: SnapKind;
  /** Measure tool: the ruler is finished and stays on screen until the next click. */
  done?: boolean;
}

export interface PipeDefaults {
  system: string;
  size_in: number | null;
  existing: boolean;
}

export interface ViewerState {
  tool: Tool;
  /** Fixture type for the Count tool. */
  fixtureType: string | null;
  /** Fitting type for the Add fitting tool. */
  fittingType: string | null;
  selection: ReadonlySet<ItemKey>;
  hovered: ItemKey | null;
  hiddenSystems: ReadonlySet<string>;
  hiddenKinds: ReadonlySet<ItemKind>;
  /** 0..1 opacity of the drawing image ("Dim drawing"). */
  imageOpacity: number;
  tableOpen: boolean;
  tableTab: ItemKind;
  tableFilter: TableFilter;
  draft: Draft;
  /** Marquee / count-by-example box being dragged, sheet points. */
  dragBox: BBox | null;
  /** Space held or middle button: temporary pan. */
  tempPan: boolean;
  /** System/size given to newly drawn pipes (the last ones used). */
  pipeDefaults: PipeDefaults;
  helpOpen: boolean;
  /** Type picker open for the Count fixture / Add fitting tool. */
  toolPicker: 'fixture' | 'fitting' | null;
  /** Two calibration points awaiting the real distance. */
  calibration: [Point, Point] | null;
  /** Box drawn with Count by example, awaiting the fixture type. */
  exampleBox: BBox | null;
  /** Re-analysis job started from this viewer (progress shown until it finishes). */
  jobId: string | null;
  /** Index the last reviewed item had in the review queue (to continue after verifying). */
  reviewIndex: number;
  /**
   * The item the review loop is on (set by N / Enter). Enter on it keeps the loop going even
   * after an edit took it out of the queue (a size fixed in the inspector).
   */
  reviewKey: ItemKey | null;
  /** The item `?review=1` opened on by itself (not picked by the person; the tips ignore it). */
  autoReviewKey: ItemKey | null;
  /** Items opened from a takeoff line or the activity log ("Show on drawing"). */
  highlight: ReadonlySet<ItemKey>;
  highlightInfo: HighlightInfo | null;
  /** "Calibrate this view" from the scale card: the calibration applies to this view. */
  calibrateViewId: number | null;
  /** Items table height in px (null: the default for the window size). */
  tableHeight: number | null;
  /** Items table: leave out items shown for reference (counted on another sheet). */
  hideReference: boolean;
}

export interface HighlightInfo {
  /** Ids asked for (some may no longer be on the sheet). */
  requested: number;
  label: string | null;
  source: 'takeoff' | 'activity' | 'compare';
  /** Manual takeoff id when opened from the Compare tab (for the back link). */
  ref?: string | null;
}

export const EMPTY_DRAFT: Draft = { points: [], cursor: null, snap: 'none' };

const EMPTY_SET: ReadonlySet<never> = new Set();

export function initialViewerState(overrides: Partial<ViewerState> = {}): ViewerState {
  return {
    tool: 'select',
    fixtureType: null,
    fittingType: null,
    selection: EMPTY_SET,
    hovered: null,
    hiddenSystems: EMPTY_SET,
    hiddenKinds: EMPTY_SET,
    imageOpacity: 1,
    tableOpen: true,
    tableTab: 'pipe',
    tableFilter: 'all',
    draft: EMPTY_DRAFT,
    dragBox: null,
    tempPan: false,
    pipeDefaults: { system: 'UNKNOWN', size_in: null, existing: false },
    helpOpen: false,
    toolPicker: null,
    calibration: null,
    exampleBox: null,
    jobId: null,
    reviewIndex: -1,
    reviewKey: null,
    autoReviewKey: null,
    highlight: EMPTY_SET,
    highlightInfo: null,
    calibrateViewId: null,
    tableHeight: null,
    hideReference: false,
    ...overrides,
  };
}

export type Listener = () => void;

export interface Store<S> {
  get: () => S;
  set: (patch: Partial<S> | ((state: S) => Partial<S>)) => void;
  subscribe: (listener: Listener) => () => void;
}

export function createStore<S extends object>(initial: S): Store<S> {
  let state = initial;
  const listeners = new Set<Listener>();
  return {
    get: () => state,
    set: (patch) => {
      const next = typeof patch === 'function' ? patch(state) : patch;
      let changed = false;
      for (const key of Object.keys(next) as (keyof S)[]) {
        if (!Object.is(state[key], next[key])) {
          changed = true;
          break;
        }
      }
      if (!changed) return;
      state = { ...state, ...next };
      for (const listener of listeners) listener();
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

export type ViewerStore = Store<ViewerState>;

export const ViewerStoreContext = createContext<ViewerStore | null>(null);

export function useViewerStoreApi(): ViewerStore {
  const store = useContext(ViewerStoreContext);
  if (!store) throw new Error('useViewerStore must be used inside <ViewerStoreContext>');
  return store;
}

/** Subscribe to a slice of viewer state. The selector must return a stable value. */
export function useViewer<T>(selector: (state: ViewerState) => T): T {
  const store = useViewerStoreApi();
  return useSyncExternalStore(
    store.subscribe,
    () => selector(store.get()),
    () => selector(store.get()),
  );
}

// ------------------------------------------------------------------ persisted preferences

const PREFS_KEY = 'estimator.viewer.prefs.v1';

type Prefs = Pick<ViewerState, 'pipeDefaults' | 'imageOpacity' | 'tableOpen' | 'tableHeight'>;

/** Per-browser conveniences (last pipe system/size, dim level, table open and height). Never throws. */
export function loadPrefs(): Partial<Prefs> {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Partial<Prefs>;
    const out: Partial<Prefs> = {};
    const d = parsed.pipeDefaults;
    if (d && typeof d.system === 'string') {
      out.pipeDefaults = {
        system: d.system,
        size_in: typeof d.size_in === 'number' ? d.size_in : null,
        existing: Boolean(d.existing),
      };
    }
    if (typeof parsed.imageOpacity === 'number' && parsed.imageOpacity >= 0.1)
      out.imageOpacity = Math.min(1, parsed.imageOpacity);
    if (typeof parsed.tableOpen === 'boolean') out.tableOpen = parsed.tableOpen;
    if (typeof parsed.tableHeight === 'number' && parsed.tableHeight >= 120)
      out.tableHeight = Math.min(900, parsed.tableHeight);
    return out;
  } catch {
    return {};
  }
}

export function savePrefs(state: ViewerState): void {
  try {
    const prefs: Prefs = {
      pipeDefaults: state.pipeDefaults,
      imageOpacity: state.imageOpacity,
      tableOpen: state.tableOpen,
      tableHeight: state.tableHeight,
    };
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // Storage unavailable (private mode, quota): preferences just don't persist.
  }
}
