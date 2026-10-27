/**
 * Tooltip that follows the cursor over items in the Select tool. Its position is written
 * directly by the canvas input handler; React only re-renders the content when the hovered
 * item changes.
 */
import { forwardRef } from 'react';

import { ColorDot, Measure } from '@/components/ui';
import { formatPercent } from '@/lib/format';
import { itemReference } from '@/lib/referenceViews';
import { UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';
import { cn } from '@/lib/cn';

import { formatLengthFtIn, formatPipeLength, lengthIsProvisional } from '../lib/measure';
import { displayStatus, displayStatusLabel, reviewReasonLabels } from '../lib/review';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';

export const HoverTooltip = forwardRef<HTMLDivElement>(function HoverTooltip(_props, ref) {
  const hovered = useViewer((s) => s.hovered);
  const { lookup, countsForReview, reference, detail } = useViewerModel();
  const vocab = useVocabulary();
  const entry = lookup.get(hovered);

  let title = '';
  let system: string | null = null;
  const rows: [string, string][] = [];
  if (entry) {
    switch (entry.kind) {
      case 'pipe': {
        const p = entry.item;
        system = p.system;
        title =
          p.system.toUpperCase() === UNKNOWN_SYSTEM
            ? 'Pipe, no system'
            : vocab.systemName(p.system);
        rows.push(['Size', p.size_in != null ? vocab.sizeLabel(p.size_in) : 'Not set']);
        rows.push([
          'Length',
          p.length_ft != null
            ? lengthIsProvisional(detail.sheet, p)
              ? `${formatPipeLength(p.length_ft, true)} (provisional)`
              : formatLengthFtIn(p.length_ft)
            : 'No scale',
        ]);
        if (p.existing) rows.push(['Existing', 'Yes']);
        break;
      }
      case 'fitting': {
        const f = entry.item;
        system = f.system;
        title = vocab.fittingTypeName(f.type);
        rows.push(['System', vocab.systemName(f.system)]);
        rows.push([
          'Size',
          f.size_label ?? (f.size_in != null ? vocab.sizeLabel(f.size_in) : 'Not set'),
        ]);
        if (f.existing) rows.push(['Existing', 'Yes']);
        break;
      }
      case 'fixture': {
        const f = entry.item;
        title = vocab.fixtureTypeName(f.type);
        if (f.tag) rows.push(['Tag', f.tag]);
        break;
      }
    }
    // Confidence only when it is low enough to matter.
    if (entry.item.source !== 'manual' && entry.item.confidence < 0.8)
      rows.push(['Confidence', formatPercent(entry.item.confidence * 100, 0)]);
  }
  const counts = entry ? countsForReview(entry) : true;
  if (entry)
    rows.push([
      'Status',
      displayStatusLabel(
        displayStatus(entry, counts),
        itemReference(reference, entry.kind, entry.item) != null,
      ),
    ]);
  // Only an item the takeoff counts is up for review here (the same rule as the queue).
  const reasons = entry && counts ? reviewReasonLabels(entry) : [];

  return (
    <div
      ref={ref}
      role="tooltip"
      aria-hidden={!entry}
      style={{ visibility: 'hidden' }}
      className={cn(
        'pointer-events-none absolute left-0 top-0 z-10 w-max min-w-[180px] max-w-[280px] rounded-md bg-ink/95 px-3 py-2.5 text-xs text-ink-inverse shadow-popover',
        !entry && 'hidden',
      )}
    >
      {entry ? (
        <>
          <div className="flex items-center gap-2 text-sm font-medium">
            {system ? <ColorDot color={vocab.systemColor(system)} /> : null}
            <span className="truncate">{title}</span>
          </div>
          <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-ink-inverse/60">{k}</dt>
                <dd className="num text-right">
                  <Measure>{v}</Measure>
                </dd>
              </div>
            ))}
          </dl>
          {reasons.length > 0 ? (
            <p className="mt-2 flex items-start gap-1.5 border-t border-ink-inverse/10 pt-2 text-review">
              <span aria-hidden="true" className="mt-1 size-1.5 shrink-0 rounded-full bg-review" />
              Needs review: {reasons.join(', ').toLowerCase()}
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
});
