/**
 * Tooltip that follows the cursor over items in the Select tool. Its position is written
 * directly by the canvas input handler; React only re-renders the content when the hovered
 * item changes.
 */
import { forwardRef } from 'react';

import { ColorDot } from '@/components/ui';
import { formatPercent } from '@/lib/format';
import { ITEM_STATUS, useVocabulary } from '@/lib/systems';
import { cn } from '@/lib/cn';

import { formatLengthFtIn } from '../lib/measure';
import { REVIEW_REASON_LABEL, reviewReasons } from '../lib/review';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';

export const HoverTooltip = forwardRef<HTMLDivElement>(function HoverTooltip(_props, ref) {
  const hovered = useViewer((s) => s.hovered);
  const { lookup } = useViewerModel();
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
        title = vocab.systemName(p.system);
        rows.push(['Size', p.size_in != null ? vocab.sizeLabel(p.size_in) : 'Not set']);
        rows.push(['Length', p.length_ft != null ? formatLengthFtIn(p.length_ft) : 'No scale']);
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
    if (entry.item.source !== 'manual')
      rows.push(['Confidence', formatPercent(entry.item.confidence * 100, 0)]);
    rows.push(['Status', ITEM_STATUS[entry.item.status].label]);
  }
  const reasons = entry ? reviewReasons(entry) : [];

  return (
    <div
      ref={ref}
      role="tooltip"
      aria-hidden={!entry}
      style={{ visibility: 'hidden' }}
      className={cn(
        'pointer-events-none absolute left-0 top-0 z-10 w-max min-w-[180px] max-w-[260px] rounded-md bg-ink px-3 py-2 text-xs text-ink-inverse shadow-popover',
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
                <dt className="text-ink-faint">{k}</dt>
                <dd className="num text-right">{v}</dd>
              </div>
            ))}
          </dl>
          {reasons.length > 0 ? (
            <p className="mt-1.5 flex items-center gap-1.5 text-[#FCD34D]">
              <span aria-hidden="true" className="size-1.5 rounded-full bg-[#F59E0B]" />
              {reasons.map((r) => REVIEW_REASON_LABEL[r]).join(', ')}
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
});
