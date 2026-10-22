/**
 * A short "how to review a sheet" walkthrough shown the first time someone opens the viewer,
 * one step at a time next to the tool rail. A step moves on by itself once its action is
 * done (an item selected, N pressed, a pipe drawn); after the first edit the card folds into
 * a small Tips pill so it stays off the drawing. The step, the fold and the dismissal are
 * remembered in this browser.
 */
import { ChevronDown, Lightbulb, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import { Button, IconButton, Kbd } from '@/components/ui';
import { cn } from '@/lib/cn';

import { focusDrawing } from '../lib/focus';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { useUndoSnapshot } from '../state/useEditor';

const STORAGE_KEY = 'estimator.viewer.hints.v1';
const PROGRESS_KEY = 'estimator.viewer.hints.progress.v1';

/** Below this drawing width (px; a laptop at 200% zoom) the tips start folded. */
const NARROW_CANVAS = 900;

type TourKind = 'detected' | 'viewOnly' | 'manual';

interface Progress {
  /** Step reached in each tour. */
  step: Partial<Record<TourKind, number>>;
  /** Folded into the Tips pill. */
  collapsed: boolean;
}

function readProgress(): Progress {
  try {
    const raw = window.localStorage.getItem(PROGRESS_KEY);
    const parsed = raw ? (JSON.parse(raw) as Partial<Progress>) : null;
    return {
      step: parsed && typeof parsed.step === 'object' && parsed.step ? parsed.step : {},
      collapsed: parsed?.collapsed === true,
    };
  } catch {
    return { step: {}, collapsed: false };
  }
}

function writeProgress(progress: Progress): void {
  try {
    window.localStorage.setItem(PROGRESS_KEY, JSON.stringify(progress));
  } catch {
    // Storage unavailable: the tour starts over next time.
  }
}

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

/** What moves a step on by itself, once done. */
type Trigger = 'select' | 'review' | 'add' | 'scale' | 'pipe' | 'fixture';

interface Step {
  title: string;
  body: ReactNode;
  /** Done when this happens (the last step waits for Got it). */
  until?: Trigger;
}

/** A sheet with automatic detection. */
const DETECTED: readonly Step[] = [
  {
    title: 'Check what was found',
    until: 'select',
    body: (
      <>
        Pipe, fittings and fixtures found on the drawing are drawn over it in each system’s color.
        Click any item to see it on the right.
      </>
    ),
  },
  {
    title: 'Go through what needs review',
    until: 'review',
    body: (
      <>
        Click <B>Needs review</B> at the top, or press <Kbd>N</Kbd>, to go to each item that needs a
        look. Fix its system or size on the right (<Kbd>I</Kbd> takes you there), then press{' '}
        <Kbd>↵</Kbd> to verify it.
      </>
    ),
  },
  {
    title: 'Add what was missed',
    until: 'add',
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
    until: 'review',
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
    until: 'scale',
    body: (
      <>
        Calibrate from a known dimension (<Kbd>K</Kbd>). Scanned 11×17 sets are often half-size, so
        the printed scale may be 2× off.
      </>
    ),
  },
  {
    title: 'Draw the pipe',
    until: 'pipe',
    body: (
      <>
        Choose <B>Draw pipe</B> (<Kbd>P</Kbd>), pick the system and size, and click along each run.
        Double-click to finish.
      </>
    ),
  },
  {
    title: 'Count the fixtures',
    until: 'fixture',
    body: (
      <>
        Choose <B>Count fixture</B> (<Kbd>C</Kbd>) and click each fixture.
      </>
    ),
  },
  DETECTED[3]!,
];

/**
 * A value that changes when the step's action is done: the selection, the item the review
 * loop is on, the number of items added by hand, the sheet's scale.
 */
function useTriggers(): Record<Trigger, string> {
  const { detail } = useViewerModel();
  const selection = useViewer((s) => s.selection);
  const reviewKey = useViewer((s) => s.reviewKey);
  // The item `?review=1` opened on was picked for the person: it is not their first step.
  const autoKey = useViewer((s) => s.autoReviewKey);
  const auto = (key: string | null | undefined) => autoKey != null && key === autoKey;
  const manualPipes = detail.pipes.filter((p) => p.source === 'manual').length;
  const manualFixtures = detail.fixtures.filter((f) => f.source === 'manual').length;
  const manualFittings = detail.fittings.filter((f) => f.source === 'manual').length;
  return {
    select:
      selection.size === 0 || (selection.size === 1 && auto([...selection][0]))
        ? ''
        : [...selection].join(','),
    review: auto(reviewKey) ? '' : (reviewKey ?? ''),
    add: String(manualPipes + manualFixtures + manualFittings),
    scale: `${detail.sheet.scale.pts_per_ft ?? ''}/${detail.sheet.scale.source}`,
    pipe: String(manualPipes),
    fixture: String(manualFixtures),
  };
}

export function FirstRunHints() {
  const { detail } = useViewerModel();
  const { readOnly = false, editor } = useViewerServices();
  const [open, setOpen] = useState(() => !readDismissed());
  // The scanned-sheet tour ("Set the scale"…) where the sheet is taken off by hand: a scan,
  // or an analyzed sheet where nothing was found ("Check what was found" would point at
  // nothing).
  const sheet = detail.sheet;
  const analyzed = sheet.status !== 'pending' && sheet.status !== 'analyzing';
  const empty =
    analyzed && detail.pipes.length + detail.fittings.length + detail.fixtures.length === 0;
  const manual = (sheet.is_raster && !sheet.has_vector && sheet.included) || empty;
  const kind: TourKind = readOnly ? 'viewOnly' : manual ? 'manual' : 'detected';
  // Riser diagrams and details repeat what the plans count: nothing to learn there. A
  // view-only account on an empty sheet has nothing to follow either.
  const noTour =
    sheet.sheet_type === 'riser' || sheet.sheet_type === 'detail' || (readOnly && empty);
  const steps = kind === 'viewOnly' ? VIEW_ONLY : kind === 'manual' ? MANUAL : DETECTED;
  const [progress, setProgress] = useState(readProgress);
  const index = Math.min(Math.max(progress.step[kind] ?? 0, 0), steps.length - 1);
  const step = steps[index]!;
  const last = index >= steps.length - 1;
  // Folded: by choice (remembered), after the first edit here, or on a narrow drawing.
  const [narrow, setNarrow] = useState(false);
  const [expandedHere, setExpandedHere] = useState(false);
  const collapsed = progress.collapsed || (narrow && !expandedHere);

  const rootRef = useRef<HTMLDivElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  const pillRef = useRef<HTMLButtonElement>(null);
  /** Where focus goes after the next render (the control that had it went away). */
  const focusNext = useRef<'next' | 'pill' | null>(null);

  const update = (patch: Partial<Progress>) =>
    setProgress((p) => {
      const next = { ...p, ...patch };
      writeProgress(next);
      return next;
    });
  const goTo = (i: number) => update({ step: { ...progress.step, [kind]: i } });

  // Narrow drawing (200% zoom): start folded.
  useLayoutEffect(() => {
    const width = rootRef.current?.parentElement?.getBoundingClientRect().width ?? 0;
    if (width > 0 && width < NARROW_CANVAS) setNarrow(true);
  }, []);

  // A step's action done: move on. The value at the step's start is the baseline.
  const triggers = useTriggers();
  const signal = step.until ? triggers[step.until] : null;
  const baseline = useRef<{ kind: TourKind; index: number; signal: string | null } | null>(null);
  useEffect(() => {
    const b = baseline.current;
    if (!b || b.kind !== kind || b.index !== index) {
      baseline.current = { kind, index, signal };
      return;
    }
    if (signal === b.signal || last || !signal) return;
    // The next step takes its own baseline when it starts.
    baseline.current = null;
    setProgress((p) => {
      const next = { ...p, step: { ...p.step, [kind]: index + 1 } };
      writeProgress(next);
      return next;
    });
  }, [kind, index, signal, last]);

  // The first edit on this sheet folds the card into the pill (the person is under way).
  const { canUndo } = useUndoSnapshot(editor.undoStack);
  const startedWithUndo = useRef(canUndo);
  useEffect(() => {
    if (!canUndo || startedWithUndo.current) return;
    startedWithUndo.current = true;
    if (!progress.collapsed && !expandedHere) update({ collapsed: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on the first edit
  }, [canUndo]);

  useEffect(() => {
    const target = focusNext.current;
    focusNext.current = null;
    if (target === 'next') nextRef.current?.focus();
    if (target === 'pill') pillRef.current?.focus();
  });

  // A sheet left out of the takeoff (cover, legend, schedule) is not where reviewing is
  // learned: the tour waits for the first sheet in the takeoff.
  if (!open || !detail.sheet.included || noTour) return null;

  const holdsFocus = () => rootRef.current?.contains(document.activeElement) ?? false;
  const dismiss = () => {
    writeDismissed();
    // The card had focus (Close tips, Got it): the drawing takes it, not <body>.
    if (holdsFocus()) focusDrawing();
    setOpen(false);
  };
  const fold = () => {
    if (holdsFocus()) focusNext.current = 'pill';
    setExpandedHere(false);
    update({ collapsed: true });
  };
  const unfold = () => {
    focusNext.current = 'next';
    setExpandedHere(true);
    update({ collapsed: false });
  };
  const back = () => {
    // Back disappears on the first step: Next keeps the focus.
    if (index - 1 === 0) focusNext.current = 'next';
    goTo(index - 1);
  };
  const counter = (
    <span className="num">
      {index + 1} of {steps.length}
    </span>
  );

  return (
    <div ref={rootRef} className="absolute bottom-3 left-3 z-10 max-w-[calc(100%-1.5rem)]">
      {collapsed ? (
        <button
          ref={pillRef}
          type="button"
          onClick={unfold}
          aria-expanded={false}
          className="focus-ring flex h-8 items-center gap-1.5 rounded-full border border-line bg-surface pl-2.5 pr-3 text-xs font-medium text-ink-muted shadow-popover transition-colors duration-fast animate-in fade-in-0 hover:text-ink"
        >
          <Lightbulb className="size-3.5 text-accent" aria-hidden="true" />
          Tips
          <span className="font-normal text-ink-subtle">· {counter}</span>
        </button>
      ) : (
        <aside
          aria-label="How to review this sheet"
          className="w-[320px] max-w-full rounded-md border border-line bg-surface shadow-popover duration-base animate-in fade-in-0 slide-in-from-bottom-1"
        >
          <div className="flex items-center justify-between gap-2 border-b border-line py-1.5 pl-4 pr-1.5">
            <h2 className="flex items-center gap-1.5 text-xs font-medium text-ink-subtle">
              <Lightbulb className="size-3.5 text-accent" aria-hidden="true" />
              <span>
                Tips <span aria-hidden="true">·</span> Step {counter}
              </span>
            </h2>
            <div className="flex items-center">
              <IconButton
                label="Hide tips"
                icon={<ChevronDown />}
                size="sm"
                tooltip={false}
                aria-expanded={true}
                onClick={fold}
              />
              <IconButton
                label="Close tips"
                icon={<X />}
                size="sm"
                tooltip={false}
                onClick={dismiss}
              />
            </div>
          </div>
          <div key={index} className="px-4 pb-3 pt-3 duration-fast animate-in fade-in-0">
            <h3 className="text-sm font-semibold text-ink">{step.title}</h3>
            <p className="mt-1 text-sm leading-6 text-ink-muted">{step.body}</p>
          </div>
          <div className="flex items-center justify-between gap-2 px-4 pb-3">
            <span className="text-xs text-ink-subtle">
              <Kbd>?</Kbd> all shortcuts
            </span>
            <div className="flex items-center gap-2">
              {/* Same place on every step (no jump under the pointer); hidden on the first. */}
              <Button
                size="sm"
                variant="ghost"
                onClick={back}
                className={cn(index === 0 && 'invisible')}
                aria-hidden={index === 0 ? true : undefined}
                tabIndex={index === 0 ? -1 : undefined}
              >
                Back
              </Button>
              <Button
                ref={nextRef}
                size="sm"
                variant="primary"
                onClick={last ? dismiss : () => goTo(index + 1)}
              >
                {last ? 'Got it' : 'Next'}
              </Button>
            </div>
          </div>
        </aside>
      )}
    </div>
  );
}
