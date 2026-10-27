/**
 * One sheet in the Sheets grid: a clean thumbnail of the drawing, then the sheet number and
 * title, its type and scale, what was measured on it, and the estimator's controls (count it
 * in the takeoff, mark it reviewed, more actions).
 *
 * The thumbnail carries no badges so the drawing stays readable; everything that needs
 * attention (items that need review, a scale to check, the things the analysis flagged, a
 * failed analysis) sits in the rows below.
 */
import {
  Check,
  Files,
  FolderInput,
  ImageOff,
  MoreHorizontal,
  PencilLine,
  RotateCw,
  Ruler,
  SquareArrowOutUpRight,
  TriangleAlert,
} from 'lucide-react';
import { memo, useId, useState } from 'react';
import { Link } from 'react-router-dom';

import { resolveApiUrl } from '@/api/client';
import { isSheetBusy } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import {
  Badge,
  Button,
  buttonClasses,
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  IconButton,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Skeleton,
  Spinner,
  StatusBadge,
  Switch,
  Tooltip,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatInteger } from '@/lib/format';
import { referencePipeReasons } from '@/lib/referenceViews';
import { displayTitle } from '@/lib/sheetLabel';
import { sheetTypeLabel } from '@/lib/systems';

import {
  hasCounts,
  scaleChip,
  sheetGroupKey,
  sheetLabel,
  sheetName,
  sheetStatus,
  viewScaleWarning,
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
  /** Just came back to it from the viewer: a brief ring shows where the list picked up. */
  highlighted?: boolean;
  onIncludedChange: (sheet: SheetOut, included: boolean) => void;
  onReviewedChange: (sheet: SheetOut, reviewed: boolean) => void;
  onEdit: (sheet: SheetOut) => void;
  onReanalyze: (sheet: SheetOut) => void;
  /** List an "Other sheets" sheet under Plumbing or Mechanical. */
  onMoveToGroup: (sheet: SheetOut, group: 'plumbing' | 'mechanical') => void;
}

const plural = (n: number, one: string, many = `${one}s`) => (n === 1 ? one : many);

function Thumbnail({ sheet, status }: { sheet: SheetOut; status: StatusInfo }) {
  const [failed, setFailed] = useState(false);
  const busy = isSheetBusy(sheet);
  // One frame for every card, so rows line up whatever the sheet size (24x36, 22x34,
  // 11x17, portrait details); the drawing is fitted inside it.
  return (
    <div className="relative aspect-[3/2] overflow-hidden bg-white">
      {failed ? (
        <div className="flex size-full items-center justify-center text-ink-faint">
          <ImageOff className="size-5" aria-hidden="true" />
        </div>
      ) : (
        <img
          src={resolveApiUrl(sheet.thumb_url)}
          alt=""
          loading="lazy"
          decoding="async"
          draggable={false}
          onError={() => setFailed(true)}
          className={cn(
            'size-full object-contain transition-opacity duration-fast',
            !sheet.included && !busy && 'opacity-60',
          )}
        />
      )}
      {busy ? (
        <div className="absolute inset-0 flex items-center justify-center bg-surface/70">
          <span className="glass inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium text-ink-muted">
            {status.kind === 'analyzing' ? <Spinner size="xs" className="text-info" /> : null}
            {status.label}
          </span>
        </div>
      ) : null}
    </div>
  );
}

/** "241 LF · 20 pipes · 15 fixtures", then existing and reference pipe on a muted line. */
function Figures({ sheet }: { sheet: SheetOut }) {
  if (isSheetBusy(sheet)) {
    return (
      <div className="flex flex-col gap-1.5 py-0.5">
        <Skeleton className="h-3.5 w-40" />
        <Skeleton className="h-3 w-24" />
      </div>
    );
  }
  if (!hasCounts(sheet)) {
    // Only what is specific to this sheet: "Not analyzed" is its badge, and the Other sheets
    // group says why once for all of them.
    const text =
      sheet.status === 'error'
        ? 'Open it to take it off by hand with the drawing tools, or re-analyze it.'
        : sheet.is_raster
          ? 'Take it off by hand with the drawing tools.'
          : sheet.sheet_type === 'riser'
            ? 'Vertical pipe is counted from the plans.'
            : null;
    return text ? <p className="text-xs text-ink-subtle">{text}</p> : null;
  }
  const { pipes, pipe_ft } = sheet.counts;
  // `|| 0`: a server without the split sends no existing_pipe_ft.
  const existing = sheet.counts.existing_pipe_ft || 0;
  // Pipe drawn for reference (an enlarged-plan area counted on another sheet, riser diagrams):
  // shown on the drawing, left out of this sheet's LF as in the takeoff.
  const reference = sheet.counts.reference_pipe_ft || 0;
  // Fixtures likewise: the cards add up to the takeoff's fixture count.
  const referenceFixtures = sheet.counts.reference_fixtures || 0;
  const fixtures = Math.max(0, sheet.counts.fixtures - referenceFixtures);
  const extras = existing >= 0.5 || reference >= 0.5 || referenceFixtures > 0;
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <p className="flex flex-wrap items-baseline gap-x-1.5 whitespace-nowrap text-sm text-ink-muted">
        <span>
          <span className="num font-semibold text-ink">{formatInteger(pipe_ft)}</span> LF
        </span>
        <span aria-hidden="true" className="text-ink-faint">
          ·
        </span>
        <span>
          <span className="num font-medium text-ink">{formatInteger(pipes)}</span>{' '}
          {plural(pipes, 'pipe')}
        </span>
        <span aria-hidden="true" className="text-ink-faint">
          ·
        </span>
        <span>
          <span className="num font-medium text-ink">{formatInteger(fixtures)}</span>{' '}
          {plural(fixtures, 'fixture')}
        </span>
      </p>
      {extras ? (
        <p className="num flex flex-wrap gap-x-1.5 text-xs text-ink-subtle">
          {existing >= 0.5 ? (
            <Tooltip content={EXISTING_HINT}>
              <span>+{formatInteger(existing)} LF existing</span>
            </Tooltip>
          ) : null}
          {existing >= 0.5 && reference >= 0.5 ? <span aria-hidden="true">·</span> : null}
          {reference >= 0.5 ? (
            <Tooltip content={referenceHint(sheet)}>
              <span>+{formatInteger(reference)} LF reference</span>
            </Tooltip>
          ) : null}
          {referenceFixtures > 0 && (existing >= 0.5 || reference >= 0.5) ? (
            <span aria-hidden="true">·</span>
          ) : null}
          {referenceFixtures > 0 ? (
            <Tooltip content={referenceHint(sheet)}>
              <span>
                +{formatInteger(referenceFixtures)} {plural(referenceFixtures, 'fixture')} for
                reference
              </span>
            </Tooltip>
          ) : null}
        </p>
      ) : (
        <p className="text-xs text-ink-subtle" aria-hidden="true">
          &nbsp;
        </p>
      )}
    </div>
  );
}

function ScaleChip({ sheet }: { sheet: SheetOut }) {
  const chip = scaleChip(sheet);
  const warn = chip.tone === 'warning';
  return (
    <Tooltip content={chip.hint}>
      <span
        className={cn(
          'inline-flex min-w-0 items-center gap-1 [&_svg]:size-3.5 [&_svg]:shrink-0',
          warn ? 'font-medium text-warning-fg' : 'text-ink-muted',
        )}
      >
        {warn ? <TriangleAlert aria-hidden="true" /> : <Ruler aria-hidden="true" />}
        <span className="truncate">{chip.label}</span>
      </span>
    </Tooltip>
  );
}

/**
 * "25 need review": the items the viewer flags on this sheet (its "Needs review" count, the
 * same rule). Opens the sheet, where N steps through them. A pointer shortcut only (out of
 * the Tab order): the card link's description says the count first. Its name starts with
 * what it shows ("25 need review on P1.0"), so voice control finds it by its words.
 */
function ReviewChip({ count, number, href }: { count: number; number: string; href: string }) {
  return (
    <Link
      to={href}
      tabIndex={-1}
      aria-label={`${formatInteger(count)} ${plural(count, 'needs', 'need')} review on ${number}`}
      className="focus-ring inline-flex h-5 shrink-0 items-center gap-1.5 rounded-full bg-warning-subtle px-2 text-2xs font-medium text-warning-fg ring-1 ring-inset ring-warning/20 transition-colors duration-fast hover:bg-warning/15"
    >
      <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-warning" />
      <span className="num">{formatInteger(count)}</span>
      {plural(count, 'needs review', 'need review')}
    </Link>
  );
}

/**
 * "2 to check": what the analysis flagged on this sheet (a missing scale on a detail, text it
 * couldn't read), in a popover with a way to open the sheet. The viewer's sheet panel calls
 * the same list "things to check"; "Notes" is kept for text printed on the drawing. A pointer
 * shortcut only (out of the Tab order): the card link's description reads the same list, and
 * the viewer shows each one on the drawing.
 */
function ChecksButton({
  checks,
  number,
  href,
}: {
  checks: string[];
  number: string;
  href: string;
}) {
  const n = checks.length;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          tabIndex={-1}
          aria-label={`${formatInteger(n)} to check on ${number}`}
          title={`Things to check on ${number}`}
          className="focus-ring -mr-1 inline-flex h-5 shrink-0 items-center gap-1 rounded px-1 text-2xs font-medium text-ink-muted transition-colors duration-fast hover:bg-ink/[0.04] hover:text-ink [&_svg]:size-3.5 [&_svg]:text-warning"
        >
          <TriangleAlert aria-hidden="true" />
          <span className="num">{formatInteger(n)}</span>
          <span>to check</span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0" aria-label={`Things to check on ${number}`}>
        <div className="border-b border-line px-4 py-3">
          <p className="text-sm font-semibold text-ink">
            {formatInteger(n)} {plural(n, 'thing', 'things')} to check on {number}
          </p>
        </div>
        {/* Long lists scroll: focusable, so the arrow keys scroll it too. */}
        <ul
          tabIndex={0}
          aria-label={`Things to check on ${number}`}
          className="focus-ring-inset flex max-h-72 flex-col gap-2.5 overflow-y-auto px-4 py-3 text-sm text-ink-muted"
        >
          {checks.map((w) => (
            <li key={w} className="flex gap-2">
              <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-faint" />
              <span className="min-w-0">{w}</span>
            </li>
          ))}
        </ul>
        <div className="flex justify-end border-t border-line bg-subtle px-4 py-2.5">
          <Link to={href} className={buttonClasses({ size: 'sm' })}>
            Open {number}
          </Link>
        </div>
      </PopoverContent>
    </Popover>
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
  return (
    <Tooltip content={sourceHint(label, countedTwice)}>
      <span className="flex min-w-0 items-center gap-1 text-xs [&_svg]:size-3 [&_svg]:shrink-0">
        {countedTwice ? (
          <>
            <TriangleAlert aria-hidden="true" className="text-warning" />
            <span className="shrink-0 font-medium text-warning-fg">Counted twice</span>
            <span aria-hidden="true" className="text-ink-faint">
              ·
            </span>
            <span className="truncate text-ink-muted">{source}</span>
          </>
        ) : (
          <>
            <Files aria-hidden="true" className="text-ink-subtle" />
            <span className="truncate text-ink-subtle">{source}</span>
          </>
        )}
      </span>
    </Tooltip>
  );
}

const EXISTING_HINT = 'Existing pipe is left out of the takeoff unless you include it.';

function referenceHint(sheet: SheetOut): string {
  const why = referencePipeReasons(sheet);
  return why.length > 0 ? why.join('. ') : 'Shown for reference and counted on another sheet.';
}

function sourceHint(label: string, countedTwice: boolean): string {
  return countedTwice
    ? `Another sheet ${label} is included too, so the takeoff counts this sheet twice. Turn off In takeoff on the copy you don’t need.`
    : `Another sheet in this project is also numbered ${label}.`;
}

/**
 * What the card's hover hints say, as one description of the card's link: the hints sit on
 * plain text (no tab stop each), so keyboard and screen reader users hear them on "Open …".
 */
function cardDescription(
  sheet: SheetOut,
  {
    number,
    source,
    countedTwice,
    showScale,
    toReview,
    checks,
  }: {
    number: string;
    source?: string;
    countedTwice: boolean;
    showScale: boolean;
    /** Items the viewer flags for review (0 when none or not analyzed). */
    toReview: number;
    checks: string[];
  },
): string {
  // The title first: the link's name is "Open P1.0", the title is shown beside it.
  const parts: string[] = [`${sheet.title ? displayTitle(sheet.title) : 'Untitled sheet'}.`];
  if (toReview > 0)
    parts.push(
      `${formatInteger(toReview)} ${plural(toReview, 'item needs', 'items need')} review.`,
    );
  if (checks.length > 0) {
    const n = checks.length;
    parts.push(
      `${formatInteger(n)} ${plural(n, 'thing', 'things')} to check: ${checks.map((w) => w.replace(/\.$/, '')).join('; ')}.`,
    );
  }
  if (source)
    parts.push(
      `${countedTwice ? 'Counted twice' : 'From'} ${source}. ${sourceHint(number, countedTwice)}`,
    );
  if (showScale) {
    const chip = scaleChip(sheet);
    parts.push(`Scale ${chip.label}${chip.tone === 'warning' ? ', check it' : ''}. ${chip.hint}`);
  }
  if (!isSheetBusy(sheet) && hasCounts(sheet)) {
    if ((sheet.counts.existing_pipe_ft || 0) >= 0.5)
      parts.push(
        `+${formatInteger(sheet.counts.existing_pipe_ft || 0)} LF existing: ${EXISTING_HINT}`,
      );
    if ((sheet.counts.reference_pipe_ft || 0) >= 0.5)
      parts.push(
        `+${formatInteger(sheet.counts.reference_pipe_ft || 0)} LF reference: ${referenceHint(sheet).replace(/\.$/, '')}.`,
      );
    const refFixtures = sheet.counts.reference_fixtures || 0;
    if (refFixtures > 0)
      parts.push(
        `+${formatInteger(refFixtures)} ${plural(refFixtures, 'fixture')} for reference: ${referenceHint(sheet).replace(/\.$/, '')}.`,
      );
  }
  return parts.join(' ');
}

function SheetCardImpl({
  sheet,
  source,
  countedTwice = false,
  href,
  readOnly = false,
  highlighted = false,
  onIncludedChange,
  onReviewedChange,
  onEdit,
  onReanalyze,
  onMoveToGroup,
}: SheetCardProps) {
  const status = sheetStatus(sheet);
  const number = sheetLabel(sheet);
  const descriptionId = useId();
  // Names for links and buttons: the file tells apart sheets that share a number.
  const label = source ? `${number} (${source})` : number;
  const busy = isSheetBusy(sheet);
  const inOther = sheetGroupKey(sheet) === 'other';
  // Scale matters only where something is (or will be) measured.
  const showScale = !inOther || hasCounts(sheet);
  // The scale chip's tooltip already says the scale warning: list it once.
  const scaleHint = showScale ? scaleChip(sheet).hint : null;
  const viewWarning = viewScaleWarning(sheet);
  const warnings = sheet.warnings.filter(
    (w) =>
      Boolean(w) &&
      !(showScale && (w === sheet.scale.warning || w === scaleHint || w === viewWarning)),
  );
  const showChecks = warnings.length > 0 && sheet.status !== 'skipped';
  // The viewer's "Needs review" count, once the sheet is analyzed (an older server sends none).
  // A sheet left out of the takeoff has nothing to review for it (the takeoff counts none of it).
  const toReview =
    !busy && sheet.status === 'ready' && sheet.included
      ? Math.max(0, sheet.counts.needs_review ?? 0)
      : 0;
  // A scan traced from its image (has_vector) re-analyzes like a vector sheet.
  const canReanalyze = !busy && (!sheet.is_raster || sheet.has_vector);
  const typeLabel =
    sheet.sheet_type && sheet.sheet_type !== 'other' ? sheetTypeLabel(sheet.sheet_type) : null;
  const statusBadge =
    status.kind === 'failed' ? (
      <StatusBadge status="failed">{status.label}</StatusBadge>
    ) : status.kind === 'image-only' || status.kind === 'not-analyzed' ? (
      <Badge outline>{status.label}</Badge>
    ) : null;

  return (
    <article
      // "Sheet P1.0A"; an unnumbered sheet's label already reads "Sheet 3 (unnumbered)".
      aria-label={
        source
          ? `${sheetName(sheet, { capital: true })} (${source})`
          : sheetName(sheet, { capital: true })
      }
      data-sheet-id={sheet.id}
      className={cn(
        'group/card flex flex-col overflow-hidden rounded-md border border-line bg-surface',
        'transition-[border-color,box-shadow] duration-fast ease-out',
        'hover:border-line-strong hover:shadow-sm focus-within:border-line-strong',
        !sheet.included && 'bg-subtle',
        highlighted && 'motion-safe:border-accent motion-safe:ring-2 motion-safe:ring-accent/30',
      )}
    >
      {/* The thumbnail and the title open the sheet too; the number link is the one in the
          tab order (its description starts with the title). */}
      <Link
        to={href}
        tabIndex={-1}
        aria-hidden="true"
        className="sheet-alt-link block border-b border-line"
      >
        <Thumbnail sheet={sheet} status={status} />
      </Link>
      <div className="flex flex-col gap-0.5 px-3 pt-2.5">
        {/* The chips share the number's line, so the title below gets the card's full width. */}
        <div className="flex min-w-0 items-center justify-between gap-2">
          <Link
            to={href}
            aria-label={`Open ${label}`}
            aria-describedby={descriptionId}
            data-sheet-open=""
            className="num focus-ring -mx-1 block min-w-0 truncate rounded px-1 text-base font-semibold text-ink transition-colors duration-fast hover:text-accent group-has-[.sheet-alt-link:hover]/card:text-accent"
          >
            {number}
          </Link>
          <div className="flex shrink-0 items-center gap-1.5">
            {statusBadge}
            {toReview > 0 ? <ReviewChip count={toReview} number={number} href={href} /> : null}
          </div>
        </div>
        <Link
          to={href}
          tabIndex={-1}
          aria-hidden="true"
          title={sheet.title ?? undefined}
          className={cn(
            'sheet-alt-link line-clamp-1 text-xs font-medium',
            sheet.title ? 'text-ink-muted' : 'text-ink-subtle',
          )}
        >
          {sheet.title ? displayTitle(sheet.title) : 'Untitled sheet'}
        </Link>
      </div>

      {/* Hidden: read only as the link's description, not a second time when browsing. */}
      <span id={descriptionId} hidden>
        {cardDescription(sheet, {
          number,
          source,
          countedTwice,
          showScale,
          toReview,
          checks: showChecks ? warnings : [],
        })}
      </span>
      <div className="flex flex-col gap-2 px-3 pb-3 pt-1.5">
        {source ? <SourceLine label={number} source={source} countedTwice={countedTwice} /> : null}
        <div className="flex min-h-5 min-w-0 items-center justify-between gap-2 text-xs">
          <span className="flex min-w-0 items-center gap-1.5 text-ink-muted">
            {typeLabel ? <span className="shrink-0">{typeLabel}</span> : null}
            {typeLabel && showScale ? (
              <span aria-hidden="true" className="text-ink-faint">
                ·
              </span>
            ) : null}
            {showScale ? <ScaleChip sheet={sheet} /> : null}
          </span>
          {/* Beside the type and scale, so the title row keeps its width for the title. */}
          {showChecks ? <ChecksButton checks={warnings} number={number} href={href} /> : null}
        </div>
        <Figures sheet={sheet} />
      </div>

      <div className="mt-auto flex min-h-11 items-center justify-between gap-2 border-t border-line px-3 py-2">
        {readOnly ? (
          <>
            <span className="text-xs text-ink-muted">
              {sheet.included ? 'In takeoff' : 'Not in takeoff'}
            </span>
            <div className="flex items-center gap-1">
              {sheet.reviewed ? <StatusBadge status="reviewed" /> : null}
              <SheetMenu
                sheet={sheet}
                label={label}
                href={href}
                inOther={inOther}
                busy={busy}
                canReanalyze={false}
                readOnly
              />
            </div>
          </>
        ) : (
          <>
            {/* A pointer shortcut: keyboard users reach the same setting in More actions, so
                each card has three tab stops (open, review, more). */}
            <Switch
              size="sm"
              tabIndex={-1}
              checked={sheet.included}
              onCheckedChange={(included) => onIncludedChange(sheet, included)}
              label={<span className="text-xs font-normal text-ink-muted">In takeoff</span>}
              aria-label={`Include ${label} in takeoff`}
            />
            <div className="flex items-center gap-1">
              <ReviewToggle
                reviewed={sheet.reviewed}
                label={label}
                disabled={busy}
                onChange={(reviewed) => onReviewedChange(sheet, reviewed)}
              />
              <SheetMenu
                sheet={sheet}
                label={label}
                href={href}
                inOther={inOther}
                busy={busy}
                canReanalyze={canReanalyze}
                onEdit={onEdit}
                onReanalyze={onReanalyze}
                onMoveToGroup={onMoveToGroup}
                onIncludedChange={onIncludedChange}
              />
            </div>
          </>
        )}
      </div>
    </article>
  );
}

/**
 * Labelled toggle: "Mark reviewed" until it is, then a green "Reviewed" that undoes on click.
 * One name for both states ("Mark reviewed: P1.0", which holds both visible words) with
 * aria-pressed saying which, and one element whatever the state (the tooltip wrapper is always
 * there), so the button keeps focus when it flips.
 */
function ReviewToggle({
  reviewed,
  label,
  disabled,
  onChange,
}: {
  reviewed: boolean;
  label: string;
  disabled: boolean;
  onChange: (reviewed: boolean) => void;
}) {
  return (
    <Tooltip
      content={
        reviewed
          ? 'Click to mark it not reviewed'
          : 'Mark it reviewed once you’ve checked it against the drawing'
      }
    >
      <Button
        size="sm"
        variant={reviewed ? 'ghost' : 'secondary'}
        leftIcon={<Check strokeWidth={reviewed ? 2.25 : undefined} />}
        aria-label={`Mark reviewed: ${label}`}
        aria-pressed={reviewed}
        data-review-toggle=""
        disabled={disabled}
        onClick={() => onChange(!reviewed)}
        className={cn(
          'px-2',
          reviewed &&
            'bg-success-subtle text-success-fg hover:bg-success-subtle hover:text-success-fg [&_svg]:text-success',
        )}
      >
        {reviewed ? 'Reviewed' : 'Mark reviewed'}
      </Button>
    </Tooltip>
  );
}

function SheetMenu({
  sheet,
  label,
  href,
  inOther,
  busy,
  canReanalyze,
  readOnly = false,
  onEdit,
  onReanalyze,
  onMoveToGroup,
  onIncludedChange,
}: {
  sheet: SheetOut;
  label: string;
  href: string;
  inOther: boolean;
  busy: boolean;
  canReanalyze: boolean;
  readOnly?: boolean;
  onEdit?: (sheet: SheetOut) => void;
  onReanalyze?: (sheet: SheetOut) => void;
  onMoveToGroup?: (sheet: SheetOut, group: 'plumbing' | 'mechanical') => void;
  onIncludedChange?: (sheet: SheetOut, included: boolean) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <IconButton
          size="sm"
          variant="ghost"
          label={`More actions for ${label}`}
          tooltip="More actions"
          icon={<MoreHorizontal />}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem
          icon={<SquareArrowOutUpRight />}
          onSelect={() => window.open(href, '_blank', 'noopener')}
        >
          Open in new tab
        </DropdownMenuItem>
        {readOnly || !onEdit ? null : (
          <DropdownMenuItem icon={<PencilLine />} onSelect={() => onEdit(sheet)}>
            Edit sheet details…
          </DropdownMenuItem>
        )}
        {readOnly || !onIncludedChange ? null : (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuCheckboxItem
              checked={sheet.included}
              onCheckedChange={(included) => onIncludedChange(sheet, included)}
            >
              In takeoff
            </DropdownMenuCheckboxItem>
          </>
        )}
        {inOther && !busy && !readOnly && onMoveToGroup ? (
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
        {canReanalyze && !inOther && !readOnly && onReanalyze ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem icon={<RotateCw />} onSelect={() => onReanalyze(sheet)}>
              Re-analyze sheet…
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Memoized: the grid re-renders on every poll while analysis runs. */
export const SheetCard = memo(SheetCardImpl);
