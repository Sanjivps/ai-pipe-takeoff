/**
 * Inspector content when nothing is selected: the sheet itself. Sheet facts, scale, a
 * per-system legend (visibility, counts, footage), category toggles, and the line-style
 * "Layers" list where the estimator corrects how detection classified each pen.
 */
import { AlertTriangle, Eye, EyeOff, PencilLine } from 'lucide-react';
import { memo, useMemo, useState } from 'react';

import { useReanalyzeSheet } from '@/api/hooks';
import type { ItemKind, SheetDetail, StyleStatOut } from '@/api/types';
import { IconButton, ProgressBar, Select, Switch } from '@/components/ui';
import { HistoryList } from '@/features/history/HistoryList';
import { EditSheetDialog } from '@/features/projects/EditSheetDialog';
import { formatInteger, pluralize } from '@/lib/format';
import { sheetKindText, UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';
import { cn } from '@/lib/cn';

import { describeLineStyle, orderLineStyles } from '../lib/lineStyles';
import { formatLengthFtIn } from '../lib/measure';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { useJobProgress } from '../state/useJobProgress';
import { InspectorSection } from './InspectorSection';
import { ScaleCard } from './ScaleCard';
import { NotesSection } from '../notes/NotesSection';

const NOT_PIPE = '__not_pipe';
/** Non-pipe line styles listed before "Show all". */
const COLLAPSED_OTHER_STYLES = 4;

interface SystemRow {
  code: string;
  pipes: number;
  fittings: number;
  /** New pipe. */
  feet: number;
  /** Existing ("(E)") pipe, shown separately: the takeoff leaves it out by default. */
  existingFeet: number;
}

function systemRows(detail: SheetDetail): SystemRow[] {
  const rows = new Map<string, SystemRow>();
  const row = (code: string) => {
    const key = (code || UNKNOWN_SYSTEM).toUpperCase();
    let r = rows.get(key);
    if (!r) {
      r = { code: key, pipes: 0, fittings: 0, feet: 0, existingFeet: 0 };
      rows.set(key, r);
    }
    return r;
  };
  for (const p of detail.pipes) {
    const r = row(p.system);
    r.pipes += 1;
    const len = p.length_ft ?? 0;
    if (p.existing) r.existingFeet += len;
    else r.feet += len;
  }
  for (const f of detail.fittings) row(f.system).fittings += 1;
  return [...rows.values()];
}

function SystemLegend({ detail }: { detail: SheetDetail }) {
  const { store } = useViewerServices();
  const vocab = useVocabulary();
  const hidden = useViewer((s) => s.hiddenSystems);
  const rows = useMemo(() => {
    const byCode = new Map(systemRows(detail).map((r) => [r.code, r]));
    // Vocabulary order, then unknown codes.
    const ordered = vocab.systems.map((s) => byCode.get(s.code)).filter((r): r is SystemRow => !!r);
    for (const r of byCode.values()) if (!ordered.includes(r)) ordered.push(r);
    return ordered;
  }, [detail, vocab.systems]);

  const toggle = (code: string) =>
    store.set((s) => {
      const next = new Set(s.hiddenSystems);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return { hiddenSystems: next };
    });

  if (rows.length === 0) {
    return <p className="text-sm text-ink-subtle">No pipes on this sheet yet.</p>;
  }
  const anyHidden = hidden.size > 0;
  return (
    <div className="flex flex-col">
      <ul className="-mx-2 flex flex-col">
        {rows.map((r) => {
          const off = hidden.has(r.code);
          return (
            <li key={r.code}>
              <button
                type="button"
                onClick={() => toggle(r.code)}
                aria-pressed={!off}
                className={cn(
                  'focus-ring group flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-muted',
                  off && 'text-ink-faint',
                )}
              >
                <span
                  aria-hidden="true"
                  className="h-0.5 w-4 shrink-0 rounded-full"
                  style={{ backgroundColor: vocab.systemColor(r.code), opacity: off ? 0.35 : 1 }}
                />
                <span className={cn('min-w-0 flex-1 truncate', !off && 'text-ink')}>
                  {vocab.systemName(r.code)}
                </span>
                <span className="num shrink-0 text-xs text-ink-subtle">
                  {r.feet + r.existingFeet > 0 ? (
                    <>
                      {r.feet > 0 || r.existingFeet === 0 ? formatLengthFtIn(r.feet) : null}
                      {r.existingFeet > 0 ? (
                        <span
                          className="text-ink-faint"
                          title="Existing pipe, left out of the takeoff by default"
                        >
                          {r.feet > 0 ? ' +' : ''}
                          {formatLengthFtIn(r.existingFeet)} (E)
                        </span>
                      ) : null}
                    </>
                  ) : (
                    pluralize(r.pipes + r.fittings, 'item')
                  )}
                </span>
                <span className="flex w-4 shrink-0 justify-end text-ink-subtle opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100 group-aria-[pressed=false]:opacity-100">
                  {off ? (
                    <EyeOff className="size-3.5" aria-hidden="true" />
                  ) : (
                    <Eye className="size-3.5" aria-hidden="true" />
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      {anyHidden ? (
        <button
          type="button"
          className="focus-ring mt-1 self-start rounded text-xs font-medium text-accent hover:underline"
          onClick={() => store.set({ hiddenSystems: new Set() })}
        >
          Show all systems
        </button>
      ) : null}
    </div>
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
  const color = /^#[0-9a-f]{6}$/i.test(style.color) ? style.color : '#334155';
  // Widths are in points; exaggerate thin pens a little so they're visible.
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
  sheetId,
  styleStats,
}: {
  sheetId: string;
  styleStats: readonly StyleStatOut[];
}) {
  const { projectId, store, readOnly = false } = useViewerServices();
  const vocab = useVocabulary();
  const reanalyze = useReanalyzeSheet(projectId);
  const job = useJobProgress();
  const busy = Boolean(job.active) || reanalyze.isPending;

  const [showAll, setShowAll] = useState(false);
  const ordered = useMemo(() => orderLineStyles(styleStats).slice(0, 40), [styleStats]);
  // Pipe pens plus the busiest few others; the long tail of text and symbol pens on request.
  const pipeCount = ordered.filter((s) => s.classification != null).length;
  const collapsedCount = Math.min(ordered.length, pipeCount + COLLAPSED_OTHER_STYLES);
  const styles = showAll ? ordered : ordered.slice(0, collapsedCount);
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
          label: 'Pipe, system unknown',
          color: vocab.systemColor(UNKNOWN_SYSTEM),
        },
        { value: NOT_PIPE, label: 'Not a pipe' },
      ],
    },
  ];

  const classify = (style: StyleStatOut, value: string) => {
    const next = value === NOT_PIPE ? null : value;
    if (next === style.classification) return;
    reanalyze.mutate(
      { sheetId, request: { style_overrides: { [style.style]: next } } },
      { onSuccess: (j) => store.set({ jobId: j.id }) },
    );
  };

  return (
    <InspectorSection title="Line styles">
      <p className="mb-3 text-xs text-ink-subtle">
        {readOnly
          ? 'Each kind of line on the drawing and what it was read as.'
          : 'Each kind of line on the drawing and what it was read as. If pipe was missed, or walls were picked up as pipe, change the line here. The sheet is re-checked and your edits are kept.'}
      </p>
      {busy ? (
        <div className="mb-3 flex flex-col gap-1.5">
          <ProgressBar
            size="sm"
            value={job.active ? job.progress : null}
            label="Re-analyzing sheet"
          />
          <p className="text-xs text-ink-subtle">
            {job.message ?? 'Re-analyzing with your changes…'}
          </p>
        </div>
      ) : null}
      <ul className="flex flex-col gap-2">
        {styles.map((style) => (
          <li key={style.style} className="flex flex-col gap-1">
            <div className="flex items-center gap-2 text-xs">
              <StyleSwatch style={style} />
              <span
                className="min-w-0 flex-1 truncate text-ink-muted"
                title={`${style.layer ? `Layer ${style.layer}, ` : ''}${style.width.toFixed(2)} pt`}
              >
                {describeLineStyle(style)}
              </span>
              <span className="num shrink-0 text-ink-subtle">
                {pluralize(style.n_segments, 'line')}
              </span>
            </div>
            <Select
              size="sm"
              aria-label={`What the ${describeLineStyle(style).toLowerCase()} is`}
              disabled={busy || readOnly}
              value={style.classification ?? NOT_PIPE}
              options={options}
              onValueChange={(v) => classify(style, v)}
            />
          </li>
        ))}
      </ul>
      {ordered.length > collapsedCount ? (
        <button
          type="button"
          className="focus-ring mt-2 rounded text-xs font-medium text-accent hover:underline"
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

/** Image-only sheets already explain themselves in the banner above the drawing. */
const isRasterNotice = (warning: string) =>
  /vector pdf|image-only|detected from a scanned image/i.test(warning);

export function SheetPanel() {
  const { detail } = useViewerModel();
  const { readOnly = false } = useViewerServices();
  const sheet = detail.sheet;
  const [editing, setEditing] = useState(false);
  const kind = sheetKindText(sheet.discipline, sheet.sheet_type);
  // The scale warning is shown in the Scale section; scanned-sheet notices in the banner.
  const warnings = sheet.warnings.filter(
    (w) => w !== sheet.scale.warning && !(sheet.is_raster && isRasterNotice(w)),
  );
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="border-b border-line px-4 py-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            {kind ? <p className="text-xs text-ink-subtle">{kind}</p> : null}
            <h2 className="text-base font-semibold text-ink">
              {sheet.sheet_number ?? `Page ${sheet.page_index + 1}`}
            </h2>
            <p className={cn('text-sm', sheet.title ? 'text-ink-muted' : 'text-ink-subtle')}>
              {sheet.title ?? 'Untitled sheet'}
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
        {warnings.length > 0 ? (
          <ul className="mt-2 flex flex-col gap-1">
            {warnings.map((w) => (
              <li key={w} className="flex items-start gap-1.5 text-xs text-warning-fg">
                <AlertTriangle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                {w}
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <InspectorSection title="Scale">
        <ScaleCard sheet={sheet} />
      </InspectorSection>

      <InspectorSection title="Systems" aside="Click to show or hide">
        <SystemLegend detail={detail} />
      </InspectorSection>

      <InspectorSection title="Show">
        <CategoryToggles detail={detail} />
      </InspectorSection>

      <NotesSection sheetId={sheet.id} />

      <LayersSection sheetId={sheet.id} styleStats={detail.style_stats} />

      <InspectorSection title="History">
        <HistoryList sheetId={sheet.id} emptyText="No changes on this sheet yet." />
      </InspectorSection>
    </div>
  );
}
