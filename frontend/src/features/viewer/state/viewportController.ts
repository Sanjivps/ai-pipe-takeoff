/**
 * Owns the canvas viewport and applies it to the `<svg>` imperatively.
 *
 * Pan/zoom happen dozens of times per second; going through React state would re-render the
 * overlay each frame. Instead the controller keeps the viewport in a field and, once per
 * animation frame, writes the SVG `viewBox` plus a `--mk` CSS variable (1 / scale) that
 * constant-screen-size markers use. Components that show the zoom level subscribe.
 */
import type { BBox, Point } from '@/api/types';

import {
  clampPan,
  fitRect,
  fitSheet,
  frameRect,
  IDENTITY,
  lerpViewport,
  panBy,
  scaleLimits,
  screenToSheet,
  viewBoxFor,
  viewportsEqual,
  zoomAt,
  type Size,
  type Viewport,
} from '../lib/viewport';

/** Below this zoom (px per pt) small labels are hidden to keep the drawing readable. */
export const LABEL_MIN_SCALE = 0.55;
/** Markers are full size from this zoom up, and shrink to MARKER_MIN_SHRINK below it. */
const MARKER_FULL_SCALE = 0.9;
const MARKER_MIN_SHRINK = 0.6;
/** Re-render the SVG at the exact zoom once the view has been still this long. */
const COMMIT_IDLE_MS = 140;
/**
 * Marker scale buckets per doubling of zoom. Changing --mk restyles every marker, so it moves
 * in steps of 2^(1/4) (markers stay within about ±9% of their nominal screen size) and most
 * commits leave it alone.
 */
const MK_STEPS_PER_OCTAVE = 4;

/** The --mk value for a zoom: 1 / scale, quantized, with the far-zoom shrink. */
export function markerScale(scale: number): number {
  const q = 2 ** (Math.round(Math.log2(scale) * MK_STEPS_PER_OCTAVE) / MK_STEPS_PER_OCTAVE);
  // Markers keep a constant screen size, shrinking a little when zoomed far out so dense
  // sheets stay readable.
  const shrink = Math.min(1, Math.max(MARKER_MIN_SHRINK, q / MARKER_FULL_SCALE));
  return shrink / q;
}

const prefersReducedMotion = (): boolean => {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
};

export class ViewportController {
  private v: Viewport = IDENTITY;
  private size: Size = { width: 0, height: 0 };
  private sheet: Size = { width: 1, height: 1 };
  private origin: Point = [0, 0];
  private svg: SVGSVGElement | null = null;
  private rafId = 0;
  /** Viewport last written to the SVG viewBox (see `apply`). */
  private committed: Viewport | null = null;
  private committedSize: Size = { width: 0, height: 0 };
  private commitTimer = 0;
  private animation = 0;
  private animationTarget: Viewport | null = null;
  private fitted = false;
  private mk = '';
  private readonly listeners = new Set<() => void>();
  private readonly commitListeners = new Set<() => void>();

  get viewport(): Viewport {
    return this.v;
  }

  get containerSize(): Size {
    return this.size;
  }

  get sheetSize(): Size {
    return this.sheet;
  }

  /**
   * The committed --mk marker scale (screen px → sheet units for constant-size markers), 1
   * before the first commit. Changes only when its bucket does; read it on commit.
   */
  get committedMarkerScale(): number {
    return this.mk ? Number(this.mk) : 1;
  }

  /** True once the container has a real size and the first fit happened. */
  get ready(): boolean {
    return this.fitted;
  }

  attach(svg: SVGSVGElement | null): void {
    this.svg = svg;
    this.committed = null;
    this.mk = '';
    if (svg) this.apply();
  }

  /** Sheet changed: fit it once the container is measured. */
  setSheet(size: Size): void {
    if (size.width === this.sheet.width && size.height === this.sheet.height && this.fitted) return;
    this.sheet = { width: Math.max(size.width, 1), height: Math.max(size.height, 1) };
    this.fitted = false;
    if (this.size.width > 0 && this.size.height > 0) this.fit(false);
  }

  /** The canvas element was measured (initially or after a resize). */
  setContainer(rect: { left: number; top: number; width: number; height: number }): void {
    const prev = this.size;
    this.origin = [rect.left, rect.top];
    this.size = { width: rect.width, height: rect.height };
    if (rect.width <= 0 || rect.height <= 0) return;
    if (!this.fitted) {
      this.fit(false);
      return;
    }
    // Same size (a re-measure, or the canvas only moved): nothing to re-center, and a running
    // camera move (e.g. framing the first item to review) must keep going.
    if (prev.width === rect.width && prev.height === rect.height) return;
    // Keep the sheet point at the center fixed while the panel layout changes.
    if (prev.width > 0 && prev.height > 0) {
      const recenter = (v: Viewport): Viewport => {
        const center = screenToSheet(v, [prev.width / 2, prev.height / 2]);
        return {
          scale: v.scale,
          tx: rect.width / 2 - center[0] * v.scale,
          ty: rect.height / 2 - center[1] * v.scale,
        };
      };
      const target = this.animationTarget;
      if (target) {
        // Mid-move: carry on toward the same spot in the resized canvas.
        this.setInternal(recenter(this.v), true);
        this.animateTo(recenter(target), 160);
      } else {
        this.set(recenter(this.v));
      }
    } else {
      this.schedule();
    }
  }

  /** Client (event) coordinates -> canvas-relative screen coordinates. */
  toLocal(clientX: number, clientY: number): Point {
    return [clientX - this.origin[0], clientY - this.origin[1]];
  }

  /** Client (event) coordinates -> sheet points. */
  clientToSheet(clientX: number, clientY: number): Point {
    return screenToSheet(this.v, this.toLocal(clientX, clientY));
  }

  /** Screen pixels -> sheet points at the current zoom. */
  pxToPts(px: number): number {
    return px / this.v.scale;
  }

  fitScale(): number {
    return fitSheet(this.sheet, this.size).scale;
  }

  set(next: Viewport, { clamp = true }: { clamp?: boolean } = {}): void {
    this.cancelAnimation();
    this.setInternal(next, clamp);
  }

  zoomAt(factor: number, local: Point): void {
    this.set(zoomAt(this.v, factor, local, scaleLimits(this.fitScale())));
  }

  /** Zoom around the container center (buttons, +/- keys). */
  zoomBy(factor: number, animate = true): void {
    // Rapid clicks compound from where the running animation is heading.
    const target = zoomAt(
      this.animationTarget ?? this.v,
      factor,
      [this.size.width / 2, this.size.height / 2],
      scaleLimits(this.fitScale()),
    );
    if (animate) this.animateTo(target, 140);
    else this.set(target);
  }

  panBy(dx: number, dy: number): void {
    this.set(panBy(this.v, dx, dy));
  }

  /** Pan by a fraction of the container size (arrow keys); immediate, no animation. */
  panByFraction(fx: number, fy: number): void {
    this.cancelAnimation();
    this.panBy(fx * this.size.width, fy * this.size.height);
  }

  fit(animate = true): void {
    if (this.size.width <= 0 || this.size.height <= 0) return;
    const target = fitSheet(this.sheet, this.size);
    this.fitted = true;
    if (animate) this.animateTo(target, 200);
    else this.set(target);
  }

  /** Bring `rect` (sheet points) into view, zooming for context but not jarringly. */
  frame(
    rect: BBox,
    { minScale, animate = true }: { minScale?: number; animate?: boolean } = {},
  ): void {
    if (this.size.width <= 0) return;
    const fit = this.fitScale();
    const target = frameRect(this.v, rect, this.size, {
      padding: Math.min(160, Math.min(this.size.width, this.size.height) / 4),
      maxScale: Math.max(fit * 6, 2.5),
      minScale: minScale ?? Math.max(fit * 2.5, 1),
    });
    if (animate) this.animateTo(target, 220);
    else this.set(target);
  }

  /** Fit an arbitrary rect exactly (zoom to selection). */
  fitRect(rect: BBox, animate = true): void {
    if (this.size.width <= 0) return;
    const target = fitRect(rect, this.size, 48, Math.max(this.fitScale() * 8, 3));
    if (animate) this.animateTo(target, 220);
    else this.set(target);
  }

  animateTo(target: Viewport, durationMs = 200): void {
    this.cancelAnimation();
    if (prefersReducedMotion() || durationMs <= 0 || viewportsEqual(this.v, target)) {
      this.setInternal(target, true);
      return;
    }
    const from = this.v;
    const start = performance.now();
    this.animationTarget = target;
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / durationMs);
      // easeOutCubic
      const k = 1 - (1 - t) ** 3;
      this.setInternal(lerpViewport(from, target, k, this.size), false);
      if (t < 1) this.animation = requestAnimationFrame(step);
      else {
        this.animation = 0;
        this.animationTarget = null;
      }
    };
    this.animation = requestAnimationFrame(step);
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  /** Sheet rect (x0, y0, x1, y1) of the viewBox last written to the SVG, or null before one. */
  get committedRect(): BBox | null {
    const c = this.committed;
    if (!c) return null;
    const [x, y, w, h] = viewBoxFor(c, this.committedSize);
    return [x, y, x + w, y + h];
  }

  /** Called after each viewBox commit (the overlay culls to `committedRect`). */
  subscribeCommit(listener: () => void): () => void {
    this.commitListeners.add(listener);
    return () => this.commitListeners.delete(listener);
  }

  dispose(): void {
    this.cancelAnimation();
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.rafId = 0;
    window.clearTimeout(this.commitTimer);
    this.listeners.clear();
    this.commitListeners.clear();
    this.svg = null;
  }

  private setInternal(next: Viewport, clamp: boolean): void {
    const v = clamp ? clampPan(next, this.sheet, this.size) : next;
    if (viewportsEqual(v, this.v)) return;
    this.v = v;
    this.schedule();
  }

  private cancelAnimation(): void {
    if (this.animation) cancelAnimationFrame(this.animation);
    this.animation = 0;
    this.animationTarget = null;
  }

  private schedule(): void {
    if (this.rafId) return;
    this.rafId = requestAnimationFrame(() => {
      this.rafId = 0;
      this.apply();
      for (const listener of this.listeners) listener();
    });
  }

  /**
   * Show the current viewport. While the view is moving, the last committed SVG is moved and
   * scaled with a composited CSS transform (no SVG re-layout, smooth even with thousands of
   * items); once it settles for COMMIT_IDLE_MS the exact viewBox is written ("commit") so
   * strokes and markers are re-rendered crisply at the new zoom.
   */
  private apply(): void {
    const svg = this.svg;
    if (!svg || this.size.width <= 0) return;
    const c = this.committed;
    const sameSize =
      c !== null &&
      this.committedSize.width === this.size.width &&
      this.committedSize.height === this.size.height;
    const k = c ? this.v.scale / c.scale : 1;
    // Big zoom jumps (e.g. Fit) or a resized canvas: commit right away.
    if (!c || !sameSize || k > 4 || k < 0.25) {
      this.commit();
      return;
    }
    if (viewportsEqual(this.v, c)) {
      svg.style.transform = '';
    } else {
      const dx = this.v.tx - k * c.tx;
      const dy = this.v.ty - k * c.ty;
      svg.style.transform = `translate(${dx}px, ${dy}px) scale(${k})`;
    }
    window.clearTimeout(this.commitTimer);
    this.commitTimer = window.setTimeout(() => this.commit(), COMMIT_IDLE_MS);
  }

  /** Write the exact viewBox and marker scale for the current viewport. */
  private commit(): void {
    window.clearTimeout(this.commitTimer);
    this.commitTimer = 0;
    const svg = this.svg;
    if (!svg || this.size.width <= 0) return;
    const [x, y, w, h] = viewBoxFor(this.v, this.size);
    svg.setAttribute('viewBox', `${x} ${y} ${w} ${h}`);
    svg.style.transform = '';
    // Only touch --mk when its bucket changed: it restyles every marker (costly on big sheets).
    const mk = String(markerScale(this.v.scale));
    if (mk !== this.mk) {
      svg.style.setProperty('--mk', mk);
      this.mk = mk;
    }
    const zoom = this.v.scale < LABEL_MIN_SCALE ? 'far' : 'near';
    if (svg.dataset.zoom !== zoom) svg.dataset.zoom = zoom;
    this.committed = this.v;
    this.committedSize = this.size;
    for (const listener of this.commitListeners) listener();
  }
}
