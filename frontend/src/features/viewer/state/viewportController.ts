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
  private animation = 0;
  private fitted = false;
  private readonly listeners = new Set<() => void>();

  get viewport(): Viewport {
    return this.v;
  }

  get containerSize(): Size {
    return this.size;
  }

  get sheetSize(): Size {
    return this.sheet;
  }

  /** True once the container has a real size and the first fit happened. */
  get ready(): boolean {
    return this.fitted;
  }

  attach(svg: SVGSVGElement | null): void {
    this.svg = svg;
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
    // Keep the sheet point at the center fixed while the panel layout changes.
    if (prev.width > 0 && prev.height > 0) {
      const center = screenToSheet(this.v, [prev.width / 2, prev.height / 2]);
      this.set({
        scale: this.v.scale,
        tx: rect.width / 2 - center[0] * this.v.scale,
        ty: rect.height / 2 - center[1] * this.v.scale,
      });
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
    const target = zoomAt(
      this.v,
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
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / durationMs);
      // easeOutCubic
      const k = 1 - (1 - t) ** 3;
      this.setInternal(lerpViewport(from, target, k, this.size), false);
      if (t < 1) this.animation = requestAnimationFrame(step);
      else this.animation = 0;
    };
    this.animation = requestAnimationFrame(step);
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  dispose(): void {
    this.cancelAnimation();
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.rafId = 0;
    this.listeners.clear();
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
  }

  private schedule(): void {
    if (this.rafId) return;
    this.rafId = requestAnimationFrame(() => {
      this.rafId = 0;
      this.apply();
      for (const listener of this.listeners) listener();
    });
  }

  private apply(): void {
    const svg = this.svg;
    if (!svg || this.size.width <= 0) return;
    const [x, y, w, h] = viewBoxFor(this.v, this.size);
    svg.setAttribute('viewBox', `${x} ${y} ${w} ${h}`);
    svg.style.setProperty('--mk', String(1 / this.v.scale));
    svg.dataset.zoom = this.v.scale < LABEL_MIN_SCALE ? 'far' : 'near';
  }
}
