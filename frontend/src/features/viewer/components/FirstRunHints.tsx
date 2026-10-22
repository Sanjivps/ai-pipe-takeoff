/**
 * A short "how to review a sheet" walkthrough shown the first time someone opens the viewer,
 * one step at a time next to the tool rail. Dismissal is remembered in this browser.
 */
import { X } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { Button, IconButton, Kbd } from '@/components/ui';
import { cn } from '@/lib/cn';

import { useViewerModel, useViewerServices } from '../state/context';

const STORAGE_KEY = 'estimator.viewer.hints.v1';

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === 'dismissed';
  } catch {
    return false;
  }
}

function writeDismissed(): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, 'dismissed');
  } catch {
    // Storage unavailable (private mode): the card simply shows again next time.
  }
}

const B = ({ children }: { children: ReactNode }) => (
  <span className="font-medium text-ink">{children}</span>
);

interface Step {
  title: string;
  body: ReactNode;
}

/** A sheet with automatic detection. */
const DETECTED: readonly Step[] = [
  {
    title: 'Check what was found',
    body: (
      <>
        Pipe, fittings and fixtures found on the drawing are drawn over it in each system’s color.
        Click any item to see it on the right.
      </>
    ),
  },
  {
    title: 'Go through what needs review',
    body: (
      <>
        Click <B>Needs review</B> at the top, or press <Kbd>N</Kbd>, to go to each item that needs a
        look. Fix its system or size on the right, then press <Kbd>↵</Kbd> to verify it.
      </>
    ),
  },
  {
    title: 'Add what was missed',
    body: (
      <>
        Use <B>Draw pipe</B> (<Kbd>P</Kbd>) or <B>Count fixture</B> (<Kbd>C</Kbd>) in the tool rail
        on the left.
      </>
    ),
  },
  {
    title: 'Mark the sheet reviewed',
    body: (
      <>
        When the sheet looks right, click <B>Mark sheet reviewed</B> at the top right.
      </>
    ),
  },
];

/** A view-only account: look, measure, follow the history. */
const VIEW_ONLY: readonly Step[] = [
  DETECTED[0]!,
  {
    title: 'Follow the review',
    body: (
      <>
        Click <B>Needs review</B> (or press <Kbd>N</Kbd>) to step through the items still to be
        checked. Each item shows its history on the right.
      </>
    ),
  },
  {
    title: 'Measure a length',
    body: (
      <>
        Use <B>Measure</B> (<Kbd>M</Kbd>) to check a run. Your account is view-only, so nothing you
        do here changes the takeoff.
      </>
    ),
  },
];

/** An image-only sheet, taken off by hand. */
const MANUAL: readonly Step[] = [
  {
    title: 'Set the scale',
    body: (
      <>
        Calibrate from a known dimension (<Kbd>K</Kbd>). Scanned 11×17 sets are often half-size, so
        the printed scale may be 2× off.
      </>
    ),
  },
  {
    title: 'Draw the pipe',
    body: (
      <>
        Choose <B>Draw pipe</B> (<Kbd>P</Kbd>), pick the system and size, and click along each run.
        Double-click to finish.
      </>
    ),
  },
  {
    title: 'Count the fixtures',
    body: (
      <>
        Choose <B>Count fixture</B> (<Kbd>C</Kbd>) and click each fixture.
      </>
    ),
  },
  DETECTED[3]!,
];

export function FirstRunHints() {
  const { detail } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const [open, setOpen] = useState(() => !readDismissed());
  const [index, setIndex] = useState(0);
  // A sheet left out of the takeoff (cover, legend, schedule) is not where reviewing is
  // learned: the tour waits for the first sheet in the takeoff.
  if (!open || !detail.sheet.included) return null;

  const dismiss = () => {
    writeDismissed();
    setOpen(false);
  };
  // The scanned-sheet tour ("Set the scale"…) only where the sheet is taken off by hand.
  const manual = detail.sheet.is_raster && !detail.sheet.has_vector && detail.sheet.included;
  const steps = readOnly ? VIEW_ONLY : manual ? MANUAL : DETECTED;
  const step = steps[Math.min(index, steps.length - 1)]!;
  const last = index >= steps.length - 1;

  return (
    <aside
      aria-label="How to review this sheet"
      className="absolute bottom-3 left-3 z-10 w-[320px] max-w-[calc(100%-1.5rem)] rounded-md border border-line bg-surface shadow-popover duration-base animate-in fade-in-0 slide-in-from-bottom-1"
    >
      <div className="flex items-center justify-between gap-2 border-b border-line py-2 pl-4 pr-2">
        <h2 className="text-xs font-medium text-ink-subtle">
          {readOnly
            ? 'Viewing a sheet'
            : manual
              ? 'Taking off a scanned sheet'
              : 'Reviewing a sheet'}
          <span className="num">
            {' '}
            · {index + 1} of {steps.length}
          </span>
        </h2>
        <IconButton label="Close tips" icon={<X />} size="sm" tooltip={false} onClick={dismiss} />
      </div>
      <div key={index} className="px-4 pb-3 pt-3 duration-fast animate-in fade-in-0">
        <h3 className="text-sm font-semibold text-ink">{step.title}</h3>
        <p className="mt-1 text-sm leading-6 text-ink-muted">{step.body}</p>
      </div>
      <div className="flex items-center justify-between gap-2 px-4 pb-3">
        <div className="flex items-center gap-1.5" aria-hidden="true">
          {steps.map((_, i) => (
            <span
              key={i}
              className={cn(
                'size-1.5 rounded-full transition-colors duration-fast',
                i === index ? 'bg-accent' : 'bg-line-strong',
              )}
            />
          ))}
        </div>
        <div className="flex items-center gap-2">
          {index > 0 ? (
            <Button size="sm" variant="ghost" onClick={() => setIndex((i) => i - 1)}>
              Back
            </Button>
          ) : (
            <span className="text-xs text-ink-subtle">
              <Kbd>?</Kbd> all shortcuts
            </span>
          )}
          {last ? (
            <Button size="sm" variant="primary" onClick={dismiss}>
              Got it
            </Button>
          ) : (
            <Button size="sm" variant="primary" onClick={() => setIndex((i) => i + 1)}>
              Next
            </Button>
          )}
        </div>
      </div>
    </aside>
  );
}
