/**
 * React context for one open sheet viewer:
 *  - `ViewerServices`: long-lived objects (UI store, viewport controller, editor, actions);
 *  - `ViewerModel`: data derived from the current SheetDetail (lookups, spatial indexes,
 *    review queue), rebuilt only when the detail or the visibility filter changes.
 */
import { createContext, useContext } from 'react';

import type { SheetDetail } from '@/api/types';
import type { ReferenceRule } from '@/lib/referenceViews';

import type { HitIndex, ItemFilter } from '../lib/hitTest';
import type { AnyItem, ItemKey, ItemLookup } from '../lib/items';
import type { TakeoffScope } from '../lib/takeoffScope';
import type { VertexIndex } from '../lib/snapping';
import type { ViewerActions } from './useViewerActions';
import type { ViewerStore } from './store';
import type { Editor } from './useEditor';
import type { ViewportController } from './viewportController';

export interface ViewerServices {
  sheetId: string;
  projectId: string;
  store: ViewerStore;
  controller: ViewportController;
  editor: Editor;
  actions: ViewerActions;
  /**
   * View-only account: the drawing, items, history and measure tool only. Edit controls are
   * hidden or disabled and the actions refuse edits (the server refuses them too).
   */
  readOnly?: boolean;
}

export interface ViewerModel {
  detail: SheetDetail;
  lookup: ItemLookup;
  hitIndex: HitIndex;
  vertexIndex: VertexIndex;
  /** Flagged, visible items in reading order. */
  reviewQueue: readonly ItemKey[];
  /** Whether an item of `kind`/`system` is currently shown. */
  visible: ItemFilter;
  /**
   * Reference-only views of this sheet whose rule applies (their auto items are counted on
   * another sheet or plan; `lib/referenceViews.ts`). Absent until the project's sheets load.
   */
  reference?: ReferenceRule;
  /** What of this sheet the takeoff counts (its repeat views, reference rule, existing work). */
  scope: TakeoffScope;
  /**
   * Does the takeoff count this item (`countsInTakeoff`)? Only then is its review flag one of
   * the sheet's items to review: the queue, the header count, the table's Needs review filter
   * and every status label use it, so an item outside the count never reads "Needs review".
   */
  countsForReview: (entry: AnyItem) => boolean;
  /**
   * The scope is final: the project's sheets (the reference rule) and settings (existing
   * work) have loaded. `?review=1` waits for it before picking the first item.
   */
  scopeReady: boolean;
}

export const ViewerServicesContext = createContext<ViewerServices | null>(null);
export const ViewerModelContext = createContext<ViewerModel | null>(null);

export function useViewerServices(): ViewerServices {
  const value = useContext(ViewerServicesContext);
  if (!value) throw new Error('useViewerServices must be used inside the sheet viewer');
  return value;
}

export function useViewerModel(): ViewerModel {
  const value = useContext(ViewerModelContext);
  if (!value) throw new Error('useViewerModel must be used inside the sheet viewer');
  return value;
}
