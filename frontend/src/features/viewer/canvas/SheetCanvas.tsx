/**
 * The drawing canvas: the rendered sheet image with the takeoff overlay on top, in an SVG
 * whose user space is display-space PDF points (the API's coordinate system). Pan/zoom are
 * applied by the ViewportController (viewBox), input by `useCanvasInput`.
 */
import { ImageOff } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { resolveApiUrl } from '@/api/client';
import type { SheetOut } from '@/api/types';
import { Spinner } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { DraftLayer } from './DraftLayer';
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
  const { detail, lookup, visible } = model;
  const flagged = useMemo(
    () => flaggedEntries(detail.pipes, detail.fittings, detail.fixtures, visible),
    [detail.pipes, detail.fittings, detail.fixtures, visible],
  );

  return (
    <div
      ref={containerRef}
      tabIndex={-1}
      aria-label={`Drawing ${sheet.sheet_number ?? ''}`.trim()}
      className="relative h-full w-full touch-none select-none overflow-hidden bg-line outline-none"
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
          fill="#FFFFFF"
          stroke="#CBD5E1"
          strokeWidth={1}
          className="sv-ns"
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
        <SelectionHaloLayer lookup={lookup} />
        <HoverLayer lookup={lookup} />
        {hiddenKinds.has('fixture') ? null : <FixtureLayer fixtures={detail.fixtures} />}
        {hiddenKinds.has('pipe') ? null : (
          <PipeLayer pipes={detail.pipes} colorOf={colorOf} hiddenSystems={hiddenSystems} />
        )}
        {hiddenKinds.has('fitting') ? null : (
          <FittingLayer
            fittings={detail.fittings}
            colorOf={colorOf}
            hiddenSystems={hiddenSystems}
          />
        )}
        <ReviewLayer entries={flagged} />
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
