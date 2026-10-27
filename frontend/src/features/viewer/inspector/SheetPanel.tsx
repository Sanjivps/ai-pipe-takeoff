/**
 * Inspector content when nothing is selected: the sheet itself. Sheet identity and the
 * things to check on it, scale, a per-system legend (visibility and counted footage), layer
 * toggles, notes, and the line styles where the estimator corrects how each pen was read.
 */
import { ChevronDown, Eye, EyeOff, Info, PencilLine, TriangleAlert } from 'lucide-react';
import { memo, useMemo, useState } from 'react';

import type { ItemKind, SheetDetail, StyleStatOut } from '@/api/types';
import { ColorDot, IconButton, Measure, ProgressBar, Select, Switch } from '@/components/ui';
import { HistoryList } from '@/features/history/HistoryList';
import { EditSheetDialog } from '@/features/projects/EditSheetDialog';
import { formatInteger, pluralize } from '@/lib/format';
import { sheetKindText, UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';
import { cn } from '@/lib/cn';
import { sheetLabel } from '@/lib/sheetLabel';

import {
  describeLineStyle,
  isKeyLineStyle,
  lineStyleNames,
  orderLineStyles,
} from '../lib/lineStyles';
import { formatLengthFtIn } from '../lib/measure';
import { reviewReasons } from '../lib/review';
import {
  emptySheetNote,
  sheetChecks,
  systemRows,
  type PipeGaps,
  type SystemRow,
} from '../lib/sheetSummary';
import { displayTitle } from '../lib/text';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { useJobProgress } from '../state/useJobProgress';
import { InspectorSection } from './InspectorSection';
import { ScaleCard } from './ScaleCard';
import { SCALE_SECTION_ID } from '../lib/scaleSection';
import { NotesSection } from '../notes/NotesSection';

const NOT_PIPE = '__not_pipe';
/** The Scale section, which the header's scale chip brings into view. */
export { SCALE_SECTION_ID };
/** Non-pipe line styles listed before "Show all". */
const COLLAPSED_OTHER_STYLES = 4;

/** "+1'-4" existing · +94'-5" reference" (only the parts that apply). */
function extrasText(r: SystemRow): string | null {
  const parts: string[] = [];
  if (r.existingFeet > 0) parts.push(`+${formatLengthFtIn(r.existingFeet)} existing`);
  if (r.referenceFeet > 0) parts.push(`+${formatLengthFtIn(r.referenceFeet)} reference`);
  return parts.length > 0 ? parts.join(' · ') : null;
}

function SystemLegend({ detail }: { detail: SheetDetail }) {
  const { store } = useViewerServices();
  const { reference } = useViewerModel();
  const vocab = useVocabulary();
  const hidden = useViewer((s) => s.hiddenSystems);
  const rows = useMemo(() => {
    const byCode = new Map(systemRows(detail, reference).map((r) => [r.code, r]));
    // Vocabulary order, then unknown codes.
    const ordered = vocab.systems.map((s) => byCode.get(s.code)).filter((r): r is SystemRow => !!r);
    for (const r of byCode.values()) if (!ordered.includes(r)) ordered.push(r);
    return ordered;
  }, [detail, reference, vocab.systems]);

  const toggle = (code: string) =>
    store.set((s) => {
      const next = new Set(s.hiddenSystems);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return { hiddenSystems: next };
    });

  if (rows.length === 0) {
    const note = emptySheetNote(detail.sheet);
    return (
      <p className="text-sm text-ink-subtle">
        {note ? `${note.title} ${note.detail}` : 'No pipe on this sheet yet.'}
      </p>
    );
  }
  return (
    <ul className="-mx-2 flex flex-col" aria-label="Systems on this sheet">
      {rows.map((r) => {
        const off = hidden.has(r.code);
        const extras = extrasText(r);
        const hasLength = r.feet + r.existingFeet + r.referenceFeet > 0;
        return (
          <li key={r.code}>
            <button
              type="button"
              onClick={() => toggle(r.code)}
              aria-pressed={!off}
              aria-label={`${vocab.systemName(r.code)}${off ? ' (hidden)' : ''}`}
              title={off ? 'Show on the drawing' : 'Hide on the drawing'}
              className={cn(
                'focus-ring-inset group flex w-full items-start gap-2 rounded px-2 py-1.5 text-left text-sm transition-colors duration-fast hover:bg-subtle',
              )}
            >
              {/* The system's colour dash; on hover (or while hidden) the eye takes its place,
                  so the figures line up with the "Counted length" header. */}
              <span aria-hidden="true" className="relative flex h-5 w-4 shrink-0 items-center">
                <span
                  className={cn(
                    'h-0.5 w-4 rounded-full transition-opacity duration-fast group-hover:opacity-0 group-focus-visible:opacity-0',
                    off && 'opacity-0',
                  )}
                  style={{ backgroundColor: vocab.systemColor(r.code) }}
                />
                <span
                  className={cn(
                    'absolute inset-0 flex items-center text-ink-subtle opacity-0 transition-opacity duration-fast group-hover:opacity-100 group-focus-visible:opacity-100',
                    off && 'opacity-100',
                  )}
                >
                  {off ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                </span>
              </span>
              <span className="min-w-0 flex-1">
                <span className={cn('block truncate', off ? 'text-ink-subtle' : 'text-ink')}>
                  {r.code === UNKNOWN_SYSTEM ? 'No system' : vocab.systemName(r.code)}
                </span>
                {extras ? <span className="block text-xs text-ink-subtle">{extras}</span> : null}
              </span>
              <span
                className={cn(
                  'num shrink-0 text-right',
                  hasLength && !off ? 'text-ink' : 'text-ink-subtle',
                  !hasLength && 'text-xs leading-5',
                )}
              >
                {!hasLength ? (
                  pluralize(r.pipes + r.fittings, 'item')
                ) : r.feet > 0 ? (
                  <Measure>{formatLengthFtIn(r.feet)}</Measure>
                ) : (
                  <span className="text-ink-subtle" title="Nothing counted in the takeoff">
                    —
                  </span>
                )}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function CategoryToggles({ detail }: { detail: SheetDetail }) {
  const { store } = useViewerServices();
  const hidden = useViewer((s) => s.hiddenKinds);
  const rows: [ItemKind, string, number][] = [
    ['pipe', 'Pipes', detail.pipes.length],
    ['fitting', 'Fittings', detail.fittings.length],
    ['fixture', 'Fixtures', detail.fixtures.length],
  ];
  return (
    <div className="flex flex-col gap-2">
      {rows.map(([kind, label, count]) => (
        <div key={kind} className="flex items-center justify-between gap-2">
          <Switch
            size="sm"
            checked={!hidden.has(kind)}
            onCheckedChange={(on) =>
              store.set((s) => {
                const next = new Set(s.hiddenKinds);
                if (on) next.delete(kind);
                else next.add(kind);
                return { hiddenKinds: next };
              })
            }
            label={label}
          />
          <span className="num text-xs text-ink-subtle">{formatInteger(count)}</span>
        </div>
      ))}
    </div>
  );
}

/** A short line drawn with the style's own width, dash pattern and color. */
function StyleSwatch({ style }: { style: StyleStatOut }) {
  const dash = style.dashes.trim();
  const color = /^#[0-9a-f]{6}$/i.test(style.color) ? style.color : 'rgb(var(--ink-muted))';
  // Pen widths are drawing units; exaggerate thin pens a little so they're visible.
  const width = Math.min(Math.max(style.width * 1.4, 0.75), 5);
  return (
    <svg width={40} height={12} aria-hidden="true" className="shrink-0">
      <line
        x1={2}
        y1={6}
        x2={38}
        y2={6}
        stroke={color}
        strokeWidth={width}
        strokeDasharray={dash || undefined}
        strokeLinecap="butt"
      />
    </svg>
  );
}

/** Memoized: 40 selects are not cheap, and they only change with the style stats. */
const LayersSection = memo(function LayersSection({
  styleStats,
}: {
  styleStats: readonly StyleStatOut[];
}) {
  const { editor, readOnly = false } = useViewerServices();
  const vocab = useVocabulary();
  const job = useJobProgress();
  const [pending, setPending] = useState(false);
  const busy = Boolean(job.active) || pending;

  const [showAll, setShowAll] = useState(false);
  const ordered = useMemo(() => orderLineStyles(styleStats).slice(0, 40), [styleStats]);
  // Pipe pens plus the busiest few others; the long tail of text and symbol pens on request.
  // (styles the estimator changed stay in the short list whatever they now read as)
  const pipeCount = ordered.filter(isKeyLineStyle).length;
  const collapsedCount = Math.min(ordered.length, pipeCount + COLLAPSED_OTHER_STYLES);
  const styles = showAll ? ordered : ordered.slice(0, collapsedCount);
  const names = useMemo(() => lineStyleNames(ordered), [ordered]);
  const selectLabels = useMemo(() => lineStyleSelectLabels(ordered, names), [ordered, names]);
  if (ordered.length === 0) return null;

  const options = [
    {
      label: 'Piping system',
      options: vocab.systems
        .filter((s) => s.code !== UNKNOWN_SYSTEM)
        .map((s) => ({ value: s.code, label: s.name, color: s.color })),
    },
    {
      label: 'Other',
      options: [
        {
          value: UNKNOWN_SYSTEM,
          label: 'Pipe, no system',
          color: vocab.systemColor(UNKNOWN_SYSTEM),
        },
        { value: NOT_PIPE, label: 'Not a pipe' },
      ],
    },
  ];

  const classify = (style: StyleStatOut, value: string) => {
    const next = value === NOT_PIPE ? null : value;
    if (next === style.classification) return;
    // Undo puts back this sheet's own override, or clears it ('') so the style reads as
    // before (the project-wide setting or the automatic reading).
    const previous = style.overridden === 'sheet' ? style.classification : '';
    const name = names.get(style.style) ?? describeLineStyle(style);
    setPending(true);
    void editor
      .classifyStyle(style.style, next, previous, `Change line style (${name})`)
      .finally(() => setPending(false));
  };

  return (
    <InspectorSection title="Line styles">
      <p className="mb-3 text-xs text-ink-muted">
        {readOnly
          ? 'Each kind of line on the drawing and what it was read as.'
          : 'Each kind of line on the drawing and what it was read as. If pipe was missed, or walls were read as pipe, change the line here. The sheet is checked again and your edits are kept.'}
      </p>
      {busy ? (
        <div className="mb-3 flex flex-col gap-1.5">
          <ProgressBar
            size="sm"
            value={job.active ? job.progress : null}
            label="Re-analyzing sheet"
          />
          <p className="text-xs text-ink-subtle" aria-live="polite">
            {job.stepText ? <span className="num">{job.stepText} · </span> : null}
            {job.message ?? 'Re-analyzing with your changes…'}
          </p>
        </div>
      ) : null}
      <ul className="flex flex-col gap-3" aria-label="Line styles on this sheet">
        {styles.map((style) => (
          <li key={style.style} className="flex flex-col gap-1.5">
            <div className="flex items-center gap-2 text-xs">
              <StyleSwatch style={style} />
              <span
                className="min-w-0 flex-1 truncate text-ink-muted"
                title={style.layer ? `CAD layer ${style.layer}` : undefined}
              >
                {names.get(style.style) ?? describeLineStyle(style)}
              </span>
              {style.overridden ? (
                <span
                  className="shrink-0 rounded-sm bg-subtle px-1 text-2xs font-medium text-ink-muted"
                  title={
                    style.overridden === 'sheet'
                      ? 'You changed how this line is read on this sheet'
                      : 'Changed for the whole project in Settings'
                  }
                >
                  Edited
                </span>
              ) : null}
              <span className="num shrink-0 text-ink-subtle">
                {pluralize(style.n_segments, 'line')}
              </span>
            </div>
            {readOnly ? (
              <p className="flex items-center gap-1.5 pl-12 text-xs text-ink">
                {style.classification ? (
                  <ColorDot color={vocab.systemColor(style.classification)} />
                ) : null}
                {style.classification == null
                  ? 'Not a pipe'
                  : style.classification === UNKNOWN_SYSTEM
                    ? 'Pipe, no system'
                    : vocab.systemName(style.classification)}
              </p>
            ) : (
              <Select
                size="sm"
                aria-label={selectLabels.get(style.style)}
                disabled={busy}
                value={style.classification ?? NOT_PIPE}
                options={options}
                onValueChange={(v) => classify(style, v)}
              />
            )}
          </li>
        ))}
      </ul>
      {ordered.length > collapsedCount ? (
        <button
          type="button"
          className="focus-ring mt-3 rounded-sm text-xs font-medium text-accent hover:underline"
          onClick={() => setShowAll((v) => !v)}
        >
          {showAll
            ? 'Show fewer line styles'
            : `Show all ${formatInteger(ordered.length)} line styles`}
        </button>
      ) : null}
    </InspectorSection>
  );
});

/** "Thin solid gray line · thinner" → "thin solid gray line, thinner," (inside a sentence). */
const spokenStyleName = (name: string) => {
  const lower = name.toLowerCase();
  return lower.includes(' · ') ? `${lower.replace(' · ', ', ')},` : lower;
};

/**
 * A distinct accessible name per line-style select: what the row shows (weight, pattern,
 * colour, line count), plus "style 2 of 3" when two rows still read the same.
 */
function lineStyleSelectLabels(
  styles: readonly StyleStatOut[],
  names: ReadonlyMap<string, string>,
): Map<string, string> {
  const base = styles.map(
    (s) =>
      `What the ${spokenStyleName(names.get(s.style) ?? describeLineStyle(s))} is (${pluralize(s.n_segments, 'line')})`,
  );
  const totals = new Map<string, number>();
  for (const b of base) totals.set(b, (totals.get(b) ?? 0) + 1);
  const seen = new Map<string, number>();
  const out = new Map<string, string>();
  styles.forEach((s, i) => {
    const b = base[i]!;
    const n = totals.get(b) ?? 1;
    const k = (seen.get(b) ?? 0) + 1;
    seen.set(b, k);
    out.set(s.style, n > 1 ? `${b}, style ${k} of ${n}` : b);
  });
  return out;
}

/**
 * "3 things to check": the first one shown, the rest on request. Amber while the sheet is
 * not reviewed; once it is, the same list is kept as neutral "Notes from the analysis".
 */
function SheetChecks({ checks, reviewed }: { checks: readonly string[]; reviewed: boolean }) {
  const [open, setOpen] = useState(false);
  if (checks.length === 0) return null;
  const shown = open ? checks : checks.slice(0, 1);
  const rest = checks.length - 1;
  const heading = reviewed
    ? 'Notes from the analysis'
    : checks.length === 1
      ? '1 thing to check'
      : `${formatInteger(checks.length)} things to check`;
  return (
    <div
      className={cn(
        'mt-3 rounded-md border px-3 py-2.5',
        reviewed ? 'border-line bg-subtle' : 'border-warning/25 bg-warning-subtle/60',
      )}
    >
      <p
        className={cn(
          'flex items-center gap-1.5 text-xs font-medium',
          reviewed ? 'text-ink-muted' : 'text-warning-fg',
        )}
      >
        {reviewed ? (
          <Info className="size-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
        ) : (
          <TriangleAlert className="size-3.5 shrink-0 text-warning" aria-hidden="true" />
        )}
        {heading}
      </p>
      <ul className="mt-1.5 flex flex-col gap-1.5 pl-5" aria-label={heading}>
        {shown.map((w) => (
          <li key={w} className="text-xs text-ink-muted">
            {w}
          </li>
        ))}
      </ul>
      {rest > 0 ? (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="focus-ring ml-5 mt-1.5 flex items-center gap-1 rounded-sm text-xs font-medium text-accent hover:underline"
        >
          {open ? 'Show fewer' : `Show ${formatInteger(rest)} more`}
          <ChevronDown
            className={cn(
              'size-3.5 transition-transform duration-fast motion-reduce:transition-none',
              open && 'rotate-180',
            )}
            aria-hidden="true"
          />
        </button>
      ) : null}
    </div>
  );
}

/** Pipe the takeoff counts here with no size or no system, as of now. */
function usePipeGaps(): PipeGaps {
  const { detail, countsForReview } = useViewerModel();
  return useMemo(() => {
    const gaps = { noSize: 0, noSystem: 0 };
    for (const item of detail.pipes) {
      const entry = { kind: 'pipe', item } as const;
      if (!countsForReview(entry)) continue;
      const reasons = reviewReasons(entry);
      if (reasons.includes('no-size')) gaps.noSize += 1;
      if (reasons.includes('unknown-system')) gaps.noSystem += 1;
    }
    return gaps;
  }, [detail.pipes, countsForReview]);
}

export function SheetPanel() {
  const { detail } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const sheet = detail.sheet;
  const [editing, setEditing] = useState(false);
  // The kind ("Plumbing plan") only when the title doesn't already say it.
  const kindText = sheetKindText(sheet.discipline, sheet.sheet_type);
  const kind =
    kindText && !(sheet.title ?? '').toLowerCase().includes(kindText.toLowerCase())
      ? kindText
      : null;
  const gaps = usePipeGaps();
  const checks = useMemo(() => sheetChecks(sheet, gaps), [sheet, gaps]);
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="border-b border-line px-4 py-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            {kind ? <p className="text-xs text-ink-subtle">{kind}</p> : null}
            <h2
              tabIndex={-1}
              data-sheet-heading=""
              className="num rounded-sm text-base font-semibold text-ink focus-ring outline-none"
            >
              {sheetLabel(sheet)}
            </h2>
            <p
              className={cn('text-sm', sheet.title ? 'text-ink-muted' : 'text-ink-subtle')}
              title={sheet.title ?? undefined}
            >
              {sheet.title ? displayTitle(sheet.title) : 'Untitled sheet'}
            </p>
          </div>
          {readOnly ? null : (
            <IconButton
              size="sm"
              label="Edit sheet number and title"
              icon={<PencilLine />}
              onClick={() => setEditing(true)}
            />
          )}
        </div>
        {readOnly ? null : (
          <EditSheetDialog
            projectId={sheet.project_id}
            sheet={editing ? sheet : null}
            onClose={() => setEditing(false)}
          />
        )}
        <SheetChecks checks={checks} reviewed={sheet.reviewed} />
      </div>

      <InspectorSection title="Scale" id={SCALE_SECTION_ID}>
        <ScaleCard sheet={sheet} />
      </InspectorSection>

      <InspectorSection title="Systems" aside={<SystemsAside />}>
        <SystemLegend detail={detail} />
      </InspectorSection>

      <InspectorSection title="On the drawing">
        <CategoryToggles detail={detail} />
      </InspectorSection>

      <NotesSection sheetId={sheet.id} />

      <LayersSection key={sheet.id} styleStats={detail.style_stats} />

      <InspectorSection title="History">
        <HistoryList sheetId={sheet.id} emptyText="No changes on this sheet yet." />
      </InspectorSection>
    </div>
  );
}

/** "Show all" while systems are hidden; otherwise what the list is for. */
function SystemsAside() {
  const { store } = useViewerServices();
  const anyHidden = useViewer((s) => s.hiddenSystems.size > 0);
  if (!anyHidden) return <span>Counted length</span>;
  return (
    <button
      type="button"
      className="focus-ring rounded-sm text-xs font-medium text-accent hover:underline"
      onClick={() => store.set({ hiddenSystems: new Set() })}
    >
      Show all systems
    </button>
  );
}
