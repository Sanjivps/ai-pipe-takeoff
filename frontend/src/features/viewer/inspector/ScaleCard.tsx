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

import {
  describeScale,
  halfSizeFormat,
  presetFor,
  SCALE_PRESETS,
  scaleShortText,
} from '../lib/measure';
import { useViewerServices } from '../state/context';

const SOURCE_LABEL: Record<ScaleSource, string> = {
  text: 'Read from the drawing',
  measured: 'Measured from dimensions on the drawing',
  inferred: 'Estimated from lettering size (looks like a half-size print). Calibrate to confirm',
  calibrated: 'Set by you',
  llm: 'Read by AI from the title block',
  default: 'Project default',
  none: 'Not set',
};

export function ScaleCard({ sheet, onDone }: { sheet: SheetOut; onDone?: () => void }) {
  const { actions, readOnly = false } = useViewerServices();
  const setScale = useSetSheetScale(sheet.project_id);
  const s = sheet.scale;
  const text = scaleShortText(sheet);
  const current = presetFor(s.pts_per_ft);
  const viewsWithScale = sheet.views.filter((v) => v.scale.nts || v.scale.pts_per_ft);
  // A scan can't be checked against dimension strings, and scanned 11x17 sets are usually
  // half-size prints, where the scale printed on the sheet is 2x too large. Lead with
  // calibration and never let a preset look verified.
  const scanned = sheet.is_raster;
  const halfSize = halfSizeFormat(sheet.width, sheet.height);
  const missing = !s.nts && !s.pts_per_ft;
  const warning =
    s.warning ??
    (missing
      ? scanned && halfSize
        ? `Page is ${halfSize}: scanned ${halfSize} sets are usually half-size prints, so the scale printed on the sheet is likely 2× too large (a 1/4″ note measures as 1/8″). Calibrate from a known dimension.`
        : 'Pipe lengths can’t be measured until the scale is set. Calibrate from a known dimension, or pick the sheet’s scale (on half-size prints, half the printed one).'
      : null);

  const applyPreset = (label: string) => {
    setScale.mutate(
      { sheetId: sheet.id, scale: { preset: label } },
      {
        onSuccess: () =>
          scanned
            ? toast.warning(
                `Scale set to ${label}`,
                'Check it against a known dimension with Measure (M): on a half-size print use half the printed scale.',
              )
            : toast.success(`Scale set to ${label}`, 'Pipe lengths were recalculated.'),
      },
    );
    onDone?.();
  };

  const calibrate = (
    <Button
      size="sm"
      variant={scanned ? 'primary' : 'secondary'}
      leftIcon={<RulerDimensionLine />}
      onClick={() => {
        actions.setTool('calibrate');
        onDone?.();
      }}
    >
      Calibrate from a dimension…
      <Kbd className="ml-auto">K</Kbd>
    </Button>
  );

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

      {warning ? (
        <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning-subtle px-3 py-2 text-xs text-warning-fg">
          <AlertTriangle className="mt-px size-4 shrink-0" aria-hidden="true" />
          <span>{warning}</span>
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

      {scanned && !readOnly ? calibrate : null}

      {readOnly ? null : (
        <div>
          <p className="mb-1.5 text-xs font-medium text-ink-muted">
            {scanned ? 'Or pick a scale' : 'Set the sheet scale'}
          </p>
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
          <p className="mt-1 text-2xs text-ink-subtle">
            {scanned
              ? 'Half-size print? Use half the printed scale (1/4″ printed → 1/8″).'
              : 'Each is the paper length of 1′-0″.'}
          </p>
        </div>
      )}

      {scanned || readOnly ? null : calibrate}
    </div>
  );
}
