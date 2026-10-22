/**
 * Riser marks on the drawing: next to each riser marker, its tag, direction and the vertical
 * pipe it adds to the takeoff ("WS-1 ↑ 14'-0""), from the project's riser report. A riser that
 * cannot be measured yet shows an em dash in amber ("WS-1 ↑ —"). Constant screen size, like the fixture tags.
 *
 * Risers often sit close together (a waste and a vent stack side by side), so labels are
 * placed to avoid each other: right of the marker first, then left, then stepped below or
 * above. A label that fits nowhere is shortened to its tag and arrow ("WR-1 ↑"), and hidden
 * only when even that collides (the inspector and the Fittings table still show the length).
 * Placement is in screen pixels, so it is recomputed when the marker scale bucket changes.
 */
import { memo, useMemo, useSyncExternalStore, type CSSProperties } from 'react';

import type { FittingOut } from '@/api/types';
import { RISER_TYPE } from '@/api/typesRisers';
import { useRiserReport } from '@/features/risers/api';

import { useViewerServices } from '../state/context';
import type { ViewportController } from '../state/viewportController';
import { LABEL_H, placeRiserLabels, shortLabel } from './placeLabels';
import { riserLabel } from './riserText';

/** The committed marker scale; re-renders only when its bucket changes. */
function useMarkerScale(controller: ViewportController): number {
  return useSyncExternalStore(
    (onChange) => controller.subscribeCommit(onChange),
    () => controller.committedMarkerScale,
  );
}

export const RiserLabelLayer = memo(function RiserLabelLayer({
  projectId,
  fittings,
}: {
  projectId: string;
  fittings: readonly FittingOut[];
}) {
  const { controller } = useViewerServices();
  const mk = useMarkerScale(controller);
  const risers = useMemo(() => fittings.filter((f) => f.type === RISER_TYPE), [fittings]);
  const report = useRiserReport(risers.length > 0 ? projectId : null);
  const labels = useMemo(
    () =>
      placeRiserLabels(
        risers.map((f) => {
          const { text, ok } = riserLabel(f, report.data);
          return { id: f.id, x: f.x, y: f.y, text, short: shortLabel(text), ok };
        }),
        mk,
      ),
    [risers, report.data, mk],
  );
  if (risers.length === 0) return null;
  return (
    <g data-layer="riser-labels" pointerEvents="none">
      {risers.map((f, i) => {
        const label = labels[i]!;
        return (
          <g
            key={f.id}
            className="sv-marker"
            data-riser-label={f.id}
            data-unmeasured={label.ok ? undefined : true}
            data-label-hidden={label.hidden ? true : undefined}
            style={{ '--x': `${f.x}px`, '--y': `${f.y}px` } as CSSProperties}
          >
            {label.hidden ? null : (
              <>
                <rect
                  x={label.dx}
                  y={label.dy}
                  width={label.w}
                  height={LABEL_H}
                  rx={3}
                  className="sv-riser-label"
                />
                <text
                  x={label.dx + 4}
                  y={label.dy + 10}
                  className="sv-riser-label-text"
                  fontSize={10}
                  fontWeight={600}
                  fontFamily="Inter, system-ui, sans-serif"
                >
                  {label.text}
                </text>
              </>
            )}
          </g>
        );
      })}
    </g>
  );
});
