/**
 * A short "how to review a sheet" card shown the first time someone opens the viewer (and
 * again from the help button). Dismissal is remembered in this browser.
 */
import { X } from 'lucide-react';
import { useState } from 'react';

import { Button, IconButton, Kbd } from '@/components/ui';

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

/** Steps for a sheet with automatic detection. */
function DetectedSteps() {
  return (
    <ol className="flex list-decimal flex-col gap-1.5 pl-4 marker:text-ink-subtle">
      <li>
        Pipe, fittings and fixtures found on the drawing are drawn over it in each system’s color.
      </li>
      <li>
        Click <span className="font-medium text-ink">Needs review</span> (or press <Kbd>N</Kbd>) to
        go to each item that needs a look. Fix the system or size on the right, then press{' '}
        <Kbd>↵</Kbd> to verify it.
      </li>
      <li>
        Missed something? Use <span className="font-medium text-ink">Draw pipe</span> (<Kbd>P</Kbd>)
        or <span className="font-medium text-ink">Count fixture</span> (<Kbd>C</Kbd>) in the toolbar
        on the left.
      </li>
      <li>
        When the sheet looks right, click{' '}
        <span className="font-medium text-ink">Mark sheet reviewed</span>.
      </li>
    </ol>
  );
}

/** A view-only account: look, measure, follow the history. */
function ViewOnlySteps() {
  return (
    <ol className="flex list-decimal flex-col gap-1.5 pl-4 marker:text-ink-subtle">
      <li>
        Pipe, fittings and fixtures found on the drawing are drawn over it in each system’s color.
      </li>
      <li>
        Click an item to see its system, size, review state and history on the right. Click{' '}
        <span className="font-medium text-ink">Needs review</span> (or press <Kbd>N</Kbd>) to step
        through the items still to be checked.
      </li>
      <li>
        Use <span className="font-medium text-ink">Measure</span> (<Kbd>M</Kbd>) to check a length.
        Your account is view-only, so nothing you do here changes the takeoff.
      </li>
    </ol>
  );
}

/** Steps for an image-only sheet, taken off by hand. */
function ManualSteps() {
  return (
    <ol className="flex list-decimal flex-col gap-1.5 pl-4 marker:text-ink-subtle">
      <li>
        Set the scale: calibrate from a known dimension (<Kbd>K</Kbd>). Scanned 11×17 sets are often
        half-size, so the printed scale may be 2× off.
      </li>
      <li>
        Choose <span className="font-medium text-ink">Draw pipe</span> (<Kbd>P</Kbd>), pick the
        system and size, and click along each run. Double-click to finish.
      </li>
      <li>
        Choose <span className="font-medium text-ink">Count fixture</span> (<Kbd>C</Kbd>) and click
        each fixture.
      </li>
      <li>
        When you’re done, click <span className="font-medium text-ink">Mark sheet reviewed</span>.
      </li>
    </ol>
  );
}

export function FirstRunHints() {
  const { detail } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const [open, setOpen] = useState(() => !readDismissed());
  if (!open) return null;

  const dismiss = () => {
    writeDismissed();
    setOpen(false);
  };
  const manual = detail.sheet.is_raster && !detail.sheet.has_vector;

  return (
    <aside
      aria-label="How to review this sheet"
      className="absolute bottom-4 left-4 z-10 w-[340px] max-w-[calc(100%-2rem)] rounded-md border border-line bg-surface p-4 text-xs text-ink-muted shadow-popover"
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">
          {readOnly
            ? 'Viewing a sheet'
            : manual
              ? 'Taking off a scanned sheet'
              : 'Reviewing a sheet'}
        </h2>
        <IconButton label="Close" icon={<X />} size="sm" tooltip={false} onClick={dismiss} />
      </div>
      {readOnly ? <ViewOnlySteps /> : manual ? <ManualSteps /> : <DetectedSteps />}
      <div className="mt-3 flex items-center justify-between gap-2">
        <span className="text-ink-subtle">
          Press <Kbd>?</Kbd> for all shortcuts.
        </span>
        <Button size="sm" variant="primary" onClick={dismiss}>
          Got it
        </Button>
      </div>
    </aside>
  );
}
