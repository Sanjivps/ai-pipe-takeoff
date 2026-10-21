/**
 * Overlay layers drawn on top of the sheet image. All geometry is in sheet points.
 *
 * Performance notes (sheets can carry 5,000+ items):
 *  - every layer and every item component is memoized; an edit re-renders one element;
 *  - hover/selection live in their own small layers, so the big layers never re-render on
 *    pointer movement;
 *  - strokes use non-scaling-stroke and markers scale with --mk, so zooming re-renders nothing.
 */
import { memo, useMemo, type CSSProperties } from 'react';

import type { FittingOut, FixtureOut, PipeOut } from '@/api/types';

import { anyItemAnchor, svgPoints, type AnyItem, type ItemLookup } from '../lib/items';
import { useViewer } from '../state/store';
import { pipeStrokeWidth } from './overlayModel';
import { FittingMarker } from './symbols';

type ColorOf = (system: string | null | undefined) => string;

const markerStyle = (x: number, y: number) =>
  ({ '--x': `${x}px`, '--y': `${y}px` }) as CSSProperties;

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
  // Group by system: one <g> per system carries the color and the visibility toggle.
  const groups = useMemo(() => {
    const by = new Map<string, PipeOut[]>();
    for (const pipe of pipes) {
      const key = (pipe.system || 'UNKNOWN').toUpperCase();
      const list = by.get(key);
      if (list) list.push(pipe);
      else by.set(key, [pipe]);
    }
    // UNKNOWN first so classified systems paint on top of grey candidates.
    return [...by.entries()].sort(([a], [b]) => (a === 'UNKNOWN' ? -1 : b === 'UNKNOWN' ? 1 : 0));
  }, [pipes]);

  return (
    <g data-layer="pipes">
      {groups.map(([system, list]) => (
        <g
          key={system}
          stroke={colorOf(system)}
          display={hiddenSystems.has(system) ? 'none' : undefined}
        >
          {list.map((pipe) => (
            <PipePath key={pipe.id} pipe={pipe} />
          ))}
        </g>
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
  return (
    <g data-layer="fittings">
      {fittings.map((f) =>
        hiddenSystems.has((f.system || 'UNKNOWN').toUpperCase()) ? null : (
          <FittingMarker key={f.id} x={f.x} y={f.y} type={f.type} color={colorOf(f.system)} />
        ),
      )}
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
  return (
    <g data-layer="fixtures">
      {fixtures.map((f) => (
        <FixtureBox key={f.id} fixture={f} />
      ))}
    </g>
  );
});

// ------------------------------------------------------------------ review flags

/** Amber dots on items that still need a human look. */
export const ReviewLayer = memo(function ReviewLayer({ entries }: { entries: readonly AnyItem[] }) {
  return (
    <g data-layer="review" pointerEvents="none">
      {entries.map((entry) => {
        let [x, y] = anyItemAnchor(entry);
        if (entry.kind === 'fixture') [x, y] = [entry.item.bbox[2], entry.item.bbox[1]];
        return (
          <g key={`${entry.kind}:${entry.item.id}`} className="sv-marker" style={markerStyle(x, y)}>
            <circle
              className="sv-review"
              r={3.5}
              cx={entry.kind === 'pipe' ? 0 : 6}
              cy={entry.kind === 'pipe' ? 0 : -6}
            />
          </g>
        );
      })}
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
            stroke="#1F4BB5"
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
  // Very large selections: draw halos only (vertex handles would be thousands of nodes).
  const many = entries.length > 200;
  return (
    <g data-layer="selection" pointerEvents="none">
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
