/** Amber rings around the keyed-note markers located from the Notes panel. */
import { memo } from 'react';

import { useNoteFocus } from './noteFocus';

export const NoteMarkerLayer = memo(function NoteMarkerLayer({ sheetId }: { sheetId: string }) {
  const focus = useNoteFocus(sheetId);
  if (!focus || focus.boxes.length === 0) return null;
  return (
    <g data-layer="note-markers" pointerEvents="none">
      {focus.boxes.map(([x0, y0, x1, y1], i) => {
        const pad = Math.max(3, Math.min(x1 - x0, y1 - y0) * 0.35);
        return (
          <rect
            key={i}
            className="sv-trace sv-trace-box"
            x={x0 - pad}
            y={y0 - pad}
            width={x1 - x0 + pad * 2}
            height={y1 - y0 + pad * 2}
            rx={pad}
          />
        );
      })}
    </g>
  );
});
