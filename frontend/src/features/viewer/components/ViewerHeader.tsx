/**
 * Viewer header: back to the sheet list, sheet identity and navigation, the review counter
 * that drives the review loop, the scale chip, "Mark sheet reviewed" (the primary action
 * once nothing is left to review) and a "More" menu with re-analysis and shortcuts.
 */
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Eye,
  Keyboard,
  MoreHorizontal,
  RefreshCw,
  RotateCcw,
  TriangleAlert,
} from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { resolveApiUrl } from '@/api/client';
import { useReanalyzeSheet, useSheets, useUpdateSheet } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import {
  Badge,
  Button,
  buttonClasses,
  ConfirmDialog,
  CountBadge,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  IconButton,
  Kbd,
  Popover,
  PopoverContent,
  PopoverTrigger,
  ProgressBar,
  StatusBadge,
  toast,
  Tooltip,
} from '@/components/ui';
import { formatInteger } from '@/lib/format';
import { prefersReducedMotion } from '@/lib/motion';
import { sheetLabel } from '@/lib/sheetLabel';
import { cn } from '@/lib/cn';

import {
  isNotToScaleSheet,
  scaleMatters,
  scaleNeedsAttention,
  scaleShortText,
} from '../lib/measure';
import { adjacentSheets } from '../lib/sheetNav';
import { displayTitle } from '../lib/text';
import { groupSheets, needsReview, SHEET_GROUPS } from '@/features/projects/sheetModel';
import { ScaleCard } from '../inspector/ScaleCard';
import { SCALE_SECTION_ID } from '../inspector/SheetPanel';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { useJobProgress } from '../state/useJobProgress';

export interface SheetNav {
  /** Where "back" goes (the project's sheet list). */
  backHref: string;
  /** History state for "back": the Sheets tab scrolls to and focuses this sheet's card. */
  backState?: { fromSheet: string };
  /** URL of another sheet in the same project. */
  sheetHref: (sheetId: string) => string;
}

/**
 * A small picture of the sheet in the switcher: the Sheets grid's thumbnail (same URL, so it is
 * usually cached already), loaded lazily as the list scrolls. A blank tile if it can't load.
 */
function SwitcherThumb({ sheet }: { sheet: SheetOut }) {
  const [failed, setFailed] = useState(false);
  return (
    <span
      aria-hidden="true"
      className="flex h-8 w-12 shrink-0 items-center justify-center overflow-hidden rounded-sm border border-line bg-surface"
    >
      {failed ? null : (
        <img
          src={resolveApiUrl(sheet.thumb_url)}
          alt=""
          width={48}
          height={32}
          loading="lazy"
          decoding="async"
          draggable={false}
          onError={() => setFailed(true)}
          className="size-full object-contain"
        />
      )}
    </span>
  );
}

function SheetSwitcher({ sheet, nav }: { sheet: SheetOut; nav: SheetNav }) {
  const navigate = useNavigate();
  const { data: sheets = [] } = useSheets(sheet.project_id);
  const { prev, next } = adjacentSheets(sheets, sheet.id);
  const groups = groupSheets(sheets);

  return (
    <div className="flex min-w-0 items-center gap-0.5">
      <IconButton
        label={prev ? `Previous sheet: ${sheetLabel(prev)}` : 'Previous sheet'}
        shortcut={<Kbd>[</Kbd>}
        icon={<ChevronLeft />}
        size="sm"
        disabled={!prev}
        onClick={() => prev && navigate(nav.sheetHref(prev.id))}
      />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={`Sheet ${sheetLabel(sheet)}${sheet.title ? `, ${displayTitle(sheet.title)}` : ''}. Switch sheet`}
            title={sheet.title ?? undefined}
            className="focus-ring flex h-8 min-w-0 items-center gap-2 rounded px-2 text-left transition-colors duration-fast hover:bg-muted data-[state=open]:bg-muted"
          >
            <span className="num shrink-0 text-sm font-semibold text-ink">{sheetLabel(sheet)}</span>
            {sheet.title ? (
              <span className="hidden min-w-0 truncate text-sm font-medium text-ink-muted md:inline">
                {displayTitle(sheet.title)}
              </span>
            ) : null}
            <ChevronDown className="size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-[min(480px,70vh)] w-96 overflow-y-auto">
          {SHEET_GROUPS.map((group) => {
            const list = groups[group.key];
            if (list.length === 0) return null;
            return (
              <DropdownMenuGroup key={group.key}>
                <DropdownMenuLabel>{group.title}</DropdownMenuLabel>
                {list.map((s) => (
                  <DropdownMenuItem
                    key={s.id}
                    className="h-11"
                    onSelect={() => navigate(nav.sheetHref(s.id))}
                    icon={
                      s.id === sheet.id ? (
                        <Check className="text-accent" />
                      ) : s.reviewed ? (
                        <CircleCheck className="text-success" aria-label="Reviewed" />
                      ) : (
                        <span className="size-4" />
                      )
                    }
                    shortcut={
                      s.counts.pipes > 0 ? (
                        <span className="num text-xs">
                          {formatInteger(s.counts.pipes)} {s.counts.pipes === 1 ? 'pipe' : 'pipes'}
                        </span>
                      ) : undefined
                    }
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <SwitcherThumb sheet={s} />
                      <span className="flex min-w-0 items-baseline gap-2">
                        <span className="num shrink-0 font-medium">{sheetLabel(s)}</span>
                        {s.title ? (
                          <span className="truncate text-ink-muted">{displayTitle(s.title)}</span>
                        ) : null}
                      </span>
                    </span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuGroup>
            );
          })}
          {sheets.length === 0 ? (
            <p className="px-2 py-1.5 text-sm text-ink-subtle">Loading sheets…</p>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      <IconButton
        label={next ? `Next sheet: ${sheetLabel(next)}` : 'Next sheet'}
        shortcut={<Kbd>]</Kbd>}
        icon={<ChevronRight />}
        size="sm"
        disabled={!next}
        onClick={() => next && navigate(nav.sheetHref(next.id))}
      />
    </div>
  );
}

function ReviewButton() {
  const { actions, readOnly = false } = useViewerServices();
  const { reviewQueue, detail } = useViewerModel();
  const n = reviewQueue.length;
  const empty = detail.pipes.length + detail.fittings.length + detail.fixtures.length === 0;
  if (n === 0 && empty) return null;
  if (n === 0) {
    return (
      <span className="flex h-8 items-center gap-1.5 px-1 text-sm font-medium text-success-fg">
        <CircleCheck className="size-4 text-success" aria-hidden="true" />
        <span className="max-md:hidden">Nothing to review</span>
      </span>
    );
  }
  if (readOnly) {
    // A view-only account can't review: a plain count, not a call to action (N still steps).
    return (
      <Tooltip content="Press N to go to each one" shortcut={<Kbd>N</Kbd>}>
        <span className="flex h-8 items-center gap-1.5 px-1 text-sm text-ink-muted">
          <span aria-hidden="true" className="size-2 rounded-full bg-review" />
          <span className="num">{n}</span> {n === 1 ? 'needs' : 'need'} review
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content="Go to the next item that needs review" shortcut={<Kbd>N</Kbd>}>
      <button
        type="button"
        onClick={(e) => {
          actions.stepReview(1);
          // After a mouse click, Enter should verify the item (not step again): drop focus.
          if (e.detail > 0) e.currentTarget.blur();
        }}
        className="focus-ring flex h-8 items-center gap-2 rounded border border-warning/30 bg-warning-subtle pl-2.5 pr-1.5 text-sm font-medium text-warning-fg shadow-xs transition-colors duration-fast hover:border-warning/60 active:bg-warning-subtle/60"
      >
        <span aria-hidden="true" className="size-2 rounded-full bg-review" />
        Needs review
        <CountBadge
          count={n}
          tone="warning"
          className="bg-surface ring-1 ring-inset ring-warning/20"
        />
        <ChevronRight className="size-4 text-warning" aria-hidden="true" />
      </button>
    </Tooltip>
  );
}

/**
 * The sheet's scale. With nothing selected the inspector already shows the Scale section, so
 * the chip brings that into view instead of opening a second copy; otherwise a popover.
 */
function ScaleChip({ sheet }: { sheet: SheetOut }) {
  const [open, setOpen] = useState(false);
  // Nothing selected: the inspector is the sheet panel, Scale section included.
  const sheetPanelShown = useViewer((s) => s.selection.size === 0);
  const notToScale = isNotToScaleSheet(sheet);
  const text = scaleShortText(sheet) ?? (notToScale ? 'Not to scale' : null);
  // Amber only where the scale matters (in the takeoff, or measured): it then points at the
  // inspector's one scale callout. A legend or cover sheet gets a plain chip.
  const warn = scaleMatters(sheet) && scaleNeedsAttention(sheet);
  const viewWarn = warn && !sheet.scale.warning && Boolean(text);
  const source =
    text && !notToScale && (sheet.scale.source === 'measured' || sheet.scale.source === 'inferred')
      ? sheet.scale.source === 'inferred'
        ? 'Estimated'
        : 'Measured'
      : null;

  const showSection = () => {
    const section = document.getElementById(SCALE_SECTION_ID);
    if (!section) return false;
    // Scroll only the inspector's own list (scrollIntoView would also move the full-screen
    // workspace, which must stay put).
    const list = section.parentElement;
    if (list) {
      const top =
        list.scrollTop + section.getBoundingClientRect().top - list.getBoundingClientRect().top;
      list.scrollTo?.({ top, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    }
    section.focus({ preventScroll: true });
    return true;
  };

  const chip = (
    <button
      type="button"
      className={cn(
        buttonClasses({ variant: 'secondary', size: 'sm' }),
        warn && 'border-warning/40 bg-warning-subtle/50 text-warning-fg hover:bg-warning-subtle',
      )}
      // The words on the chip first (WCAG 2.5.3), then what they are and the warning.
      aria-label={`${text ?? 'Set scale'}${source ? ` ${source}` : ''}, sheet scale${
        viewWarn ? ', a view’s scale needs attention' : warn ? ', needs attention' : ''
      }`}
      aria-controls={sheetPanelShown ? SCALE_SECTION_ID : undefined}
      onClick={sheetPanelShown ? () => void showSection() : undefined}
    >
      {warn ? <TriangleAlert className="text-warning" aria-hidden="true" /> : null}
      {text ?? 'Set scale'}
      {source ? <span className="font-normal text-ink-subtle">{source}</span> : null}
    </button>
  );

  // The Scale section is on screen in the inspector: bring it into view rather than open a
  // second copy of it.
  if (sheetPanelShown) return chip;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{chip}</PopoverTrigger>
      <PopoverContent
        align="end"
        className="max-h-[min(640px,80vh)] w-80 overflow-y-auto"
        aria-label="Sheet scale"
      >
        <ScaleCard sheet={sheet} onDone={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

/**
 * "⋯": re-analysis (rare, and starting over is destructive) and the shortcuts sheet. The
 * re-analysis wording matches the sheet card's menu on the Sheets tab.
 */
function MoreMenu({ sheet, readOnly }: { sheet: SheetOut; readOnly: boolean }) {
  const { store } = useViewerServices();
  const reanalyze = useReanalyzeSheet(sheet.project_id);
  const job = useJobProgress();
  const [confirm, setConfirm] = useState<'keep' | 'fresh' | null>(null);
  const busy = job.active || reanalyze.isPending || sheet.status === 'analyzing';
  const canReanalyze = !readOnly && !(sheet.is_raster && !sheet.has_vector);

  const run = (keepReviewed: boolean) =>
    reanalyze.mutateAsync(
      { sheetId: sheet.id, request: { keep_reviewed: keepReviewed } },
      { onSuccess: (j) => store.set({ jobId: j.id }) },
    );

  const shortcuts = (
    <DropdownMenuItem
      icon={<Keyboard />}
      shortcut={<Kbd>?</Kbd>}
      onSelect={() => store.set({ helpOpen: true })}
    >
      Keyboard shortcuts
    </DropdownMenuItem>
  );

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton label="More actions" icon={<MoreHorizontal />} />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-60">
          {canReanalyze ? (
            <>
              <DropdownMenuItem
                icon={<RefreshCw />}
                disabled={busy}
                onSelect={() => setConfirm('keep')}
              >
                {busy ? 'Re-analyzing…' : 'Re-analyze sheet…'}
              </DropdownMenuItem>
              {shortcuts}
              <DropdownMenuSeparator />
              <DropdownMenuItem
                icon={<RotateCcw />}
                danger
                disabled={busy}
                onSelect={() => setConfirm('fresh')}
              >
                Start over from detection…
              </DropdownMenuItem>
            </>
          ) : (
            shortcuts
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={confirm === 'keep'}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Re-analyze ${sheetLabel(sheet)}?`}
        description="Detection runs again on this sheet. Your corrections and items you marked verified are kept."
        confirmLabel="Re-analyze sheet"
        onConfirm={() => run(true)}
      />
      <ConfirmDialog
        open={confirm === 'fresh'}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="Start over from detection?"
        description="Everything on this sheet is replaced by a fresh automatic detection, including items you verified, edited or drew by hand. This can’t be undone."
        confirmLabel="Start over"
        tone="danger"
        onConfirm={() => run(false)}
      />
    </>
  );
}

/**
 * The next takeoff sheet to review after this one, in the Sheets tab's order (plumbing,
 * mechanical, other), and how many are left besides this one.
 */
function useNextToReview(sheet: SheetOut): { next: SheetOut | null; left: number } {
  const { data: sheets = [] } = useSheets(sheet.project_id);
  const g = groupSheets(sheets);
  const left = [...g.plumbing, ...g.mechanical, ...g.other].filter(
    (s) => s.id !== sheet.id && needsReview(s),
  );
  return { next: left[0] ?? null, left: left.length };
}

export function ViewerHeader({ nav }: { nav: SheetNav }) {
  const { detail, reviewQueue } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const sheet = detail.sheet;
  const updateSheet = useUpdateSheet(sheet.project_id);
  const job = useJobProgress();
  const navigate = useNavigate();
  const { next, left } = useNextToReview(sheet);
  // Once nothing is left to review, marking the sheet reviewed is the next step (on a sheet
  // in the takeoff: a legend or cover sheet left out has no next step to lead with).
  const ready = reviewQueue.length === 0 && !sheet.reviewed && sheet.included;
  const nextHref = next ? `${nav.sheetHref(next.id)}?review=1` : null;

  // Marking reviewed says what is next (no confirm, no auto-advance); unmarking is silent.
  const toggleReviewed = () => {
    if (sheet.reviewed) {
      updateSheet.mutate({ sheetId: sheet.id, patch: { reviewed: false } });
      return;
    }
    const open = reviewQueue.length;
    const sheetsLeft = `${formatInteger(left)} ${left === 1 ? 'sheet' : 'sheets'} left to review`;
    updateSheet.mutate(
      { sheetId: sheet.id, patch: { reviewed: true } },
      {
        onSuccess: () => {
          const description =
            open > 0
              ? `${formatInteger(open)} ${open === 1 ? 'item still needs' : 'items still need'} review. ${sheetsLeft}.`
              : nextHref
                ? sheetsLeft
                : 'Every takeoff sheet is reviewed';
          toast.success('Sheet reviewed', description, {
            action: nextHref
              ? { label: 'Review next sheet', onClick: () => void navigate(nextHref) }
              : {
                  label: 'View takeoff',
                  onClick: () => void navigate(`/projects/${sheet.project_id}/takeoff`),
                },
          });
        },
      },
    );
  };

  return (
    <header className="relative flex h-[52px] shrink-0 items-center gap-2 border-b border-line bg-surface px-3">
      <Link
        to={nav.backHref}
        state={nav.backState}
        aria-label="Back to sheets"
        className={buttonClasses({ variant: 'ghost', size: 'sm', className: 'shrink-0' })}
      >
        <ArrowLeft aria-hidden="true" />
        <span className="max-sm:hidden">Sheets</span>
      </Link>
      <span aria-hidden="true" className="mx-1 h-5 w-px shrink-0 bg-line" />
      {/* The page's heading; the sheet switcher shows the same words. RouteAnnouncer focuses it
          when the viewer opens (not between sheets), so a screen reader starts here and Tab
          goes on to the sheet switcher. */}
      <h1 className="sr-only" data-route-heading>
        {sheetLabel(sheet)}
        {sheet.title ? ` ${displayTitle(sheet.title)}` : ''}
      </h1>
      <SheetSwitcher sheet={sheet} nav={nav} />

      <div className="ml-auto flex shrink-0 items-center gap-2">
        {job.active ? (
          <StatusBadge status="analyzing" role="status">
            Re-analyzing
          </StatusBadge>
        ) : null}
        <ReviewButton />
        <ScaleChip sheet={sheet} />
        <span aria-hidden="true" className="mx-1 h-5 w-px shrink-0 bg-line" />
        {readOnly ? (
          <>
            {sheet.reviewed ? (
              <span className="flex h-8 items-center gap-1.5 px-1 text-sm text-success-fg">
                <CircleCheck className="size-4 text-success" aria-hidden="true" />
                <span className="max-md:hidden">Sheet reviewed</span>
              </span>
            ) : null}
            <Badge tone="neutral" outline icon={<Eye />}>
              View only
            </Badge>
          </>
        ) : (
          <Button
            size="sm"
            variant={ready ? 'primary' : 'secondary'}
            aria-pressed={sheet.reviewed}
            leftIcon={sheet.reviewed ? <CircleCheck className="text-success" /> : <Check />}
            onClick={toggleReviewed}
            className={cn(
              sheet.reviewed &&
                'border-success/30 bg-success-subtle text-success-fg hover:bg-success-subtle',
            )}
            title={sheet.reviewed ? 'Click to mark the sheet not reviewed' : undefined}
          >
            <span className="max-md:hidden">
              {sheet.reviewed ? 'Sheet reviewed' : 'Mark sheet reviewed'}
            </span>
          </Button>
        )}
        {!readOnly && sheet.reviewed && next && nextHref ? (
          <Tooltip content={`Opens ${sheetLabel(next)}`}>
            <Link
              to={nextHref}
              className={buttonClasses({ variant: 'secondary', size: 'sm', className: 'shrink-0' })}
            >
              <span className="max-lg:hidden">Review next sheet</span>
              <ChevronRight aria-hidden="true" />
              <span className="sr-only lg:hidden">Review next sheet: {sheetLabel(next)}</span>
            </Link>
          </Tooltip>
        ) : null}
        <MoreMenu sheet={sheet} readOnly={readOnly} />
      </div>

      {job.active ? (
        <div className="absolute inset-x-0 bottom-0 translate-y-1/2">
          <ProgressBar
            size="sm"
            value={job.progress > 0 ? job.progress : null}
            label="Re-analyzing sheet"
          />
        </div>
      ) : null}
    </header>
  );
}
