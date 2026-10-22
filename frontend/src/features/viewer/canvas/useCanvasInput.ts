/**
 * Pointer, wheel and gesture handling for the sheet canvas.
 *
 * Navigation (works in every tool):
 *  - drag with the Pan tool, hold Space and drag, or drag with the middle mouse button;
 *  - two-finger trackpad scroll pans; Ctrl/Cmd + wheel and trackpad pinch zoom at the cursor;
 *  - Safari gesture events and two-finger touch pinch zoom too.
 *
 * Tools:
 *  - Select: click picks (Shift toggles), drag on empty space draws a marquee.
 *  - Draw pipe / Measure / Calibrate: click adds snapped points; a second click on the same
 *    spot (double click) finishes; Shift locks the angle.
 *  - Count fixture / Add fitting: click places one item of the chosen type.
 *  - Count by example: drag a box around one symbol.
 *
 * Everything runs off refs and the external store, so the canvas component itself never
 * re-renders on pointer movement.
 */
import { useEffect, useRef, type RefObject } from 'react';

import type { BBox, Point } from '@/api/types';
import { bboxFromCorners, distance } from '@/lib/geometry';

import { hitTest, itemsInBox, nearestPipePoint } from '../lib/hitTest';
import { snapPoint } from '../lib/snapping';
import { wheelZoomFactor } from '../lib/viewport';
import type { ViewerModel, ViewerServices } from '../state/context';
import { EMPTY_DRAFT } from '../state/store';
import { isSamePoint } from '../state/useViewerActions';

/** Pick radius around the cursor, screen px. */
const HIT_PX = 6;
/** Vertex snap radius, screen px. */
const SNAP_PX = 10;
/** Fitting placement: attach to a pipe within this many screen px. */
const FITTING_ATTACH_PX = 14;
/** Drags shorter than this (screen px) are clicks. */
const DRAG_PX = 4;
/** Default fixture box when the sheet has no fixtures to learn from, in points. */
const DEFAULT_FIXTURE_PTS = 14;

type Gesture =
  | { type: 'none' }
  | { type: 'pan'; pointerId: number; last: Point }
  | {
      type: 'box';
      pointerId: number;
      mode: 'marquee' | 'example';
      startLocal: Point;
      start: Point;
      additive: boolean;
    }
  | { type: 'pinch'; ids: [number, number]; lastDist: number; lastMid: Point };

export interface CanvasInputOptions {
  containerRef: RefObject<HTMLDivElement | null>;
  tooltipRef: RefObject<HTMLDivElement | null>;
  services: ViewerServices;
  /** Latest model; read through a ref so handlers stay attached once. */
  model: ViewerModel;
  /** Plan tag for a manually counted fixture of a type (e.g. water_closet -> "WC"). */
  fixtureTag: (type: string) => string | null;
}

function medianFixtureSize(model: ViewerModel): number {
  const sizes = model.detail.fixtures
    .map((f) => Math.max(f.bbox[2] - f.bbox[0], f.bbox[3] - f.bbox[1]))
    .filter((s) => s > 2 && s < 200)
    .sort((a, b) => a - b);
  if (sizes.length === 0) return DEFAULT_FIXTURE_PTS;
  return sizes[Math.floor(sizes.length / 2)]!;
}

export function useCanvasInput({
  containerRef,
  tooltipRef,
  services,
  model,
  fixtureTag,
}: CanvasInputOptions) {
  const modelRef = useRef(model);
  const fixtureTagRef = useRef(fixtureTag);
  useEffect(() => {
    modelRef.current = model;
    fixtureTagRef.current = fixtureTag;
  });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const { store, controller, editor, actions } = services;

    let gesture: Gesture = { type: 'none' };
    const touches = new Map<number, Point>();
    let hoverFrame = 0;
    let lastMove: { local: Point; shift: boolean; alt: boolean } | null = null;

    const local = (e: { clientX: number; clientY: number }): Point =>
      controller.toLocal(e.clientX, e.clientY);
    const toSheet = (p: Point): Point => {
      const v = controller.viewport;
      return [(p[0] - v.tx) / v.scale, (p[1] - v.ty) / v.scale];
    };
    const px = (n: number) => controller.pxToPts(n);

    const isPanning = () => store.get().tool === 'pan' || store.get().tempPan;

    const updateCursor = (hovering = false) => {
      const s = store.get();
      let cursor = 'default';
      if (gesture.type === 'pan') cursor = 'grabbing';
      else if (isPanning()) cursor = 'grab';
      else
        switch (s.tool) {
          case 'select':
            cursor = hovering ? 'pointer' : 'default';
            break;
          case 'pipe':
          case 'measure':
          case 'calibrate':
          case 'example':
          case 'fixture':
          case 'fitting':
            cursor = 'crosshair';
            break;
          default:
            cursor = 'default';
        }
      if (el.style.cursor !== cursor) el.style.cursor = cursor;
    };

    const moveTooltip = (p: Point | null) => {
      const tip = tooltipRef.current;
      if (!tip) return;
      if (!p) {
        tip.style.visibility = 'hidden';
        return;
      }
      // Keep the tooltip inside the canvas: flip to the left/top near the edges.
      const { width, height } = controller.containerSize;
      const tw = tip.offsetWidth || 220;
      const th = tip.offsetHeight || 80;
      const x = p[0] + 16 + tw > width ? p[0] - 12 - tw : p[0] + 16;
      const y = p[1] + 18 + th > height ? p[1] - 12 - th : p[1] + 18;
      tip.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
      tip.style.visibility = 'visible';
    };

    /** Snapped point for the drawing tools. */
    const snapAt = (p: Point, shift: boolean, alt: boolean) => {
      const s = store.get();
      const pts = s.draft.done ? [] : s.draft.points;
      const anchor = pts.at(-1) ?? null;
      return snapPoint({
        cursor: toSheet(p),
        anchor,
        angleLock: shift,
        vertices: modelRef.current.vertexIndex,
        tolerance: px(SNAP_PX),
        extraPoints: pts,
        disableVertexSnap: alt,
      });
    };

    // ---------------------------------------------------------------- hover / draft (rAF)

    const processMove = () => {
      hoverFrame = 0;
      const move = lastMove;
      if (!move) return;
      const s = store.get();
      if (gesture.type !== 'none') return;

      if (s.tool === 'pipe' || s.tool === 'measure' || s.tool === 'calibrate') {
        if (s.draft.done || (s.tool === 'calibrate' && s.calibration)) {
          moveTooltip(null);
          return;
        }
        const snap = snapAt(move.local, move.shift, move.alt);
        store.set({ draft: { ...s.draft, cursor: snap.point, snap: snap.kind }, hovered: null });
        moveTooltip(null);
        updateCursor();
        return;
      }

      if (s.tool === 'select' && !isPanning()) {
        const m = modelRef.current;
        const hit = hitTest(m.hitIndex, toSheet(move.local), px(HIT_PX), m.visible);
        const key = hit?.key ?? null;
        if (key !== s.hovered) store.set({ hovered: key });
        moveTooltip(key ? move.local : null);
        updateCursor(Boolean(key));
        return;
      }

      if (s.hovered) store.set({ hovered: null });
      moveTooltip(null);
      updateCursor();
    };

    const scheduleMove = (e: PointerEvent) => {
      lastMove = { local: local(e), shift: e.shiftKey, alt: e.altKey };
      if (!hoverFrame) hoverFrame = requestAnimationFrame(processMove);
    };

    // ---------------------------------------------------------------- clicks per tool

    const clickDraw = (e: PointerEvent) => {
      const s = store.get();
      const snap = snapAt(local(e), e.shiftKey, e.altKey);
      const p = snap.point;
      if (s.tool === 'measure' && s.draft.done) {
        store.set({ draft: { points: [p], cursor: p, snap: snap.kind } });
        return;
      }
      const pts = s.draft.points;
      const last = pts.at(-1);
      // Second click on the same spot = double click: finish.
      if (last && isSamePoint(last, p, px(1))) {
        actions.finishDraft();
        return;
      }
      const points = [...pts, p];
      if (s.tool === 'calibrate' && points.length === 2) {
        store.set({
          draft: { points, cursor: null, snap: 'none' },
          calibration: [points[0]!, points[1]!],
        });
        return;
      }
      store.set({ draft: { points, cursor: p, snap: snap.kind } });
    };

    const clickPlace = (e: PointerEvent) => {
      const s = store.get();
      const m = modelRef.current;
      const p = toSheet(local(e));
      if (s.tool === 'fixture') {
        if (!s.fixtureType) {
          store.set({ toolPicker: 'fixture' });
          return;
        }
        const half = medianFixtureSize(m) / 2;
        const bbox: BBox = [p[0] - half, p[1] - half, p[0] + half, p[1] + half];
        void editor.placeFixture(bbox, s.fixtureType, fixtureTagRef.current(s.fixtureType));
        return;
      }
      if (!s.fittingType) {
        store.set({ toolPicker: 'fitting' });
        return;
      }
      const attach = nearestPipePoint(m.hitIndex, p, px(FITTING_ATTACH_PX), m.visible);
      void editor.placeFitting({
        x: attach ? attach.point[0] : p[0],
        y: attach ? attach.point[1] : p[1],
        type: s.fittingType,
        system: attach?.pipe.system ?? 'UNKNOWN',
        size_in: attach?.pipe.size_in ?? null,
      });
    };

    // ---------------------------------------------------------------- pointer events

    /** Floating controls inside the canvas (zoom cluster) handle their own input. */
    const onCanvasUi = (e: Event) =>
      e.target instanceof Element && e.target.closest('[data-canvas-ui]') !== null;

    const onPointerDown = (e: PointerEvent) => {
      if (onCanvasUi(e)) return;
      // The drawing takes focus (arrow keys pan) without a keyboard ring for a click. Done
      // here, not by the browser on mousedown (prevented below): a dialog this click opens
      // (Calibrate, Count by example) keeps the focus it moves to its field.
      el.focus({ preventScroll: true, focusVisible: false } as FocusOptions);
      if (e.pointerType === 'touch') {
        touches.set(e.pointerId, local(e));
        if (touches.size === 2) {
          const [a, b] = [...touches.values()] as [Point, Point];
          const ids = [...touches.keys()] as [number, number];
          gesture = {
            type: 'pinch',
            ids,
            lastDist: Math.max(distance(a, b), 1),
            lastMid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2],
          };
          store.set({ dragBox: null });
          return;
        }
      }
      const s = store.get();
      const panButton = e.button === 1 || (e.button === 0 && isPanning());
      // One-finger touch on empty space in Select pans (the natural touch behaviour).
      const touchPan =
        e.pointerType === 'touch' &&
        s.tool === 'select' &&
        !hitTest(
          modelRef.current.hitIndex,
          toSheet(local(e)),
          px(HIT_PX * 2),
          modelRef.current.visible,
        );
      if (panButton || touchPan) {
        e.preventDefault();
        el.setPointerCapture(e.pointerId);
        gesture = { type: 'pan', pointerId: e.pointerId, last: local(e) };
        updateCursor();
        return;
      }
      if (e.button !== 0) return;

      switch (s.tool) {
        case 'select': {
          const m = modelRef.current;
          const hit = hitTest(m.hitIndex, toSheet(local(e)), px(HIT_PX), m.visible);
          if (hit) {
            const key = hit.key;
            if (e.shiftKey || e.metaKey || e.ctrlKey) {
              const next = new Set(s.selection);
              if (next.has(key)) next.delete(key);
              else next.add(key);
              store.set({ selection: next });
            } else if (!s.selection.has(key) || s.selection.size > 1) {
              store.set({ selection: new Set([key]) });
            }
            return;
          }
          el.setPointerCapture(e.pointerId);
          gesture = {
            type: 'box',
            pointerId: e.pointerId,
            mode: 'marquee',
            startLocal: local(e),
            start: toSheet(local(e)),
            additive: e.shiftKey || e.metaKey || e.ctrlKey,
          };
          return;
        }
        case 'example':
          if (s.exampleBox) return;
          el.setPointerCapture(e.pointerId);
          gesture = {
            type: 'box',
            pointerId: e.pointerId,
            mode: 'example',
            startLocal: local(e),
            start: toSheet(local(e)),
            additive: false,
          };
          return;
        case 'pipe':
        case 'measure':
          clickDraw(e);
          return;
        case 'calibrate':
          if (!s.calibration) clickDraw(e);
          return;
        case 'fixture':
        case 'fitting':
          clickPlace(e);
          return;
        default:
          return;
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerType === 'touch' && touches.has(e.pointerId)) {
        touches.set(e.pointerId, local(e));
        if (gesture.type === 'pinch') {
          const a = touches.get(gesture.ids[0]);
          const b = touches.get(gesture.ids[1]);
          if (!a || !b) return;
          const dist = Math.max(distance(a, b), 1);
          const mid: Point = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
          controller.panBy(mid[0] - gesture.lastMid[0], mid[1] - gesture.lastMid[1]);
          controller.zoomAt(dist / gesture.lastDist, mid);
          gesture = { ...gesture, lastDist: dist, lastMid: mid };
          return;
        }
      }
      switch (gesture.type) {
        case 'pan': {
          if (e.pointerId !== gesture.pointerId) return;
          const p = local(e);
          controller.panBy(p[0] - gesture.last[0], p[1] - gesture.last[1]);
          gesture = { ...gesture, last: p };
          return;
        }
        case 'box': {
          if (e.pointerId !== gesture.pointerId) return;
          const p = local(e);
          if (distance(p, gesture.startLocal) < DRAG_PX && !store.get().dragBox) return;
          store.set({ dragBox: bboxFromCorners(gesture.start, toSheet(p)), hovered: null });
          moveTooltip(null);
          return;
        }
        default:
          if (onCanvasUi(e)) {
            onPointerLeave();
            return;
          }
          scheduleMove(e);
      }
    };

    const endGesture = (e: PointerEvent) => {
      touches.delete(e.pointerId);
      const g = gesture;
      if (g.type === 'pinch') {
        if (touches.size < 2) gesture = { type: 'none' };
        return;
      }
      if (g.type === 'pan' && e.pointerId === g.pointerId) {
        gesture = { type: 'none' };
        updateCursor();
        return;
      }
      if (g.type !== 'box' || e.pointerId !== g.pointerId) return;
      gesture = { type: 'none' };
      const box = store.get().dragBox;
      store.set({ dragBox: null });
      const m = modelRef.current;
      if (g.mode === 'example') {
        if (box && box[2] - box[0] >= px(6) && box[3] - box[1] >= px(6)) {
          store.set({ exampleBox: box });
        }
        return;
      }
      // Marquee.
      if (!box) {
        // Click on empty space.
        if (!g.additive && e.type === 'pointerup') store.set({ selection: new Set() });
        return;
      }
      const keys = itemsInBox(m.hitIndex, box, m.visible);
      store.set((s) => {
        if (!g.additive) return { selection: new Set(keys) };
        const next = new Set(s.selection);
        for (const k of keys) next.add(k);
        return { selection: next };
      });
    };

    const onPointerLeave = () => {
      lastMove = null;
      moveTooltip(null);
      const s = store.get();
      const patch: Partial<typeof s> = {};
      if (s.hovered) patch.hovered = null;
      if (s.draft.cursor && !s.draft.done) patch.draft = { ...s.draft, cursor: null };
      store.set(patch);
    };

    // ---------------------------------------------------------------- wheel & gestures

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const p = local(e);
      if (e.ctrlKey || e.metaKey) {
        controller.zoomAt(wheelZoomFactor(e.deltaY, e.deltaMode), p);
        return;
      }
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? controller.containerSize.height : 1;
      let dx = e.deltaX * unit;
      let dy = e.deltaY * unit;
      // Shift + mouse wheel scrolls horizontally.
      if (e.shiftKey && dx === 0) [dx, dy] = [dy, 0];
      controller.panBy(-dx, -dy);
    };

    let gestureScale = 1;
    const onGestureStart = (e: Event) => {
      e.preventDefault();
      gestureScale = 1;
    };
    const onGestureChange = (e: Event) => {
      e.preventDefault();
      const ge = e as Event & { scale: number; clientX: number; clientY: number };
      if (!(ge.scale > 0)) return;
      controller.zoomAt(ge.scale / gestureScale, local(ge));
      gestureScale = ge.scale;
    };

    const onDoubleClick = (e: MouseEvent) => {
      if (onCanvasUi(e)) return;
      // Double click on an item in Select zooms to it.
      const s = store.get();
      if (s.tool !== 'select' || isPanning()) return;
      const m = modelRef.current;
      const hit = hitTest(m.hitIndex, toSheet(local(e)), px(HIT_PX), m.visible);
      if (hit) actions.focusItem(hit.key);
    };

    /**
     * Arrow keys pan the drawing while it has focus (it is a Tab stop, and a click focuses
     * it): 10% of the view per press, 50% with Shift, repeating while held. Bound to the
     * canvas, never the window, so the table, menus and inputs keep their arrow keys.
     */
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey) return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          target.closest(
            'input, textarea, select, [role="dialog"], [data-radix-popper-content-wrapper], [data-canvas-ui]',
          ))
      )
        return;
      const f = e.shiftKey ? 0.5 : 0.1;
      const step: Record<string, [number, number]> = {
        ArrowRight: [-f, 0],
        ArrowLeft: [f, 0],
        ArrowDown: [0, -f],
        ArrowUp: [0, f],
      };
      const d = step[e.key];
      if (!d) return;
      e.preventDefault();
      controller.panByFraction(d[0], d[1]);
    };

    const onContextMenu = (e: MouseEvent) => e.preventDefault();
    // Focus is handled in pointerdown; also stops middle-button autoscroll from starting.
    const onMouseDown = (e: MouseEvent) => {
      if (!onCanvasUi(e)) e.preventDefault();
    };

    // Keep the cursor in sync with tool / space-pan changes.
    const unsubscribe = store.subscribe(() => {
      if (gesture.type === 'none') updateCursor(Boolean(store.get().hovered));
    });

    el.addEventListener('pointerdown', onPointerDown);
    el.addEventListener('pointermove', onPointerMove);
    el.addEventListener('pointerup', endGesture);
    el.addEventListener('pointercancel', endGesture);
    el.addEventListener('pointerleave', onPointerLeave);
    el.addEventListener('wheel', onWheel, { passive: false });
    el.addEventListener('gesturestart', onGestureStart);
    el.addEventListener('gesturechange', onGestureChange);
    el.addEventListener('dblclick', onDoubleClick);
    el.addEventListener('contextmenu', onContextMenu);
    el.addEventListener('mousedown', onMouseDown);
    el.addEventListener('keydown', onKeyDown);
    updateCursor();

    return () => {
      if (hoverFrame) cancelAnimationFrame(hoverFrame);
      unsubscribe();
      el.removeEventListener('pointerdown', onPointerDown);
      el.removeEventListener('pointermove', onPointerMove);
      el.removeEventListener('pointerup', endGesture);
      el.removeEventListener('pointercancel', endGesture);
      el.removeEventListener('pointerleave', onPointerLeave);
      el.removeEventListener('wheel', onWheel);
      el.removeEventListener('gesturestart', onGestureStart);
      el.removeEventListener('gesturechange', onGestureChange);
      el.removeEventListener('dblclick', onDoubleClick);
      el.removeEventListener('contextmenu', onContextMenu);
      el.removeEventListener('mousedown', onMouseDown);
      el.removeEventListener('keydown', onKeyDown);
      store.set({ draft: EMPTY_DRAFT, dragBox: null, hovered: null });
    };
  }, [containerRef, tooltipRef, services]);
}
