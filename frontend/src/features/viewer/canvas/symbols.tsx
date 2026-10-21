/**
 * Fitting marker shapes, drawn around (0, 0) in screen pixels (scaled by --mk at use sites).
 * Each fitting type gets a distinct silhouette so a 90° elbow, a tee and a valve read
 * differently at a glance; the system color goes on the stroke.
 */
import { memo, type CSSProperties, type ReactNode } from 'react';

const R = 4.5;

const SHAPES: Record<string, ReactNode> = {
  elbow_90: <circle r={R} />,
  elbow_45: (
    <>
      <circle r={R} />
      <path d={`M ${-R * 0.55} ${R * 0.55} L ${R * 0.55} ${-R * 0.55}`} fill="none" />
    </>
  ),
  elbow_other: <circle r={R * 0.8} />,
  tee: <rect x={-R} y={-R} width={R * 2} height={R * 2} rx={1} />,
  wye: <path d={`M 0 ${-R - 1} L ${R + 1} ${R} L ${-R - 1} ${R} Z`} />,
  cross: (
    <>
      <rect x={-R} y={-R} width={R * 2} height={R * 2} rx={1} />
      <path d={`M 0 ${-R} V ${R} M ${-R} 0 H ${R}`} fill="none" />
    </>
  ),
  reducer: <path d={`M ${-R} ${-R} L ${R} ${-R * 0.45} L ${R} ${R * 0.45} L ${-R} ${R} Z`} />,
  cap: <rect x={-R * 0.45} y={-R} width={R * 0.9} height={R * 2} rx={1} />,
  coupling: <rect x={-R} y={-R * 0.5} width={R * 2} height={R} rx={1} />,
  valve: <path d={`M ${-R - 1} ${-R} L ${R + 1} ${R} L ${R + 1} ${-R} L ${-R - 1} ${R} Z`} />,
  transition: <path d={`M 0 ${-R - 1} L ${R + 1} 0 L 0 ${R + 1} L ${-R - 1} 0 Z`} />,
};

const FALLBACK: ReactNode = <circle r={R * 0.7} />;

/** The `<symbol>` definitions; render once inside the canvas `<defs>`. */
export function FittingSymbolDefs() {
  return (
    <>
      {Object.entries(SHAPES).map(([type, shape]) => (
        <symbol key={type} id={`sv-fit-${type}`} overflow="visible">
          {shape}
        </symbol>
      ))}
      <symbol id="sv-fit-other" overflow="visible">
        {FALLBACK}
      </symbol>
    </>
  );
}

const symbolId = (type: string): string => (type in SHAPES ? `sv-fit-${type}` : 'sv-fit-other');

/**
 * One fitting marker on the canvas (constant screen size via the .sv-marker transform). The
 * stroke color is inherited from the enclosing system group.
 */
export const FittingMarker = memo(function FittingMarker({
  x,
  y,
  type,
  existing = false,
}: {
  x: number;
  y: number;
  type: string;
  existing?: boolean;
}) {
  return (
    <use
      href={`#${symbolId(type)}`}
      className="sv-marker sv-fitting"
      data-existing={existing || undefined}
      style={{ '--x': `${x}px`, '--y': `${y}px` } as CSSProperties}
    />
  );
});

/** Small standalone SVG of a fitting marker, for menus and legends. */
export function FittingGlyph({
  type,
  color = '#334155',
  size = 16,
}: {
  type: string;
  color?: string;
  size?: number;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="-8 -8 16 16"
      aria-hidden="true"
      className="shrink-0"
      style={{ overflow: 'visible' }}
    >
      <g fill="#ffffff" stroke={color} strokeWidth={1.5} strokeLinejoin="round">
        {SHAPES[type] ?? FALLBACK}
      </g>
    </svg>
  );
}
