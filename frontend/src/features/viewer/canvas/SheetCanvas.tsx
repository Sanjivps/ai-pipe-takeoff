/**
 * The drawing canvas: the rendered sheet image with the takeoff overlay on top, in an SVG
 * whose user space is display-space PDF points (the API's coordinate system). Pan/zoom are
 * applied by the ViewportController (viewBox), input by `useCanvasInput`.
 */
import { ImageOff } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { resolveApiUrl } from '@/api/client';
import type { BBox, SheetOut } from '@/api/types';
import { Spinner } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { CULL_MIN_ITEMS, cullList, itemsInView, nextCullBox } from '../lib/cull';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { CloseUpImage } from './CloseUpImage';
import { DraftLayer } from './DraftLayer';
import { HighlightLayer } from './HighlightLayer';
import { NoteMarkerLayer } from '../notes/NoteMarkerLayer';
import { RiserLabelLayer } from '../risers/RiserLabelLayer';
import { HoverTooltip } from './HoverTooltip';
import {
  FittingLayer,
  FixtureLayer,
  HoverLayer,
  PipeLayer,
  ReviewLayer,
  SelectionHaloLayer,
} from './layers';
import { flaggedEntries } from './overlayModel';
import { FittingSymbolDefs } from './symbols';
import { useCanvasInput } from './useCanvasInput';
import { ZoomControls } from './ZoomControls';
import './canvas.css';

type ImageState = 'loading' | 'loaded' | 'error';

/**
 * The sheet rect the overlay renders (see lib/cull), or null for everything. Changes only
 * when a committed view leaves the current box, so most pans and zooms don't re-render.
 */
function useCullBox(
  controller: ReturnType<typeof useViewerServices>['controller'],
  sheet: { width: number; height: number },
  enabled: boolean,
): BBox | null {
  const [box, setBox] = useState<BBox | null>(null);
  const { width, height } = sheet;
  useEffect(() => {
    if (!enabled) {
      setBox(null);
      return;
    }
    const update = () => {
      const visible = controller.committedRect;
      if (!visible) return;
      setBox((current) => nextCullBox(current, visible, { width, height }));
    };
    update();
    return controller.subscribeCommit(update);
  }, [controller, enabled, width, height]);
  return enabled ? box : null;
}

export function SheetCanvas({ sheet }: { sheet: SheetOut }) {
  const services = useViewerServices();
  const model = useViewerModel();
  const { controller } = services;
  const vocab = useVocabulary();
  const containerRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(controller.ready);
  const [image, setImage] = useState<{ src: string; state: ImageState }>({
    src: '',
    state: 'loading',
  });

  const imageOpacity = useViewer((s) => s.imageOpacity);
  const hiddenSystems = useViewer((s) => s.hiddenSystems);
  const hiddenKinds = useViewer((s) => s.hiddenKinds);

  // ---------------------------------------------------------------- viewport wiring

  useLayoutEffect(() => {
    controller.attach(svgRef.current);
    return () => controller.attach(null);
  }, [controller]);

  useLayoutEffect(() => {
    controller.setSheet({ width: sheet.width, height: sheet.height });
  }, [controller, sheet.id, sheet.width, sheet.height]);

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const measure = () => controller.setContainer(el.getBoundingClientRect());
    measure();
    // ResizeObserver catches panel changes (table collapse, inspector); window resize is the
    // fallback where it's unavailable.
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(el);
    window.addEventListener('resize', measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [controller]);

  useEffect(() => {
    setReady(controller.ready);
    return controller.subscribe(() => setReady(controller.ready));
  }, [controller]);

  // ---------------------------------------------------------------- input

  const fixtureTag = useCallback(
    (type: string) => vocab.fixtureTypes.find((f) => f.code === type)?.tags[0] ?? null,
    [vocab],
  );
  useCanvasInput({ containerRef, tooltipRef, services, model, fixtureTag });

  // ---------------------------------------------------------------- data

  const src = resolveApiUrl(sheet.image_url);
  const imageState = image.src === src ? image.state : 'loading';
  const colorOf = vocab.systemColor;
  const { detail, lookup, visible, hitIndex, countsForReview } = model;
  const cullBox = useCullBox(controller, sheet, hitIndex.count >= CULL_MIN_ITEMS);
  const inView = useMemo(
    () => (cullBox ? itemsInView(hitIndex, cullBox) : null),
    [cullBox, hitIndex],
  );
  const pipes = useMemo(() => cullList(detail.pipes, inView), [detail.pipes, inView]);
  const fittings = useMemo(() => cullList(detail.fittings, inView), [detail.fittings, inView]);
  const fixtures = useMemo(() => cullList(detail.fixtures, inView), [detail.fixtures, inView]);
  const flagged = useMemo(
    () => flaggedEntries(pipes, fittings, fixtures, visible, countsForReview),
    [pipes, fittings, fixtures, visible, countsForReview],
  );

  return (
    <div
      ref={containerRef}
      // A Tab stop: arrow keys pan, + / - zoom, 0 fits (useCanvasInput, viewer hotkeys).
      tabIndex={0}
      // The focus point the viewer falls back to (lib/focus.ts).
      data-viewer-drawing=""
      role="group"
      aria-roledescription="drawing"
      aria-label={`${sheet.sheet_number ? `Drawing ${sheet.sheet_number}` : 'Drawing'}. Arrow keys pan, plus and minus zoom.`}
      aria-keyshortcuts="ArrowUp ArrowDown ArrowLeft ArrowRight + - 0"
      className="relative h-full w-full touch-none select-none overflow-hidden bg-line outline-none after:pointer-events-none after:absolute after:inset-0 after:z-20 focus-visible:after:shadow-[inset_0_0_0_2px_rgb(var(--ring))]"
    >
      <svg
        ref={svgRef}
        className="sv-canvas absolute inset-0 h-full w-full"
        preserveAspectRatio="xMinYMin meet"
        // transform-origin/will-change: pan & zoom move this layer on the compositor (see
        // ViewportController.apply).
        style={{ opacity: ready ? 1 : 0, transformOrigin: '0 0', willChange: 'transform' }}
        role="img"
        aria-label="Sheet with takeoff overlay"
      >
        <defs>
          <FittingSymbolDefs />
        </defs>
        {/* Paper. */}
        <rect
          x={0}
          y={0}
          width={sheet.width}
          height={sheet.height}
          strokeWidth={1}
          className="sv-ns fill-surface stroke-line-strong"
        />
        <image
          key={src}
          href={src}
          x={0}
          y={0}
          width={sheet.width}
          height={sheet.height}
          preserveAspectRatio="none"
          opacity={imageOpacity}
          onLoad={() => setImage({ src, state: 'loaded' })}
          onError={() => setImage({ src, state: 'error' })}
        />
        {/* Zoomed in past the image's resolution: the visible part drawn sharp. */}
        {imageState === 'error' ? null : <CloseUpImage sheet={sheet} opacity={imageOpacity} />}
        <HighlightLayer lookup={lookup} />
        <SelectionHaloLayer lookup={lookup} />
        <HoverLayer lookup={lookup} />
        {hiddenKinds.has('fixture') ? null : <FixtureLayer fixtures={fixtures} />}
        {hiddenKinds.has('pipe') ? null : (
          <PipeLayer pipes={pipes} colorOf={colorOf} hiddenSystems={hiddenSystems} />
        )}
        {hiddenKinds.has('fitting') ? null : (
          <FittingLayer fittings={fittings} colorOf={colorOf} hiddenSystems={hiddenSystems} />
        )}
        {hiddenKinds.has('fitting') ? null : (
          <RiserLabelLayer projectId={services.projectId} fittings={fittings} />
        )}
        <ReviewLayer entries={flagged} />
        <NoteMarkerLayer sheetId={sheet.id} />
        <DraftLayer sheet={sheet} />
      </svg>

      <HoverTooltip ref={tooltipRef} />

      {imageState === 'loading' && ready ? (
        <div className="pointer-events-none absolute left-4 top-4 flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-ink-muted shadow-popover">
          <Spinner size="xs" />
          Loading drawing…
        </div>
      ) : null}
      {imageState === 'error' ? (
        <div className="pointer-events-none absolute left-4 top-4 flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-ink-muted shadow-popover">
          <ImageOff className="size-4 text-warning" aria-hidden="true" />
          The sheet image couldn’t load. Items are still shown and editable.
        </div>
      ) : null}
      {!ready ? (
        <div className="absolute inset-0 flex items-center justify-center">
          <Spinner size="md" label="Preparing the drawing" />
        </div>
      ) : null}

      <ZoomControls />
    </div>
  );
}
