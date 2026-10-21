/**
 * Amber trace under the items opened from a takeoff line or the activity log ("Show on
 * drawing"). Drawn below the selection halos so selecting one of them still reads clearly.
 */
import { memo, useMemo, type CSSProperties } from 'react';

import { svgPoints, type AnyItem, type ItemLookup } from '../lib/items';
import { useViewer } from '../state/store';

const markerStyle = (x: number, y: number) =>
  ({ '--x': `${x}px`, '--y': `${y}px` }) as CSSProperties;

export const HighlightLayer = memo(function HighlightLayer({ lookup }: { lookup: ItemLookup }) {
  const highlight = useViewer((s) => s.highlight);
  const entries = useMemo(
    () => [...highlight].map((k) => lookup.get(k)).filter((e): e is AnyItem => Boolean(e)),
    [highlight, lookup],
  );
  if (entries.length === 0) return null;
  return (
    <g data-layer="highlight" pointerEvents="none">
      {entries.map((entry) => {
        switch (entry.kind) {
          case 'pipe':
            return (
              <polyline
                key={entry.item.id}
                className="sv-trace sv-trace-pipe"
                points={svgPoints(entry.item.points)}
              />
            );
          case 'fitting':
            return (
              <g
                key={entry.item.id}
                className="sv-marker"
                style={markerStyle(entry.item.x, entry.item.y)}
              >
                <circle className="sv-trace-dot" r={13} />
              </g>
            );
          case 'fixture': {
            const [x0, y0, x1, y1] = entry.item.bbox;
            const pad = Math.max(2, Math.min(x1 - x0, y1 - y0) * 0.15);
            return (
              <rect
                key={entry.item.id}
                className="sv-trace sv-trace-box"
                x={x0 - pad}
                y={y0 - pad}
                width={x1 - x0 + pad * 2}
                height={y1 - y0 + pad * 2}
                rx={pad}
              />
            );
          }
        }
      })}
    </g>
  );
});
