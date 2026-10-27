/**
 * One-line notices above the canvas: a scanned (image-only) sheet (or, when it is left out of
 * the takeoff, just that), a scale whose print size is not known (lengths provisional),
 * analysis in progress, and analysis failed. Each says what it means for the estimator and
 * offers the next step; the scanned notice keeps its longer explanation behind "Details" and
 * can be dismissed per sheet (remembered in this browser).
 */
import { CircleAlert, ImageIcon, Info, RulerDimensionLine, X } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

import type { SheetOut } from '@/api/types';
import { Popover, PopoverContent, PopoverTrigger, Spinner } from '@/components/ui';
import { cn } from '@/lib/cn';

import { scaleMatters, sheetHasProvisionalScale } from '../lib/measure';
import { revealScaleSection } from '../lib/scaleSection';
import { useViewerServices } from '../state/context';

const DISMISS_KEY = 'estimator.viewer.scanBanner.';

function readDismissed(sheetId: string): boolean {
  try {
    return window.localStorage.getItem(DISMISS_KEY + sheetId) === '1';
  } catch {
    return false;
  }
}

function writeDismissed(sheetId: string): void {
  try {
    window.localStorage.setItem(DISMISS_KEY + sheetId, '1');
  } catch {
    // Storage unavailable: the notice shows again next time.
  }
}

const TONES = {
  neutral: 'border-line bg-subtle text-ink-muted [&_[data-icon]]:text-ink-subtle',
  warning: 'border-warning/25 bg-warning-subtle text-warning-fg [&_[data-icon]]:text-warning',
  info: 'border-info/20 bg-info-subtle text-info-fg [&_[data-icon]]:text-info',
  danger: 'border-danger/25 bg-danger-subtle text-danger-fg [&_[data-icon]]:text-danger',
} as const;

function Bar({
  tone,
  icon,
  role = 'note',
  children,
  actions,
}: {
  tone: keyof typeof TONES;
  icon: ReactNode;
  role?: 'note' | 'status' | 'alert';
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div
      role={role}
      className={cn(
        'flex min-h-9 shrink-0 items-center gap-2.5 border-b px-4 py-1.5 text-sm duration-base animate-in fade-in-0 slide-in-from-top-1',
        TONES[tone],
      )}
    >
      <span data-icon aria-hidden="true" className="flex shrink-0 [&_svg]:size-4">
        {icon}
      </span>
      <p className="min-w-0 flex-1 truncate">{children}</p>
      {actions ? <div className="flex shrink-0 items-center gap-1">{actions}</div> : null}
    </div>
  );
}

const LINK =
  'focus-ring rounded-sm px-1 text-sm font-medium underline-offset-2 hover:underline data-[state=open]:underline';

function ScannedBanner({ sheet }: { sheet: SheetOut }) {
  const [dismissed, setDismissed] = useState(() => readDismissed(sheet.id));
  if (dismissed) return null;
  const traced = sheet.has_vector;
  return (
    <Bar
      tone="warning"
      icon={<ImageIcon />}
      actions={
        <>
          <Popover>
            <PopoverTrigger asChild>
              <button type="button" className={LINK}>
                Details
              </button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-80 text-sm" aria-label="About scanned sheets">
              <p className="font-medium text-ink">
                {traced ? 'Traced from a scanned image' : 'A scanned image'}
              </p>
              <p className="mt-1 text-ink-muted">
                {traced
                  ? 'Pipes, labels and tags were traced from the picture, so every item is marked for review. Calibrate the scale from a known dimension first, then fix or add what was missed with Draw pipe and Count fixture.'
                  : 'Pipes and fixtures can’t be found automatically on a picture. Calibrate the scale from a known dimension, then take the sheet off by hand with Draw pipe and Count fixture.'}
              </p>
            </PopoverContent>
          </Popover>
          <button
            type="button"
            aria-label="Dismiss for this sheet"
            title="Dismiss for this sheet"
            onClick={() => {
              writeDismissed(sheet.id);
              setDismissed(true);
            }}
            className="focus-ring flex size-6 items-center justify-center rounded text-current opacity-70 transition-opacity duration-fast hover:bg-ink/5 hover:opacity-100"
          >
            <X className="size-3.5" aria-hidden="true" />
          </button>
        </>
      }
    >
      {traced ? (
        <>
          <span className="font-medium">Scanned sheet.</span> Items were traced from the image, so
          check sizes and pipe.
        </>
      ) : (
        <>
          <span className="font-medium">This sheet is a scanned image</span>, so take it off by
          hand.
        </>
      )}
    </Bar>
  );
}

/**
 * A scanned sheet left out of the takeoff (a cover, index or legend): one neutral line, never
 * "take it off by hand".
 */
function NotInTakeoffBanner({ sheet }: { sheet: SheetOut }) {
  return (
    <Bar
      tone="neutral"
      icon={<Info />}
      actions={
        <Link to={`/projects/${sheet.project_id}/sheets`} className={cn(LINK, 'text-accent')}>
          Sheets tab
        </Link>
      }
    >
      <span className="font-medium">Not in the takeoff.</span> If it has piping, include it on the
      Sheets tab.
    </Bar>
  );
}

/**
 * The print size isn't known (a reduced print with no paper outline or dimensions): lengths on
 * the sheet are provisional until the estimator calibrates or picks the print size. Not
 * dismissible: it goes when the scale is confirmed.
 */
function ProvisionalScaleBanner() {
  const { actions, store, readOnly = false } = useViewerServices();
  const pickPrintSize = () => {
    // The Scale section is in the sheet panel, which shows with nothing selected.
    store.set({ selection: new Set() });
    requestAnimationFrame(() => requestAnimationFrame(() => void revealScaleSection()));
  };
  return (
    <Bar
      tone="warning"
      icon={<RulerDimensionLine />}
      actions={
        readOnly ? undefined : (
          <>
            <button
              type="button"
              className={LINK}
              onClick={() => actions.setTool('calibrate')}
              aria-keyshortcuts="K"
            >
              Calibrate
            </button>
            <button type="button" className={LINK} onClick={pickPrintSize}>
              Pick print size
            </button>
          </>
        )
      }
    >
      <span className="font-medium">Print size not known.</span> Lengths on this sheet are
      provisional until the scale is confirmed.
    </Bar>
  );
}

export function SheetBanners({ sheet }: { sheet: SheetOut }) {
  return (
    <>
      {sheet.status === 'ready' && scaleMatters(sheet) && sheetHasProvisionalScale(sheet) ? (
        <ProvisionalScaleBanner />
      ) : null}
      {sheet.is_raster ? (
        sheet.included ? (
          <ScannedBanner key={sheet.id} sheet={sheet} />
        ) : (
          <NotInTakeoffBanner sheet={sheet} />
        )
      ) : null}
      {sheet.status === 'analyzing' || sheet.status === 'pending' ? (
        <Bar tone="info" role="status" icon={<Spinner size="xs" />}>
          <span className="font-medium">Analyzing this sheet.</span> Detected items appear here when
          it finishes.
        </Bar>
      ) : null}
      {sheet.status === 'error' ? (
        <Bar tone="danger" role="alert" icon={<CircleAlert />}>
          <span className="font-medium">This sheet couldn’t be analyzed.</span> Take it off by hand,
          or re-analyze it from More actions.
        </Bar>
      ) : null}
    </>
  );
}
