/**
 * High-level viewer actions shared by the keyboard shortcuts, toolbar, header, table and
 * canvas: switching tools, cancelling, stepping through the review queue, acting on the
 * selection. The returned object is stable; it reads the latest model through a ref.
 */
import { useEffect, useMemo, useRef } from 'react';

import { bboxesUnion, distance } from '@/lib/geometry';
import { UNKNOWN_SYSTEM } from '@/lib/systems';

import { anyItemBBox, itemKey, type AnyItem, type ItemKey } from '../lib/items';
import { focusInspectorField } from '../lib/focus';
import { awaitingVerification, blockingReasons, stepReviewQueue } from '../lib/review';
import { VIEW_ONLY_TOOLS } from '../tools';
import type { ViewerModel } from './context';
import { EMPTY_DRAFT, type Tool, type ViewerStore } from './store';
import type { Editor } from './useEditor';
import type { ViewportController } from './viewportController';

export interface ViewerActions {
  setTool(tool: Tool): void;
  /** Esc: cancel the current gesture/draft, else clear the selection, else back to Select. */
  cancel(): void;
  /** Enter while drawing: finish the pipe / ruler. Returns true when it handled the key. */
  finishDraft(): boolean;
  /** Backspace while drawing: drop the last point. Returns true when it handled the key. */
  removeLastPoint(): boolean;
  /** Select an item (optionally adding to the selection) and bring it into view. */
  focusItem(key: ItemKey, options?: { additive?: boolean; frame?: boolean }): void;
  /** Go to the next/previous item needing review. True when it selected one. */
  stepReview(direction: 1 | -1): boolean;
  selectAll(): void;
  deleteSelection(): void;
  /**
   * Verify the selection; when it was a flagged item, move on to the next flagged one. A
   * single item that can't be verified yet (no size or no system) stays selected: a toast
   * says what to set and the field takes focus.
   */
  verifySelection(): void;
  zoomToSelection(): void;
}

export function useViewerActions(
  store: ViewerStore,
  controller: ViewportController,
  editor: Editor,
  model: ViewerModel | null,
  /** View-only account: editing tools, verify and delete do nothing. */
  readOnly = false,
): ViewerActions {
  const modelRef = useRef(model);
  useEffect(() => {
    modelRef.current = model;
  });

  return useMemo<ViewerActions>(() => {
    const entriesOf = (keys: Iterable<ItemKey>): AnyItem[] => {
      const m = modelRef.current;
      if (!m) return [];
      return [...keys].map((k) => m.lookup.get(k)).filter((e): e is AnyItem => Boolean(e));
    };

    const frameKeys = (keys: Iterable<ItemKey>, exact = false) => {
      const box = bboxesUnion(entriesOf(keys).map(anyItemBBox));
      if (!box) return;
      if (exact) controller.fitRect(box);
      else controller.frame(box);
    };

    const actions: ViewerActions = {
      setTool(tool) {
        if (readOnly && !VIEW_ONLY_TOOLS.has(tool)) return;
        const s = store.get();
        const needsType =
          (tool === 'fixture' && !s.fixtureType) || (tool === 'fitting' && !s.fittingType);
        store.set({
          tool,
          draft: EMPTY_DRAFT,
          dragBox: null,
          hovered: null,
          toolPicker: needsType ? tool : null,
          calibrateViewId: null,
          // New pipe starts like the selected pipe, else in the sheet's main system and size,
          // never "no system" and never whatever was last edited on another sheet.
          ...(tool === 'pipe' && s.tool !== 'pipe'
            ? {
                pipeDefaults: {
                  ...s.pipeDefaults,
                  ...pipeSeed(modelRef.current, entriesOf(s.selection)),
                },
              }
            : {}),
        });
      },

      cancel() {
        const s = store.get();
        if (s.toolPicker) {
          store.set({ toolPicker: null });
          return;
        }
        if (s.dragBox) {
          store.set({ dragBox: null });
          return;
        }
        if (s.draft.points.length > 0) {
          store.set({ draft: EMPTY_DRAFT });
          return;
        }
        if (s.selection.size > 0) {
          store.set({ selection: new Set() });
          return;
        }
        if (s.tool !== 'select') actions.setTool('select');
      },

      finishDraft() {
        const s = store.get();
        if (s.tool === 'pipe' && s.draft.points.length > 0 && !readOnly) {
          const points = s.draft.points;
          store.set({ draft: EMPTY_DRAFT });
          if (points.length >= 2) void editor.drawPipe(points);
          return true;
        }
        if (s.tool === 'measure' && s.draft.points.length > 0 && !s.draft.done) {
          store.set({ draft: { ...s.draft, cursor: null, done: true } });
          return true;
        }
        return false;
      },

      removeLastPoint() {
        const s = store.get();
        const drawing = s.tool === 'pipe' || s.tool === 'measure' || s.tool === 'calibrate';
        if (!drawing || s.draft.points.length === 0 || s.draft.done) return false;
        store.set({ draft: { ...s.draft, points: s.draft.points.slice(0, -1) } });
        return true;
      },

      focusItem(key, { additive = false, frame = true } = {}) {
        store.set((s) => {
          if (!additive) return { selection: new Set([key]) };
          const next = new Set(s.selection);
          next.add(key);
          return { selection: next };
        });
        if (frame) frameKeys([key]);
      },

      stepReview(direction) {
        const m = modelRef.current;
        if (!m) return false;
        const s = store.get();
        const current = s.selection.size === 1 ? [...s.selection][0]! : null;
        const step = stepReviewQueue(m.reviewQueue, current, direction, s.reviewIndex);
        if (!step) return false;
        if (s.tool !== 'select') actions.setTool('select');
        store.set({ reviewIndex: step.index, reviewKey: step.key });
        actions.focusItem(step.key);
        return true;
      },

      selectAll() {
        const m = modelRef.current;
        if (!m) return;
        const keys: ItemKey[] = [];
        const { detail, visible } = m;
        for (const p of detail.pipes)
          if (visible('pipe', p.system)) keys.push(itemKey('pipe', p.id));
        for (const f of detail.fittings)
          if (visible('fitting', f.system)) keys.push(itemKey('fitting', f.id));
        for (const f of detail.fixtures)
          if (visible('fixture', f.system)) keys.push(itemKey('fixture', f.id));
        store.set({ selection: new Set(keys), tool: 'select', draft: EMPTY_DRAFT });
      },

      deleteSelection() {
        if (readOnly) return;
        const keys = [...store.get().selection];
        if (keys.length > 0) void editor.remove(keys);
      },

      verifySelection() {
        if (readOnly) return;
        const m = modelRef.current;
        const s = store.get();
        const keys = [...s.selection];
        if (!m || keys.length === 0) return;
        // A flagged single item, or the one the review loop is on (an edit may already have
        // taken it out of the queue): continue the loop with the next flagged item.
        if (keys.length === 1) {
          const key = keys[0]!;
          const entry = m.lookup.get(key);
          const blocked = entry && awaitingVerification(entry) ? blockingReasons(entry) : [];
          if (blocked.length > 0) {
            // The editor says what to set; the loop waits here, on the field to fix.
            void editor.verify(keys);
            focusInspectorField(blocked.includes('unknown-system') ? 'system' : 'size');
            return;
          }
          const at = m.reviewQueue.indexOf(key);
          if (at >= 0 || key === s.reviewKey) {
            void editor.verify(keys);
            const rest = m.reviewQueue.filter((k) => k !== key);
            if (rest.length > 0) {
              // Gone from the queue: the item that took its place at reviewIndex is next
              // (as stepReviewQueue does with lastIndex).
              const idx = at >= 0 ? at : Math.max(s.reviewIndex, 0);
              const next = rest[idx % rest.length]!;
              store.set({ reviewIndex: idx, reviewKey: next });
              actions.focusItem(next);
            }
            return;
          }
        }
        void editor.verify(keys);
      },

      zoomToSelection() {
        const sel = store.get().selection;
        if (sel.size > 0) frameKeys(sel, true);
        else controller.fit();
      },
    };
    return actions;
  }, [store, controller, editor, readOnly]);
}

const isUnknownSystem = (code: string | null | undefined) =>
  !code || code.toUpperCase() === UNKNOWN_SYSTEM;

/** The most used system on the sheet, and its most used size (for new pipe). */
export function commonPipe(
  model: Pick<ViewerModel, 'detail'> | null,
): { system: string; size_in: number | null } | Record<string, never> {
  const pipes = model?.detail.pipes ?? [];
  const bySystem = new Map<string, number>();
  for (const p of pipes) {
    if (isUnknownSystem(p.system)) continue;
    const code = p.system.toUpperCase();
    bySystem.set(code, (bySystem.get(code) ?? 0) + 1);
  }
  const system = [...bySystem.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  if (!system) return {};
  const bySize = new Map<number, number>();
  for (const p of pipes)
    if (p.system.toUpperCase() === system && p.size_in != null)
      bySize.set(p.size_in, (bySize.get(p.size_in) ?? 0) + 1);
  const size = [...bySize.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
  return { system, size_in: size };
}

/**
 * What a newly drawn pipe starts as: the one selected pipe's system and size when it has a
 * system, else the sheet's most used system and size (empty when the sheet has no pipe).
 */
export function pipeSeed(
  model: Pick<ViewerModel, 'detail'> | null,
  selected: readonly AnyItem[],
): { system: string; size_in: number | null } | Record<string, never> {
  const only = selected.length === 1 ? selected[0] : undefined;
  if (only?.kind === 'pipe' && !isUnknownSystem(only.item.system))
    return { system: only.item.system.toUpperCase(), size_in: only.item.size_in };
  return commonPipe(model);
}

/** Two clicks this close (screen px) count as a double click on the same spot. */
export const SAME_POINT_PX = 4;

export function isSamePoint(a: readonly number[], b: readonly number[], ptsPerPx: number): boolean {
  return distance([a[0]!, a[1]!], [b[0]!, b[1]!]) <= SAME_POINT_PX * ptsPerPx;
}
