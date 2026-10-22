/**
 * One sheet in the Sheets grid, laid out like a drawing sheet: thumbnail on top, a title
 * block strip (title left, sheet number right), then counts, scale and the estimator's
 * controls (include in takeoff, reviewed, more actions).
 */
import {
  AlertTriangle,
  Check,
  Clock,
  FileImage,
  Files,
  FolderInput,
  ImageOff,
  MoreHorizontal,
  PencilLine,
  RotateCw,
  Ruler,
  SquareArrowOutUpRight,
} from 'lucide-react';
import { memo, useState } from 'react';
import { Link } from 'react-router-dom';

import { resolveApiUrl } from '@/api/client';
import { isSheetBusy } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import {
  Badge,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  IconButton,
  Skeleton,
  Spinner,
  Switch,
  Tooltip,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatInteger } from '@/lib/format';
import { referencePipeReasons } from '@/lib/referenceViews';
import { sheetTypeLabel } from '@/lib/systems';

import {
  hasCounts,
  scaleChip,
  sheetGroupKey,
  sheetLabel,
  sheetStatus,
  showImageOnlyBadge,
  type StatusInfo,
} from './sheetModel';

export interface SheetCardProps {
  sheet: SheetOut;
  /**
   * When another sheet has the same number (the set uploaded twice, a revision next to the
   * original): what tells this one apart, usually its file name.
   */
  source?: string;
  /** This sheet and another with its number are both included: the takeoff counts it twice. */
  countedTwice?: boolean;
  /** Viewer route for this sheet. */
  href: string;
  /** View-only accounts: show whether the sheet is included, with no controls to change it. */
  readOnly?: boolean;
  onIncludedChange: (sheet: SheetOut, included: boolean) => void;
  onReviewedChange: (sheet: SheetOut, reviewed: boolean) => void;
  onEdit: (sheet: SheetOut) => void;
  onReanalyze: (sheet: SheetOut) => void;
  /** List an "Other sheets" sheet under Plumbing or Mechanical. */
  onMoveToGroup: (sheet: SheetOut, group: 'plumbing' | 'mechanical') => void;
}

function StatusBadge({ status }: { status: StatusInfo }) {
  const icon =
    status.kind === 'analyzing' ? (
      <Spinner size="xs" />
    ) : status.kind === 'queued' ? (
      <Clock />
    ) : status.kind === 'image-only' ? (
      <FileImage />
    ) : status.kind === 'failed' ? (
      <AlertTriangle />
    ) : null;
  return (
    <Badge tone={status.tone} icon={icon}>
      {status.label}
    </Badge>
  );
}

function Thumbnail({ sheet }: { sheet: SheetOut }) {
  const [failed, setFailed] = useState(false);
  // One frame for every card, so rows line up whatever the sheet size (24x36, 22x34,
  // 11x17, portrait details); the drawing is fitted inside it.
  return (
    <div className="relative aspect-[3/2] overflow-hidden bg-white">
      {failed ? (
        <div className="flex size-full items-center justify-center text-ink-faint">
          <ImageOff className="size-6" aria-hidden="true" />
        </div>
      ) : (
        <img
          src={resolveApiUrl(sheet.thumb_url)}
          alt=""
          loading="lazy"
          decoding="async"
          draggable={false}
          onError={() => setFailed(true)}
          className="size-full object-contain"
        />
      )}
      {isSheetBusy(sheet) ? <div className="absolute inset-0 bg-surface/60" /> : null}
    </div>
  );
}

function CountsLine({ sheet }: { sheet: SheetOut }) {
  if (isSheetBusy(sheet)) return <Skeleton className="h-4 w-36" />;
  if (!hasCounts(sheet)) {
    const text =
      sheet.status === 'error'
        ? 'Analysis failed'
        : sheet.is_raster
          ? 'Take off by hand'
          : 'No automatic detection';
    return <span className="text-xs text-ink-subtle">{text}</span>;
  }
  const { pipes, fixtures, pipe_ft } = sheet.counts;
  // `|| 0`: a server without the split sends no existing_pipe_ft.
  const existing = sheet.counts.existing_pipe_ft || 0;
  // Pipe drawn for reference (an enlarged-plan area counted on another sheet, riser diagrams):
  // shown on the drawing, left out of this sheet's LF as in the takeoff.
  const reference = sheet.counts.reference_pipe_ft || 0;
  const referenceWhy = referencePipeReasons(sheet);
  return (
    <span className="flex items-baseline gap-4 whitespace-nowrap text-xs text-ink-muted">
      <span>
        <span className="num font-semibold text-ink">{formatInteger(pipes)}</span>{' '}
        {pipes === 1 ? 'pipe' : 'pipes'}
      </span>
      <span>
        <span className="num font-semibold text-ink">{formatInteger(fixtures)}</span>{' '}
        {fixtures === 1 ? 'fixture' : 'fixtures'}
      </span>
      <span>
        <span className="num font-semibold text-ink">{formatInteger(pipe_ft)}</span> LF
        {existing > 0 ? (
          <Tooltip content="Existing pipe, left out of the takeoff by default">
            <span className="num ml-1 text-ink-subtle">+{formatInteger(existing)} (E)</span>
          </Tooltip>
        ) : null}
        {reference >= 0.5 ? (
          <Tooltip
            content={
              referenceWhy.length > 0
                ? referenceWhy.join('. ')
                : 'Shown for reference, counted elsewhere'
            }
          >
            <span className="num ml-1 text-ink-subtle">+{formatInteger(reference)} ref</span>
          </Tooltip>
        ) : null}
      </span>
    </span>
  );
}

function ScaleChip({ sheet }: { sheet: SheetOut }) {
  const chip = scaleChip(sheet);
  return (
    <Tooltip content={chip.hint}>
      <span
        className={cn(
          'inline-flex h-5 max-w-full shrink-0 items-center gap-1 rounded border px-1.5 text-xs [&_svg]:size-3',
          chip.tone === 'warning'
            ? 'border-warning/30 bg-warning-subtle text-warning-fg'
            : chip.tone === 'muted'
              ? 'border-line bg-muted text-ink-muted'
              : 'border-line bg-surface text-ink-muted',
        )}
      >
        {chip.tone === 'warning' ? (
          <AlertTriangle aria-hidden="true" />
        ) : (
          <Ruler aria-hidden="true" />
        )}
        <span className="num truncate">{chip.label}</span>
        <span className="sr-only">. {chip.hint}</span>
      </span>
    </Tooltip>
  );
}

function WarningsBadge({ warnings }: { warnings: string[] }) {
  return (
    <Tooltip
      content={
        <ul className="flex list-disc flex-col gap-1 pl-4">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      }
    >
      <span>
        <Badge tone="warning" icon={<AlertTriangle />}>
          <span className="num">{warnings.length}</span>
          <span className="sr-only">
            {warnings.length === 1 ? ' warning' : ' warnings'}: {warnings.join(' ')}
          </span>
        </Badge>
      </span>
    </Tooltip>
  );
}

/** The file a sheet comes from, shown when its number is shared with another sheet. */
function SourceLine({
  label,
  source,
  countedTwice,
}: {
  label: string;
  source: string;
  countedTwice: boolean;
}) {
  const hint = countedTwice
    ? `Another sheet ${label} is included too, so the takeoff counts this sheet twice. Exclude the copy you don’t need.`
    : `Another sheet in this project is also numbered ${label}.`;
  return (
    <Tooltip content={hint}>
      <span
        className={cn(
          'flex min-w-0 items-center gap-1 text-2xs leading-4 [&_svg]:size-3 [&_svg]:shrink-0',
          countedTwice ? 'font-medium text-warning-fg' : 'text-ink-subtle',
        )}
      >
        {countedTwice ? <AlertTriangle aria-hidden="true" /> : <Files aria-hidden="true" />}
        <span className="truncate">{source}</span>
        <span className="sr-only">. {hint}</span>
      </span>
    </Tooltip>
  );
}

function SheetCardImpl({
  sheet,
  source,
  countedTwice = false,
  href,
  readOnly = false,
  onIncludedChange,
  onReviewedChange,
  onEdit,
  onReanalyze,
  onMoveToGroup,
}: SheetCardProps) {
  const status = sheetStatus(sheet);
  const number = sheetLabel(sheet);
  // Names for links and buttons: the file tells apart sheets that share a number.
  const label = source ? `${number} (${source})` : number;
  const busy = isSheetBusy(sheet);
  // Scale matters only where something is (or will be) measured.
  const showScale = sheetGroupKey(sheet) !== 'other' || hasCounts(sheet);
  // The scale chip's tooltip already says the scale warning: list it once.
  const warnings = sheet.warnings.filter(
    (w) => Boolean(w) && !(showScale && w === sheet.scale.warning),
  );
  // A scan traced from its image (has_vector) re-analyzes like a vector sheet.
  const canReanalyze = !busy && (!sheet.is_raster || sheet.has_vector);
  const inOther = sheetGroupKey(sheet) === 'other';

  return (
    <article
      aria-label={`Sheet ${label}`}
      className={cn(
        'flex flex-col overflow-hidden rounded-md border bg-surface transition-colors duration-100',
        'border-line hover:border-line-strong focus-within:border-line-strong',
        !sheet.included && 'bg-subtle',
      )}
    >
      <Link to={href} className="focus-ring group/link block rounded-t-md" title={`Open ${label}`}>
        <div className="relative border-b border-line">
          <Thumbnail sheet={sheet} />
          <div className="absolute left-2 top-2 flex flex-wrap gap-1">
            {sheet.sheet_type && sheet.sheet_type !== 'other' ? (
              <Badge outline>{sheetTypeLabel(sheet.sheet_type)}</Badge>
            ) : null}
            {status.kind !== 'ready' ? <StatusBadge status={status} /> : null}
            {showImageOnlyBadge(sheet) ? (
              <Badge tone="warning" icon={<FileImage />}>
                {sheet.has_vector ? 'Traced from scan' : 'Image-only'}
              </Badge>
            ) : null}
          </div>
          {sheet.reviewed ? (
            <Badge tone="success" icon={<Check />} className="absolute right-2 top-2">
              Reviewed
            </Badge>
          ) : null}
          <div className="absolute inset-x-2 bottom-2 flex items-end justify-between gap-2">
            {showScale ? <ScaleChip sheet={sheet} /> : <span />}
            {warnings.length > 0 && sheet.status !== 'skipped' ? (
              <WarningsBadge warnings={warnings} />
            ) : null}
          </div>
        </div>
        {/* Title block: title on the left, sheet number in its own box on the right. */}
        <div className="flex min-h-[52px] items-stretch border-b border-line">
          <div className="flex min-w-0 flex-1 flex-col justify-center gap-0.5 px-3 py-2">
            <p
              className={cn(
                source ? 'line-clamp-1' : 'line-clamp-2',
                'text-xs font-medium leading-4',
                sheet.title ? 'text-ink' : 'text-ink-subtle',
                'group-hover/link:text-accent',
              )}
            >
              {sheet.title || 'Untitled sheet'}
            </p>
            {source ? (
              <SourceLine label={number} source={source} countedTwice={countedTwice} />
            ) : null}
          </div>
          <span className="num flex min-w-[76px] max-w-[45%] shrink-0 items-center justify-center truncate border-l border-line px-2 text-base font-semibold text-ink">
            {number}
          </span>
        </div>
      </Link>

      <div className="flex min-h-9 items-center px-3 py-2">
        <CountsLine sheet={sheet} />
      </div>

      <div className="mt-auto flex items-center justify-between gap-2 border-t border-line px-3 py-1.5">
        {readOnly ? (
          <span className="py-1 text-xs text-ink-muted">
            {sheet.included ? 'Included in takeoff' : 'Not in takeoff'}
          </span>
        ) : (
          <Switch
            size="sm"
            checked={sheet.included}
            onCheckedChange={(included) => onIncludedChange(sheet, included)}
            label={<span className="text-xs font-normal text-ink-muted">Include in takeoff</span>}
            aria-label={`Include ${label} in takeoff`}
          />
        )}
        <div className="flex items-center gap-0.5">
          {readOnly ? null : (
            <IconButton
              size="sm"
              label={sheet.reviewed ? `Mark ${label} as not reviewed` : `Mark ${label} as reviewed`}
              tooltip={sheet.reviewed ? 'Reviewed. Click to undo.' : 'Mark as reviewed'}
              pressed={sheet.reviewed}
              disabled={busy}
              icon={<Check />}
              onClick={() => onReviewedChange(sheet, !sheet.reviewed)}
              className={
                sheet.reviewed
                  ? 'bg-success-subtle text-success-fg hover:bg-success-subtle hover:text-success-fg'
                  : undefined
              }
            />
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                size="sm"
                label={`More actions for ${label}`}
                tooltip={false}
                icon={<MoreHorizontal />}
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem
                icon={<SquareArrowOutUpRight />}
                onSelect={() => window.open(href, '_blank', 'noopener')}
              >
                Open in new tab
              </DropdownMenuItem>
              {readOnly ? null : (
                <DropdownMenuItem icon={<PencilLine />} onSelect={() => onEdit(sheet)}>
                  Edit sheet details…
                </DropdownMenuItem>
              )}
              {inOther && !busy && !readOnly ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    icon={<FolderInput />}
                    onSelect={() => onMoveToGroup(sheet, 'plumbing')}
                  >
                    List under Plumbing
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<FolderInput />}
                    onSelect={() => onMoveToGroup(sheet, 'mechanical')}
                  >
                    List under Mechanical
                  </DropdownMenuItem>
                </>
              ) : null}
              {canReanalyze && !inOther && !readOnly ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem icon={<RotateCw />} onSelect={() => onReanalyze(sheet)}>
                    Re-analyze sheet
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </article>
  );
}

/** Memoized: the grid re-renders on every poll while analysis runs. */
export const SheetCard = memo(SheetCardImpl);
