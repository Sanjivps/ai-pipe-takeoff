/**
 * The sheet's scale: what it is and where it came from, any warning (missing, half-size
 * print), the scale of every drawing view with its own source and warning, one-click
 * presets, and the way into two-point calibration (for the sheet or one view). When the print
 * size is not known (a reduced print with no paper outline), the scale is provisional: the
 * card leads with calibration and offers the print sizes to pick from. Used in the sheet
 * panel and in the header's scale popover.
 */
import { RulerDimensionLine, TriangleAlert } from 'lucide-react';
import { useState } from 'react';

import type { SheetOut, ViewOut } from '@/api/types';
import { Button, Kbd } from '@/components/ui';
import { cn } from '@/lib/cn';

import {
  describeScale,
  halfSizeFormat,
  isNotToScaleSheet,
  presetFor,
  printSizeChoices,
  SCALE_PRESETS,
  SCALE_SOURCE_LABEL,
  scaleIsProvisional,
  scaleMatters,
  scaleShortText,
  sheetHasProvisionalScale,
  viewScaleNeedsAttention,
} from '../lib/measure';
import { displayTitle } from '../lib/text';
import { useViewerServices } from '../state/context';

/** The scale's source in plain words; an estimate on a scan says what to do about it. */
function sourceText(sheet: SheetOut): string {
  const s = sheet.scale;
  if (scaleIsProvisional(s))
    return 'Provisional: the print size isn’t known. Calibrate or pick the print size.';
  if (s.source === 'inferred') return 'Estimated from the lettering size. Calibrate to confirm.';
  return SCALE_SOURCE_LABEL[s.source];
}

/** Does a view's scale say exactly what the sheet's does? */
function sameAsSheet(view: ViewOut, sheet: SheetOut): boolean {
  const v = view.scale;
  const s = sheet.scale;
  if ((v.warning && v.warning !== s.warning) || v.nts !== s.nts || v.source !== s.source)
    return false;
  if (v.pts_per_ft == null || s.pts_per_ft == null) return v.pts_per_ft === s.pts_per_ft;
  return Math.abs(v.pts_per_ft - s.pts_per_ft) / s.pts_per_ft <= 0.01;
}

/**
 * The drawing views worth listing on their own: every view with a scale, a "not to scale"
 * mark or a warning, unless they all just repeat the sheet's scale (then `same` counts them).
 */
function listedViews(sheet: SheetOut): { views: ViewOut[]; same: number } {
  const views = sheet.views.filter((v) => v.scale.nts || v.scale.pts_per_ft || v.scale.warning);
  if (views.every((v) => sameAsSheet(v, sheet))) return { views: [], same: views.length };
  return { views, same: 0 };
}

function ViewScaleRow({
  view,
  sheetWarning,
  matters,
  onCalibrate,
}: {
  view: ViewOut;
  /** False on a sheet left out of the takeoff: view scale notes stay neutral there. */
  matters: boolean;
  /** The sheet's own scale warning, already shown above: not repeated per view. */
  sheetWarning: string | null;
  onCalibrate?: (view: ViewOut) => void;
}) {
  const name = view.title ? displayTitle(view.title) : `View ${view.number ?? view.id}`;
  const value = view.scale.nts
    ? 'Not to scale'
    : (describeScale(view.scale.pts_per_ft) ?? 'No scale');
  const warn = matters && viewScaleNeedsAttention(view);
  return (
    <li className="flex flex-col gap-0.5 py-2.5 first:pt-0 last:pb-0">
      <span className="line-clamp-2 text-sm text-ink" title={view.title ?? undefined}>
        {name}
      </span>
      <p className="text-xs text-ink-subtle">
        <span className={cn('font-medium', view.scale.nts ? 'text-ink-muted' : 'text-ink')}>
          {value}
        </span>
        {' · '}
        {view.scale.nts
          ? 'marked on the drawing'
          : scaleIsProvisional(view.scale)
            ? 'provisional'
            : SCALE_SOURCE_LABEL[view.scale.source].toLowerCase()}
      </p>
      {view.scale.warning && view.scale.warning !== sheetWarning ? (
        <p
          className={cn(
            'mt-1 flex items-start gap-1.5 text-xs',
            warn ? 'text-ink-muted' : 'text-ink-subtle',
          )}
        >
          {warn ? (
            <TriangleAlert className="mt-px size-3.5 shrink-0 text-warning" aria-hidden="true" />
          ) : null}
          <span>{view.scale.warning}</span>
        </p>
      ) : null}
      {warn && onCalibrate ? (
        <button
          type="button"
          onClick={() => onCalibrate(view)}
          className="focus-ring mt-1 self-start rounded-sm text-xs font-medium text-accent hover:underline"
        >
          Calibrate this view
        </button>
      ) : null}
    </li>
  );
}

/** A long warning, clamped to three lines with "Show more". */
function ScaleWarning({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 160;
  return (
    <div className="flex items-start gap-2 rounded-md border border-warning/25 bg-warning-subtle px-3 py-2 text-xs text-ink-muted">
      <TriangleAlert className="mt-px size-3.5 shrink-0 text-warning" aria-hidden="true" />
      <div className="min-w-0">
        <p className={cn(long && !open && 'line-clamp-3')}>{text}</p>
        {long ? (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
            className="focus-ring mt-1 rounded-sm font-medium text-accent hover:underline"
          >
            {open ? 'Show less' : 'Show more'}
          </button>
        ) : null}
      </div>
    </div>
  );
}

/**
 * "What size was this sheet printed at?": the print sizes the server offers, each with the
 * scale it gives. Picking one sets every view whose scale depends on the print size (undoable).
 */
function PrintSizePicker({
  sheet,
  provisional,
  onDone,
}: {
  sheet: SheetOut;
  provisional: boolean;
  onDone?: () => void;
}) {
  const { editor } = useViewerServices();
  const [pending, setPending] = useState(false);
  const { choices, current } = printSizeChoices(sheet);
  if (choices.length === 0) return null;
  const pick = (label: string, factor: number, ptsPerFt: number) => {
    setPending(true);
    void editor
      .applyScale(
        sheet,
        { print_factor: factor },
        {
          title: `Print size set to ${label}`,
          description: `Lengths use ${describeScale(ptsPerFt) ?? 'the new scale'}.`,
        },
      )
      .finally(() => setPending(false));
    onDone?.();
  };
  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-ink-muted">
        {provisional ? 'Or pick the print size' : 'Print size'}
      </p>
      <ul className="flex flex-col gap-1" role="group" aria-label="Print sizes">
        {choices.map((c) => (
          <li key={c.factor}>
            <button
              type="button"
              disabled={pending}
              aria-pressed={current === c.factor}
              onClick={() => pick(c.label, c.factor, c.ptsPerFt)}
              className={cn(
                'focus-ring flex w-full items-baseline justify-between gap-2 rounded border px-2 py-1.5 text-left text-xs transition-colors duration-fast disabled:opacity-50',
                current === c.factor
                  ? 'border-accent bg-accent-subtle font-medium text-accent-fg'
                  : 'border-line bg-surface text-ink-muted hover:border-line-strong hover:text-ink',
              )}
            >
              <span className="min-w-0">{c.label}</span>
              <span className="num shrink-0 text-ink-subtle">{describeScale(c.ptsPerFt)}</span>
            </button>
          </li>
        ))}
      </ul>
      {provisional ? (
        <p className="mt-1.5 text-xs text-ink-subtle">
          The scale shown on each choice is for the main plan; every view is set the same way.
        </p>
      ) : null}
    </div>
  );
}

export function ScaleCard({ sheet, onDone }: { sheet: SheetOut; onDone?: () => void }) {
  const { actions, controller, store, editor, readOnly = false } = useViewerServices();
  const [pending, setPending] = useState(false);
  const s = sheet.scale;
  const text = scaleShortText(sheet);
  const current = presetFor(s.pts_per_ft);
  const { views, same } = listedViews(sheet);
  const notToScale = isNotToScaleSheet(sheet);
  const [showPresets, setShowPresets] = useState(false);
  // A scan can't be checked against dimension strings, and scanned 11x17 sets are usually
  // half-size prints, where the scale printed on the sheet is 2x too large. Lead with
  // calibration and never let a preset look verified.
  const scanned = sheet.is_raster;
  const halfSize = halfSizeFormat(sheet.width, sheet.height);
  // The print size isn't known: every length on the sheet is provisional until the estimator
  // calibrates or picks the print size, so calibration leads.
  const provisional = sheetHasProvisionalScale(sheet);
  const leadCalibrate = scanned || provisional;
  const missing = !s.nts && !s.pts_per_ft && !notToScale;
  // Off the takeoff with nothing measured (a legend, a cover sheet): no warnings, the scale
  // can still be set to measure here.
  const matters = scaleMatters(sheet);
  const warning = !matters
    ? null
    : (s.warning ??
      (missing
        ? scanned && halfSize
          ? `This sheet is ${halfSize}. Scanned ${halfSize} sets are usually half-size prints: a sheet marked 1/4" = 1'-0" measures at 1/8" = 1'-0". Calibrate from a known dimension.`
          : 'Pipe lengths can’t be measured until the scale is set. Calibrate from a known dimension, or pick the scale printed on the sheet.'
        : null));
  // What the drawing says, when the scale in use came from elsewhere (never a calibration's own text).
  const printed = s.text && text !== s.text && !s.nts && s.source !== 'calibrated' ? s.text : null;

  // One click rescales every pipe on the sheet, so it is undoable (toast and Cmd+Z).
  const applyPreset = (label: string) => {
    setPending(true);
    void editor
      .applyScale(
        sheet,
        { preset: label },
        {
          title: `Scale set to ${label}`,
          description: scanned
            ? 'Check it against a known dimension with Measure (M): on a half-size print use half the printed scale.'
            : 'Pipe lengths were recalculated.',
        },
      )
      .finally(() => setPending(false));
    onDone?.();
  };

  const startCalibration = (view?: ViewOut) => {
    actions.setTool('calibrate');
    if (view) {
      store.set({ calibrateViewId: view.id });
      controller.fitRect(view.bbox);
    }
    onDone?.();
  };

  const calibrate = (
    <Button
      size="sm"
      variant={leadCalibrate && matters ? 'primary' : 'secondary'}
      fullWidth
      leftIcon={<RulerDimensionLine />}
      onClick={() => startCalibration()}
      aria-keyshortcuts="K"
    >
      Calibrate from a dimension…
      <Kbd
        decorative
        className={cn(
          'ml-auto',
          leadCalibrate &&
            matters &&
            '[&_kbd]:border-white/30 [&_kbd]:bg-white/10 [&_kbd]:text-white [&_kbd]:shadow-none',
        )}
      >
        K
      </Kbd>
    </Button>
  );

  const presets = (
    <div>
      <p className="mb-1.5 text-xs font-medium text-ink-muted">
        {scanned ? 'Or pick a scale' : 'Set the sheet scale'}
      </p>
      <div className="grid grid-cols-3 gap-1" role="group" aria-label="Scale presets">
        {SCALE_PRESETS.map((p) => (
          <button
            key={p.label}
            type="button"
            disabled={pending}
            onClick={() => applyPreset(p.label)}
            aria-pressed={current?.label === p.label}
            className={cn(
              'focus-ring num h-7 whitespace-nowrap rounded border px-1 text-xs transition-colors duration-fast disabled:opacity-50',
              current?.label === p.label
                ? 'border-accent bg-accent-subtle font-medium text-accent-fg'
                : 'border-line bg-surface text-ink-muted hover:border-line-strong hover:text-ink',
            )}
          >
            {p.label.replace(' = 1\'-0"', '')}
          </button>
        ))}
      </div>
      {/* With a warning above, it already says to pick the printed one. */}
      {scanned || !warning ? (
        <p className="mt-1.5 text-xs text-ink-subtle">
          {scanned
            ? 'Half-size print? Use half the printed scale (1/4" printed → 1/8").'
            : 'Pick the scale printed on the sheet.'}
        </p>
      ) : null}
    </div>
  );

  return (
    <div className="flex flex-col gap-4">
      <div>
        <p
          className={cn(
            'text-lg font-semibold',
            text || notToScale ? 'text-ink' : 'text-ink-subtle',
          )}
        >
          {notToScale && !text ? 'Not to scale' : (text ?? 'No scale')}
        </p>
        <p className="mt-0.5 text-xs text-ink-subtle">
          {notToScale
            ? sheet.sheet_type === 'riser'
              ? 'Riser diagram'
              : sheet.sheet_type === 'detail'
                ? 'Details sheet'
                : 'Marked not to scale on the drawing'
            : sourceText(sheet)}
        </p>
        {printed ? (
          <p className="mt-1 text-xs text-ink-muted">
            Printed on the sheet: <span className="text-ink">{printed}</span>
          </p>
        ) : null}
      </div>

      {notToScale ? (
        <p className="text-xs text-ink-muted">
          Vertical pipe is counted from the plans’ riser notes and floor elevations, so this sheet
          doesn’t need a scale.
        </p>
      ) : null}

      {warning ? <ScaleWarning text={warning} /> : null}
      {!matters && missing ? (
        <p className="text-xs text-ink-muted">
          Not in the takeoff, so no scale is needed. Set one to measure on this sheet.
        </p>
      ) : null}

      {same > 1 ? (
        <p className="-mt-2 text-xs text-ink-subtle">
          {same === 2 ? 'Both drawing views' : `All ${same} drawing views`} use this scale.
        </p>
      ) : null}

      {views.length > 0 ? (
        <div>
          <p className="mb-1.5 text-xs font-medium text-ink-muted">Drawing views</p>
          <ul className="flex flex-col divide-y divide-line" aria-label="Scale of each view">
            {views.map((v) => (
              <ViewScaleRow
                key={v.id}
                view={v}
                sheetWarning={s.warning}
                matters={matters}
                onCalibrate={readOnly ? undefined : startCalibration}
              />
            ))}
          </ul>
        </div>
      ) : null}

      {readOnly ? null : notToScale && !showPresets ? (
        <button
          type="button"
          onClick={() => setShowPresets(true)}
          className="focus-ring self-start rounded-sm text-xs font-medium text-accent hover:underline"
        >
          Set a scale anyway
        </button>
      ) : (
        <>
          {leadCalibrate ? calibrate : null}
          <PrintSizePicker sheet={sheet} provisional={provisional} onDone={onDone} />
          {presets}
          {leadCalibrate ? null : calibrate}
        </>
      )}
    </div>
  );
}
