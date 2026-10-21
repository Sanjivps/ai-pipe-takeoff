/**
 * The sheet's scale: what it is, where it came from, any warning (missing, half-size print),
 * one-click presets, and the way into two-point calibration. Used in the sheet panel and in
 * the header's scale popover.
 */
import { AlertTriangle, RulerDimensionLine } from 'lucide-react';

import { useSetSheetScale } from '@/api/hooks';
import type { ScaleSource, SheetOut } from '@/api/types';
import { Button, Kbd, toast } from '@/components/ui';
import { cn } from '@/lib/cn';

import { describeScale, presetFor, SCALE_PRESETS, scaleShortText } from '../lib/measure';
import { useViewerServices } from '../state/context';

const SOURCE_LABEL: Record<ScaleSource, string> = {
  text: 'Read from the drawing',
  measured: 'Measured from dimensions on the drawing',
  calibrated: 'Calibrated on the drawing',
  llm: 'Read by AI from the title block',
  default: 'Project default',
  none: 'Not set',
};

export function ScaleCard({ sheet, onDone }: { sheet: SheetOut; onDone?: () => void }) {
  const { actions } = useViewerServices();
  const setScale = useSetSheetScale(sheet.project_id);
  const s = sheet.scale;
  const text = scaleShortText(sheet);
  const current = presetFor(s.pts_per_ft);
  const viewsWithScale = sheet.views.filter((v) => v.scale.nts || v.scale.pts_per_ft);

  const applyPreset = (label: string) => {
    setScale.mutate(
      { sheetId: sheet.id, scale: { preset: label } },
      {
        onSuccess: () => toast.success(`Scale set to ${label}`, 'Pipe lengths were recalculated.'),
      },
    );
    onDone?.();
  };

  return (
    <div className="flex flex-col gap-3">
      <div>
        <p className={cn('num text-lg font-semibold', text ? 'text-ink' : 'text-ink-subtle')}>
          {text ?? 'No scale'}
        </p>
        <p className="text-xs text-ink-subtle">
          {SOURCE_LABEL[s.source]}
          {s.text && text !== s.text ? `, noted as “${s.text}”` : ''}
        </p>
      </div>

      {s.warning || (!s.nts && !s.pts_per_ft) ? (
        <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning-subtle px-3 py-2 text-xs text-warning-fg">
          <AlertTriangle className="mt-px size-4 shrink-0" aria-hidden="true" />
          <span>
            {s.warning ??
              'Pipe lengths can’t be measured until the scale is set. Pick the scale printed on the sheet or calibrate from a known dimension.'}
          </span>
        </div>
      ) : null}

      {viewsWithScale.length > 1 ? (
        <ul className="flex flex-col gap-1 text-xs">
          {viewsWithScale.map((v) => (
            <li key={v.id} className="flex justify-between gap-2">
              <span className="truncate text-ink-muted">
                {v.title ?? `View ${v.number ?? v.id}`}
              </span>
              <span className="num shrink-0 text-ink">
                {v.scale.nts ? 'NTS' : (describeScale(v.scale.pts_per_ft) ?? '—')}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      <div>
        <p className="mb-1.5 text-xs font-medium text-ink-muted">Set the sheet scale</p>
        <div className="grid grid-cols-3 gap-1">
          {SCALE_PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              disabled={setScale.isPending}
              onClick={() => applyPreset(p.label)}
              aria-pressed={current?.label === p.label}
              className={cn(
                'focus-ring num h-7 whitespace-nowrap rounded border px-1 text-xs transition-colors duration-100 disabled:opacity-50',
                current?.label === p.label
                  ? 'border-accent bg-accent-subtle font-medium text-accent-fg'
                  : 'border-line bg-surface text-ink-muted hover:border-line-strong hover:text-ink',
              )}
            >
              {p.label.replace(' = 1\'-0"', '')}
            </button>
          ))}
        </div>
        <p className="mt-1 text-2xs text-ink-subtle">Each is the paper length of 1′-0″.</p>
      </div>

      <Button
        size="sm"
        leftIcon={<RulerDimensionLine />}
        onClick={() => {
          actions.setTool('calibrate');
          onDone?.();
        }}
      >
        Calibrate from a dimension…
        <Kbd className="ml-auto">K</Kbd>
      </Button>
    </div>
  );
}
