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
  // In-line components (app.pipeline.components): drawing-like glyphs, system color stroke.
  gate_valve: <path d={`M ${-R - 1} ${-R} L ${R + 1} ${R} L ${R + 1} ${-R} L ${-R - 1} ${R} Z`} />,
  ball_valve: (
    <>
      <path d={`M ${-R - 1} ${-R} L ${R + 1} ${R} L ${R + 1} ${-R} L ${-R - 1} ${R} Z`} />
      <circle r={0.9} strokeWidth={2.2} />
    </>
  ),
  check_valve: (
    <>
      <path d={`M ${-R - 1} ${-R} L ${R + 1} ${R} L ${R + 1} ${-R} L ${-R - 1} ${R} Z`} />
      <path d={`M ${-R - 2} ${R + 1.5} L ${R + 2} ${-R - 1.5}`} fill="none" />
    </>
  ),
  balancing_valve: (
    <>
      <path d={`M ${-R - 1} ${-R} L ${R + 1} ${R} L ${R + 1} ${-R} L ${-R - 1} ${R} Z`} />
      <circle r={1.6} />
      <path
        d={`M ${-R - 1} ${R + 2} L ${R + 2} ${-R - 2} M ${R - 0.5} ${-R - 2} H ${R + 2} V ${-R + 0.5}`}
        fill="none"
      />
    </>
  ),
  butterfly_valve: (
    <>
      <path d={`M ${-R} ${-R} V ${R} M ${R} ${-R} V ${R}`} fill="none" />
      <ellipse rx={R * 0.75} ry={R * 0.35} transform="rotate(-45)" />
    </>
  ),
  union: <path d={`M -1.6 ${-R} V ${R} M 1.6 ${-R} V ${R}`} fill="none" />,
  strainer: (
    <path
      d={`M ${-R} -2.5 V 2.5 M ${R} -2.5 V 2.5 M -1.5 0 L 2.5 4 M 0.5 5.6 L 4.1 2`}
      fill="none"
    />
  ),
  pt_port: (
    <>
      <path d={`M 0 0 V -3`} fill="none" />
      <circle cy={-5.2} r={2.2} />
      <path d={`M -2.2 -5.2 H 2.2 M 0 -7.4 V -3`} fill="none" />
    </>
  ),
  riser: (
    <>
      <circle r={R} />
      <path d={`M 0 2.6 V -2.6 M -2 -0.6 L 0 -2.6 L 2 -0.6`} fill="none" />
    </>
  ),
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
  color = 'rgb(var(--ink-muted))',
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
      <g
        className="fill-surface"
        style={{ stroke: color }}
        strokeWidth={1.5}
        strokeLinejoin="round"
      >
        {SHAPES[type] ?? FALLBACK}
      </g>
    </svg>
  );
}
