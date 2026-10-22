/**
 * Viewer header: back to the project, sheet identity and navigation, the review counter that
 * drives the review loop, the scale chip, "Mark sheet reviewed" and re-analysis.
 */
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Eye,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useReanalyzeSheet, useSheets, useUpdateSheet } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import {
  Badge,
  Button,
  buttonClasses,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
  IconButton,
  Kbd,
  Popover,
  PopoverContent,
  PopoverTrigger,
  ProgressBar,
  Tooltip,
} from '@/components/ui';
import { formatInteger } from '@/lib/format';
import { cn } from '@/lib/cn';

import { scaleNeedsAttention, scaleShortText } from '../lib/measure';
import { adjacentSheets } from '../lib/sheetNav';
import { groupSheets, SHEET_GROUPS } from '@/features/projects/sheetModel';
import { ScaleCard } from '../inspector/ScaleCard';
import { useViewerModel, useViewerServices } from '../state/context';
import { useJobProgress } from '../state/useJobProgress';

export interface SheetNav {
  /** Where "back" goes (the project's sheet list). */
  backHref: string;
  /** URL of another sheet in the same project. */
  sheetHref: (sheetId: string) => string;
}

const sheetLabel = (s: Pick<SheetOut, 'sheet_number' | 'page_index'>) =>
  s.sheet_number ?? `Page ${s.page_index + 1}`;

function SheetSwitcher({ sheet, nav }: { sheet: SheetOut; nav: SheetNav }) {
  const navigate = useNavigate();
  const { data: sheets = [] } = useSheets(sheet.project_id);
  const { prev, next } = adjacentSheets(sheets, sheet.id);
  const groups = groupSheets(sheets);

  return (
    <div className="flex min-w-0 items-center gap-1">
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
            className="focus-ring flex min-w-0 items-center gap-2 rounded px-2 py-1 text-left hover:bg-muted"
          >
            <span className="num shrink-0 text-base font-semibold text-ink">
              {sheetLabel(sheet)}
            </span>
            {sheet.title ? (
              <span className="hidden min-w-0 truncate text-sm text-ink-muted md:inline">
                {sheet.title}
              </span>
            ) : null}
            <ChevronDown className="size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-[min(480px,70vh)] w-80 overflow-y-auto">
          {SHEET_GROUPS.map((group) => {
            const list = groups[group.key];
            if (list.length === 0) return null;
            return (
              <DropdownMenuGroup key={group.key}>
                <DropdownMenuLabel>{group.title}</DropdownMenuLabel>
                {list.map((s) => (
                  <DropdownMenuItem
                    key={s.id}
                    onSelect={() => navigate(nav.sheetHref(s.id))}
                    icon={
                      s.id === sheet.id ? (
                        <Check className="text-accent" />
                      ) : s.reviewed ? (
                        <CircleCheck className="text-success" />
                      ) : (
                        <span className="size-4" />
                      )
                    }
                    shortcut={
                      s.counts.pipes > 0 ? (
                        <span className="num text-xs">{formatInteger(s.counts.pipes)} pipes</span>
                      ) : undefined
                    }
                  >
                    <span className="num font-medium">{sheetLabel(s)}</span>
                    {s.title ? <span className="ml-2 text-ink-muted">{s.title}</span> : null}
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
  const { actions } = useViewerServices();
  const { reviewQueue, detail } = useViewerModel();
  const n = reviewQueue.length;
  const empty = detail.pipes.length + detail.fittings.length + detail.fixtures.length === 0;
  if (n === 0 && empty) return null;
  if (n === 0) {
    return (
      <span className="flex h-8 items-center gap-1.5 rounded px-2.5 text-sm font-medium text-success-fg">
        <CircleCheck className="size-4" aria-hidden="true" />
        Nothing to review
      </span>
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
        className="focus-ring flex h-8 items-center gap-2 rounded border border-warning/40 bg-warning-subtle px-3 text-sm font-medium text-warning-fg transition-colors duration-100 hover:border-warning/70"
      >
        <span aria-hidden="true" className="size-2 rounded-full bg-[#D97706]" />
        Needs review
        <span className="num rounded bg-surface/80 px-1.5 text-xs font-semibold">
          {formatInteger(n)}
        </span>
        <ChevronRight className="-mr-1 size-4" aria-hidden="true" />
      </button>
    </Tooltip>
  );
}

function ScaleChip({ sheet }: { sheet: SheetOut }) {
  const [open, setOpen] = useState(false);
  const text = scaleShortText(sheet);
  const warn = scaleNeedsAttention(sheet);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            buttonClasses({ variant: 'secondary', size: 'sm' }),
            'num',
            warn && 'border-warning/50 text-warning-fg',
          )}
          aria-label={`Scale: ${text ?? 'not set'}${warn ? ', needs attention' : ''}`}
        >
          {warn ? <AlertTriangle className="text-warning" aria-hidden="true" /> : null}
          {text ?? 'Set scale'}
          {text && (sheet.scale.source === 'measured' || sheet.scale.source === 'inferred') ? (
            <span className="font-normal text-ink-subtle">
              {sheet.scale.source === 'inferred' ? 'Estimated' : 'Measured'}
            </span>
          ) : null}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80" aria-label="Sheet scale">
        <ScaleCard sheet={sheet} onDone={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

function ReanalyzeMenu({ sheet }: { sheet: SheetOut }) {
  const { store } = useViewerServices();
  const reanalyze = useReanalyzeSheet(sheet.project_id);
  const job = useJobProgress();
  const [confirmFresh, setConfirmFresh] = useState(false);
  const busy = job.active || reanalyze.isPending || sheet.status === 'analyzing';

  const run = (keepReviewed: boolean) =>
    reanalyze.mutateAsync(
      { sheetId: sheet.id, request: { keep_reviewed: keepReviewed } },
      { onSuccess: (j) => store.set({ jobId: j.id }) },
    );

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            size="sm"
            variant="ghost"
            loading={busy}
            rightIcon={<ChevronDown />}
            disabled={sheet.is_raster && !sheet.has_vector}
          >
            {busy ? 'Analyzing' : 'Re-analyze'}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-72">
          <DropdownMenuItem
            icon={<RefreshCw />}
            onSelect={() => void run(true).catch(() => undefined)}
          >
            <span className="flex flex-col">
              <span>Re-analyze, keep my edits</span>
              <span className="text-xs text-ink-subtle">
                Verified, edited and drawn items stay.
              </span>
            </span>
          </DropdownMenuItem>
          <DropdownMenuItem icon={<RotateCcw />} danger onSelect={() => setConfirmFresh(true)}>
            Start over from detection…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={confirmFresh}
        onOpenChange={setConfirmFresh}
        title="Start over from detection?"
        description="Everything on this sheet is replaced by a fresh automatic detection, including items you verified, edited or drew by hand."
        confirmLabel="Start over"
        tone="danger"
        onConfirm={() => run(false)}
      />
    </>
  );
}

export function ViewerHeader({ nav }: { nav: SheetNav }) {
  const { detail } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const sheet = detail.sheet;
  const updateSheet = useUpdateSheet(sheet.project_id);
  const job = useJobProgress();

  return (
    <header className="relative flex h-12 shrink-0 items-center gap-3 border-b border-line bg-surface px-3">
      <Link
        to={nav.backHref}
        aria-label="Back to sheets"
        className={buttonClasses({ variant: 'ghost', size: 'sm', className: 'shrink-0' })}
      >
        <ArrowLeft aria-hidden="true" />
        <span className="max-sm:hidden">Sheets</span>
      </Link>
      <span aria-hidden="true" className="h-5 w-px shrink-0 bg-line" />
      <SheetSwitcher sheet={sheet} nav={nav} />

      <div className="ml-auto flex shrink-0 items-center gap-2">
        <ReviewButton />
        <ScaleChip sheet={sheet} />
        {readOnly ? (
          <>
            {sheet.reviewed ? (
              <span className="flex h-8 items-center gap-1.5 px-1 text-sm text-success-fg">
                <CircleCheck className="size-4" aria-hidden="true" />
                <span className="max-md:hidden">Sheet reviewed</span>
              </span>
            ) : null}
            <Badge tone="neutral" outline icon={<Eye />}>
              View only
            </Badge>
          </>
        ) : (
          <>
            <Button
              size="sm"
              variant={sheet.reviewed ? 'secondary' : 'ghost'}
              aria-pressed={sheet.reviewed}
              leftIcon={sheet.reviewed ? <CircleCheck className="text-success" /> : <Check />}
              onClick={() =>
                updateSheet.mutate({ sheetId: sheet.id, patch: { reviewed: !sheet.reviewed } })
              }
              className={cn(sheet.reviewed && 'border-success/40 text-success-fg')}
            >
              <span className="max-md:hidden">
                {sheet.reviewed ? 'Sheet reviewed' : 'Mark sheet reviewed'}
              </span>
            </Button>
            <ReanalyzeMenu sheet={sheet} />
          </>
        )}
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
