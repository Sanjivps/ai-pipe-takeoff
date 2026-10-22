/**
 * Riser marks on the drawing: next to each riser marker, its tag, direction and the vertical
 * pipe it adds to the takeoff ("WS-1 ↑ 14'-0""), from the project's riser report. A riser that
 * cannot be measured yet shows an em dash in amber ("WS-1 ↑ —"). Constant screen size, like the fixture tags.
 */
import { memo, useMemo, type CSSProperties } from 'react';

import type { FittingOut } from '@/api/types';
import { RISER_TYPE } from '@/api/typesRisers';
import { useRiserReport } from '@/features/risers/api';

import { riserLabel } from './riserText';

const CHAR_W = 6.2;

export const RiserLabelLayer = memo(function RiserLabelLayer({
  projectId,
  fittings,
}: {
  projectId: string;
  fittings: readonly FittingOut[];
}) {
  const risers = useMemo(() => fittings.filter((f) => f.type === RISER_TYPE), [fittings]);
  const report = useRiserReport(risers.length > 0 ? projectId : null);
  if (risers.length === 0) return null;
  return (
    <g data-layer="riser-labels" pointerEvents="none">
      {risers.map((f) => {
        const { text, ok } = riserLabel(f, report.data);
        const w = text.length * CHAR_W + 8;
        return (
          <g
            key={f.id}
            className="sv-marker"
            data-riser-label={f.id}
            data-unmeasured={ok ? undefined : true}
            style={{ '--x': `${f.x}px`, '--y': `${f.y}px` } as CSSProperties}
          >
            <rect x={8} y={-7} width={w} height={14} rx={3} className="sv-riser-label" />
            <text
              x={12}
              y={3}
              className="sv-riser-label-text"
              fontSize={10}
              fontWeight={600}
              fontFamily="Inter, system-ui, sans-serif"
            >
              {text}
            </text>
          </g>
        );
      })}
    </g>
  );
});
