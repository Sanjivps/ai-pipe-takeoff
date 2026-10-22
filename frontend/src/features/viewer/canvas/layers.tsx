/**
 * Overlay layers drawn on top of the sheet image. All geometry is in sheet points.
 *
 * Performance notes (sheets can carry 5,000+ items):
 *  - each item's React element is cached per item object (`useElementCache`), so an edit
 *    creates one new element and React skips every unchanged one by identity;
 *  - items are grouped per system in memoized groups: toggling a system's visibility
 *    re-renders that group's `display` attribute only;
 *  - hover/selection live in their own small layers, so the big layers never re-render on
 *    pointer movement;
 *  - strokes use non-scaling-stroke and markers scale with --mk, so zooming re-renders nothing;
 *    --mk moves in zoom buckets, so most zooms don't restyle the markers either;
 *  - on big sheets the canvas passes only the items near the view (lib/cull.ts).
 */
import { memo, useId, useMemo, useRef, type CSSProperties, type ReactElement } from 'react';

import type { FittingOut, FixtureOut, PipeOut } from '@/api/types';
import { UNKNOWN_SYSTEM } from '@/lib/systems';

import { anyItemAnchor, svgPoints, type AnyItem, type ItemLookup } from '../lib/items';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';
import { pipeStrokeWidth } from './overlayModel';
import { FittingMarker } from './symbols';

type ColorOf = (system: string | null | undefined) => string;

const markerStyle = (x: number, y: number) =>
  ({ '--x': `${x}px`, '--y': `${y}px` }) as CSSProperties;

const systemKey = (system: string | null | undefined) => (system || UNKNOWN_SYSTEM).toUpperCase();

/**
 * Returns a function mapping an item to its React element, reusing the element while the
 * item object is unchanged (API data is immutable: an edit produces a new object).
 */
function useElementCache<T extends object>(
  render: (item: T) => ReactElement,
): (item: T) => ReactElement {
  const cache = useRef(new WeakMap<T, ReactElement>());
  const renderRef = useRef(render);
  renderRef.current = render;
  return useMemo(
    () => (item: T) => {
      let element = cache.current.get(item);
      if (!element) {
        element = renderRef.current(item);
        cache.current.set(item, element);
      }
      return element;
    },
    [],
  );
}

/** Items grouped by system code, UNKNOWN first so classified systems paint on top. */
function groupBySystem<T extends { system: string | null }>(items: readonly T[]): [string, T[]][] {
  const by = new Map<string, T[]>();
  for (const item of items) {
    const key = systemKey(item.system);
    const list = by.get(key);
    if (list) list.push(item);
    else by.set(key, [item]);
  }
  return [...by.entries()].sort(([a], [b]) =>
    a === UNKNOWN_SYSTEM ? -1 : b === UNKNOWN_SYSTEM ? 1 : 0,
  );
}

/** One system's items; re-renders only when its items, color or visibility change. */
const SystemGroup = memo(function SystemGroup({
  color,
  hidden,
  items,
}: {
  color: string;
  hidden: boolean;
  items: readonly ReactElement[];
}) {
  return (
    <g stroke={color} display={hidden ? 'none' : undefined}>
      {items}
    </g>
  );
});

// ------------------------------------------------------------------ pipes

const PipePath = memo(function PipePath({ pipe }: { pipe: PipeOut }) {
  const points = useMemo(() => svgPoints(pipe.points), [pipe.points]);
  return (
    <polyline
      className="sv-pipe"
      points={points}
      strokeWidth={pipeStrokeWidth(pipe.size_in)}
      data-existing={pipe.existing || undefined}
    />
  );
});

export const PipeLayer = memo(function PipeLayer({
  pipes,
  colorOf,
  hiddenSystems,
}: {
  pipes: readonly PipeOut[];
  colorOf: ColorOf;
  hiddenSystems: ReadonlySet<string>;
}) {
  const element = useElementCache<PipeOut>((pipe) => <PipePath key={pipe.id} pipe={pipe} />);
  const groups = useMemo(
    () => groupBySystem(pipes).map(([system, list]) => [system, list.map(element)] as const),
    [pipes, element],
  );
  return (
    <g data-layer="pipes">
      {groups.map(([system, items]) => (
        <SystemGroup
          key={system}
          color={colorOf(system)}
          hidden={hiddenSystems.has(system)}
          items={items}
        />
      ))}
    </g>
  );
});

// ------------------------------------------------------------------ fittings

export const FittingLayer = memo(function FittingLayer({
  fittings,
  colorOf,
  hiddenSystems,
}: {
  fittings: readonly FittingOut[];
  colorOf: ColorOf;
  hiddenSystems: ReadonlySet<string>;
}) {
  // The system color comes from the group's `stroke`, inherited by each marker.
  const element = useElementCache<FittingOut>((f) => (
    <FittingMarker key={f.id} x={f.x} y={f.y} type={f.type} existing={f.existing} />
  ));
  const groups = useMemo(
    () => groupBySystem(fittings).map(([system, list]) => [system, list.map(element)] as const),
    [fittings, element],
  );
  return (
    <g data-layer="fittings">
      {groups.map(([system, items]) => (
        <SystemGroup
          key={system}
          color={colorOf(system)}
          hidden={hiddenSystems.has(system)}
          items={items}
        />
      ))}
    </g>
  );
});

// ------------------------------------------------------------------ fixtures

const TAG_CHAR_W = 6.4;

const FixtureBox = memo(function FixtureBox({ fixture }: { fixture: FixtureOut }) {
  const [x0, y0, x1, y1] = fixture.bbox;
  const w = Math.max(x1 - x0, 0.5);
  const h = Math.max(y1 - y0, 0.5);
  const r = Math.min(w, h) * 0.18;
  const tag = fixture.tag?.trim();
  const tagW = tag ? tag.length * TAG_CHAR_W + 8 : 0;
  return (
    <g>
      <rect className="sv-fixture" x={x0} y={y0} width={w} height={h} rx={r} ry={r} />
      {tag ? (
        // Tag pill above the box's top-left corner, constant screen size.
        <g className="sv-marker sv-fixture-tag" style={markerStyle(x0, y0)}>
          <rect x={0} y={-16} width={tagW} height={14} rx={3} />
          <text x={4} y={-6}>
            {tag}
          </text>
        </g>
      ) : null}
    </g>
  );
});

export const FixtureLayer = memo(function FixtureLayer({
  fixtures,
}: {
  fixtures: readonly FixtureOut[];
}) {
  const element = useElementCache<FixtureOut>((f) => <FixtureBox key={f.id} fixture={f} />);
  const items = useMemo(() => fixtures.map(element), [fixtures, element]);
  return <g data-layer="fixtures">{items}</g>;
});

// ------------------------------------------------------------------ review flags

/** A diamond (4.5 px to each point, screen pixels): a shape no item on the drawing uses. */
const REVIEW_DIAMOND = 'M0 -4.5L4.5 0L0 4.5L-4.5 0Z';

/**
 * The needs-review mark: an amber diamond with a dark edge on a white halo, so it reads on
 * white paper and on brown or gold pipe alike. Set off to the top-right of the item's anchor
 * so it neither merges into a pipe's stroke nor hides a symbol.
 */
function ReviewDot({ entry }: { entry: AnyItem }) {
  let [x, y] = anyItemAnchor(entry);
  if (entry.kind === 'fixture') [x, y] = [entry.item.bbox[2], entry.item.bbox[1]];
  const offset = entry.kind === 'pipe' ? 5 : 7;
  return (
    <g className="sv-marker" style={markerStyle(x, y)}>
      <g transform={`translate(${offset} ${-offset})`}>
        <path className="sv-review-halo" d={REVIEW_DIAMOND} />
        <path className="sv-review" d={REVIEW_DIAMOND} />
      </g>
    </g>
  );
}

/** Amber diamonds on items that still need a human look. */
export const ReviewLayer = memo(function ReviewLayer({ entries }: { entries: readonly AnyItem[] }) {
  // Entries are rebuilt per change; cache dots on the underlying (immutable) item objects.
  const cache = useRef(new WeakMap<object, ReactElement>());
  const items = useMemo(
    () =>
      entries.map((entry) => {
        let element = cache.current.get(entry.item);
        if (!element) {
          element = <ReviewDot key={`${entry.kind}:${entry.item.id}`} entry={entry} />;
          cache.current.set(entry.item, element);
        }
        return element;
      }),
    [entries],
  );
  return (
    <g data-layer="review" pointerEvents="none">
      {items}
    </g>
  );
});

// ------------------------------------------------------------------ selection & hover

function Highlight({ entry, variant }: { entry: AnyItem; variant: 'selected' | 'hover' }) {
  switch (entry.kind) {
    case 'pipe': {
      const pts = svgPoints(entry.item.points);
      return (
        <g>
          <polyline
            className={variant === 'selected' ? 'sv-halo sv-halo-pipe' : 'sv-halo sv-hover-pipe'}
            points={pts}
          />
          {variant === 'selected'
            ? entry.item.points.map(([x, y], i) => (
                <g key={i} className="sv-marker" style={markerStyle(x, y)}>
                  <rect className="sv-vertex" x={-3} y={-3} width={6} height={6} />
                </g>
              ))
            : null}
        </g>
      );
    }
    case 'fitting':
      return (
        <g className="sv-marker" style={markerStyle(entry.item.x, entry.item.y)}>
          <circle
            r={variant === 'selected' ? 9 : 8}
            fill="none"
            stroke="rgb(var(--accent))"
            strokeWidth={2}
            strokeOpacity={variant === 'selected' ? 1 : 0.35}
          />
        </g>
      );
    case 'fixture': {
      const [x0, y0, x1, y1] = entry.item.bbox;
      return (
        <rect
          className="sv-halo-ring"
          x={x0}
          y={y0}
          width={x1 - x0}
          height={y1 - y0}
          rx={Math.min(x1 - x0, y1 - y0) * 0.18}
          strokeOpacity={variant === 'selected' ? 1 : 0.4}
          style={{ outline: 'none' }}
        />
      );
    }
  }
}

/**
 * A solid accent edge round each selected pipe (WCAG 1.4.11: the soft wash alone is under
 * 2:1 on white, hard to find on a dense sheet). The edge is a wider accent stroke with the
 * wash's width cut out of it by a mask, so the drawing still shows through round the pipe.
 */
function SelectionEdges({ pipes }: { pipes: readonly PipeOut[] }) {
  const { detail } = useViewerModel();
  const maskId = `sv-sel-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  if (pipes.length === 0) return null;
  const { width, height } = detail.sheet;
  // Room past the sheet edge for the stroke round a pipe drawn along it.
  const pad = Math.max(width, height) * 0.1;
  const region = { x: -pad, y: -pad, width: width + 2 * pad, height: height + 2 * pad };
  return (
    <>
      <mask id={maskId} maskUnits="userSpaceOnUse" {...region}>
        <rect {...region} fill="white" />
        {pipes.map((p) => (
          <polyline key={p.id} className="sv-halo-cut" points={svgPoints(p.points)} />
        ))}
      </mask>
      <g mask={`url(#${maskId})`}>
        {pipes.map((p) => (
          <polyline key={p.id} className="sv-halo sv-halo-edge" points={svgPoints(p.points)} />
        ))}
      </g>
    </>
  );
}

/** Halos under the selected items (rendered below the pipe layer). */
export const SelectionHaloLayer = memo(function SelectionHaloLayer({
  lookup,
}: {
  lookup: ItemLookup;
}) {
  const selection = useViewer((s) => s.selection);
  const entries = useMemo(
    () => [...selection].map((k) => lookup.get(k)).filter((e): e is AnyItem => Boolean(e)),
    [selection, lookup],
  );
  const pipes = useMemo(
    () => entries.flatMap((e) => (e.kind === 'pipe' ? [e.item] : [])),
    [entries],
  );
  // Very large selections: draw halos only (vertex handles would be thousands of nodes).
  const many = entries.length > 200;
  return (
    <g data-layer="selection" pointerEvents="none">
      <SelectionEdges pipes={pipes} />
      {entries.map((entry) =>
        many && entry.kind === 'pipe' ? (
          <polyline
            key={entry.item.id}
            className="sv-halo sv-halo-pipe"
            points={svgPoints(entry.item.points)}
          />
        ) : (
          <Highlight key={`${entry.kind}:${entry.item.id}`} entry={entry} variant="selected" />
        ),
      )}
    </g>
  );
});

export const HoverLayer = memo(function HoverLayer({ lookup }: { lookup: ItemLookup }) {
  const hovered = useViewer((s) => s.hovered);
  const selected = useViewer((s) => (hovered ? s.selection.has(hovered) : false));
  const entry = lookup.get(hovered);
  if (!entry || selected) return null;
  return (
    <g data-layer="hover" pointerEvents="none">
      <Highlight entry={entry} variant="hover" />
    </g>
  );
});
