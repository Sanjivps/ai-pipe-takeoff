/**
 * Live feedback for the drawing tools: the polyline being drawn with its rubber band, the
 * snap indicator, a length readout at the cursor, and the marquee / example box.
 * Subscribes only to the draft slice of the store, so it is the only thing that re-renders
 * while the cursor moves.
 */
import { memo, type CSSProperties } from 'react';

import type { Point, SheetOut } from '@/api/types';
import { distance, polylineLength } from '@/lib/geometry';

import { svgPoints } from '../lib/items';
import { formatLengthFtIn, scaleAt } from '../lib/measure';
import { useViewer } from '../state/store';

const CHAR_W = 6.4;
const PAD_X = 8;
const GAP = 8;

/** Length readout next to the cursor: the main figure, then an optional muted note. */
function Label({
  at,
  text,
  note,
  offset = [14, -14],
}: {
  at: Point;
  text: string;
  note?: string;
  offset?: Point;
}) {
  const w = (text.length + (note ? note.length : 0)) * CHAR_W + PAD_X * 2 + (note ? GAP : 0);
  return (
    <g
      className="sv-marker sv-label"
      style={{ '--x': `${at[0]}px`, '--y': `${at[1]}px` } as CSSProperties}
      pointerEvents="none"
    >
      <rect x={offset[0]} y={offset[1] - 22} width={w} height={24} rx={6} />
      <text x={offset[0] + PAD_X} y={offset[1] - 6.5}>
        {text}
        {note ? (
          <tspan className="sv-label-muted" dx={GAP}>
            {note}
          </tspan>
        ) : null}
      </text>
    </g>
  );
}

function lengthText(sheet: Pick<SheetOut, 'scale' | 'views'>, points: readonly Point[]): string {
  if (points.length < 2) return '';
  const { ptsPerFt, nts } = scaleAt(sheet, points[0]!);
  if (!ptsPerFt) return nts ? 'Not to scale' : 'No scale set';
  return formatLengthFtIn(polylineLength(points) / ptsPerFt);
}

export const DraftLayer = memo(function DraftLayer({
  sheet,
}: {
  sheet: Pick<SheetOut, 'scale' | 'views'>;
}) {
  const tool = useViewer((s) => s.tool);
  const draft = useViewer((s) => s.draft);
  const dragBox = useViewer((s) => s.dragBox);

  const drawing = tool === 'pipe' || tool === 'measure' || tool === 'calibrate';
  const pts = draft.points;
  const cursor = draft.done ? null : draft.cursor;
  const last = pts.at(-1);
  const all = cursor && pts.length > 0 ? [...pts, cursor] : pts;

  let label: string | null = null;
  let note: string | undefined;
  if (drawing && all.length >= 2) {
    const total = lengthText(sheet, all);
    const segment = cursor && last ? distance(last, cursor) : 0;
    // While drawing a multi-segment pipe, show the current segment and the running total.
    if (tool === 'pipe' && pts.length >= 2 && cursor && last && segment > 0) {
      label = lengthText(sheet, [last, cursor]);
      note = `total ${total}`;
    } else label = total;
  }
  const labelAt = cursor ?? last ?? null;

  return (
    <g data-layer="draft" pointerEvents="none">
      {dragBox ? (
        <rect
          className="sv-box"
          x={dragBox[0]}
          y={dragBox[1]}
          width={dragBox[2] - dragBox[0]}
          height={dragBox[3] - dragBox[1]}
        />
      ) : null}

      {drawing && pts.length > 0 ? (
        <>
          <polyline
            className={tool === 'measure' ? 'sv-draft sv-measure' : 'sv-draft'}
            points={svgPoints(pts)}
          />
          {cursor && last && distance(last, cursor) > 0 ? (
            <polyline
              className={
                tool === 'measure'
                  ? 'sv-draft sv-draft-rubber sv-measure'
                  : 'sv-draft sv-draft-rubber'
              }
              points={svgPoints([last, cursor])}
            />
          ) : null}
          {pts.map(([x, y], i) => (
            <g
              key={i}
              className="sv-marker"
              style={{ '--x': `${x}px`, '--y': `${y}px` } as CSSProperties}
            >
              <rect className="sv-vertex" x={-3} y={-3} width={6} height={6} />
            </g>
          ))}
        </>
      ) : null}

      {drawing && cursor && draft.snap !== 'none' ? (
        <g
          className="sv-marker"
          style={{ '--x': `${cursor[0]}px`, '--y': `${cursor[1]}px` } as CSSProperties}
        >
          {draft.snap === 'endpoint' ? (
            <rect className="sv-snap" x={-5} y={-5} width={10} height={10} />
          ) : draft.snap === 'vertex' ? (
            <path className="sv-snap" d="M 0 -6 L 6 0 L 0 6 L -6 0 Z" />
          ) : (
            <circle className="sv-snap" r={3} />
          )}
        </g>
      ) : drawing && cursor ? (
        <g
          className="sv-marker"
          style={{ '--x': `${cursor[0]}px`, '--y': `${cursor[1]}px` } as CSSProperties}
        >
          <circle className="sv-snap" r={2.5} />
        </g>
      ) : null}

      {label && labelAt ? <Label at={labelAt} text={label} note={note} /> : null}
    </g>
  );
});
