/**
 * Bottom items table: Pipes / Fittings / Fixtures with sortable columns and review filters.
 * Clicking a row selects the item and brings it into view. Rows are windowed so sheets with
 * thousands of pipes scroll smoothly. The table's height can be dragged and is remembered.
 */
import { Check, ChevronDown, ChevronUp } from 'lucide-react';
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';

import type { FittingOut, FixtureOut, ItemKind, PipeOut } from '@/api/types';
import {
  Button,
  Checkbox,
  ColorDot,
  CountBadge,
  IconButton,
  Kbd,
  SegmentedControl,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
  type SortDirection,
} from '@/components/ui';
import { formatInteger, formatPercent } from '@/lib/format';
import { UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';
import { cn } from '@/lib/cn';
import { itemReference, referenceLabel } from '@/lib/referenceViews';

import { itemKey, type AnyItem, type ItemKey } from '../lib/items';
import { formatLengthFtIn } from '../lib/measure';
import { LOW_CONFIDENCE, needsReview } from '../lib/review';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer, type TableFilter } from '../state/store';
import { fittingName, fixtureName } from '../vocabulary';

const ROW_H = 32;
const OVERSCAN = 8;
export const TABLE_HEIGHT = 248;
/** Drag limits for the table's height (px). */
const MIN_HEIGHT = 120;
const maxHeight = () => Math.max(MIN_HEIGHT, Math.round(window.innerHeight * 0.6));
/** Confidence is shown only where it matters: below this. */
const SHOW_CONFIDENCE_BELOW = 0.8;

type SortKey = 'system' | 'size' | 'length' | 'confidence' | 'status' | 'type' | 'tag';

interface Column {
  key: SortKey;
  label: string;
  numeric?: boolean;
  width?: number | string;
  render: (entry: AnyItem) => ReactNode;
  value: (entry: AnyItem) => string | number | null;
}

const STATUS_ORDER = { auto: 0, edited: 1, verified: 2 } as const;

function useColumns(kind: ItemKind): Column[] {
  const vocab = useVocabulary();
  return useMemo(() => {
    const systemCol: Column = {
      key: 'system',
      label: 'System',
      render: (e) => {
        const code = (e.item as PipeOut | FittingOut).system;
        return (
          <span className="flex min-w-0 items-center gap-2">
            <ColorDot color={vocab.systemColor(code)} />
            <span className={cn('truncate', isUnknown(code) && 'text-warning-fg')}>
              {isUnknown(code) ? 'No system' : vocab.systemName(code)}
            </span>
          </span>
        );
      },
      value: (e) => vocab.systemName((e.item as PipeOut | FittingOut).system),
    };
    const sizeCol: Column = {
      key: 'size',
      label: 'Size',
      numeric: true,
      width: 80,
      render: (e) => {
        const s = (e.item as PipeOut | FittingOut).size_in;
        return s == null ? <span className="text-warning-fg">Not set</span> : vocab.sizeLabel(s);
      },
      value: (e) => (e.item as PipeOut | FittingOut).size_in,
    };
    const confidenceCol: Column = {
      key: 'confidence',
      label: 'Confidence',
      numeric: true,
      width: 120,
      // Only low confidence is worth reading; the rest would be noise on every row.
      render: (e) =>
        e.item.source === 'manual' ? (
          <span className="text-ink-subtle">By hand</span>
        ) : e.item.confidence < SHOW_CONFIDENCE_BELOW ? (
          // Amber only when it is low enough to put the item in the review queue.
          <span
            className={e.item.confidence < LOW_CONFIDENCE ? 'text-warning-fg' : 'text-ink-muted'}
          >
            {formatPercent(e.item.confidence * 100, 0)}
          </span>
        ) : (
          <span className="sr-only">{formatPercent(e.item.confidence * 100, 0)}</span>
        ),
      value: (e) => (e.item.source === 'manual' ? 2 : e.item.confidence),
    };
    const statusCol: Column = {
      key: 'status',
      label: 'Status',
      width: 104,
      render: (e) => <StatusText status={e.item.status} />,
      value: (e) => STATUS_ORDER[e.item.status],
    };
    switch (kind) {
      case 'pipe':
        return [
          systemCol,
          sizeCol,
          {
            key: 'length',
            label: 'Length',
            numeric: true,
            width: 152,
            render: (e) => {
              const p = e.item as PipeOut;
              return (
                <>
                  {p.existing ? <ExistingMark /> : null}
                  {formatLengthFtIn(p.length_ft)}
                </>
              );
            },
            value: (e) => (e.item as PipeOut).length_ft,
          },
          confidenceCol,
          statusCol,
        ];
      case 'fitting':
        return [
          {
            key: 'type',
            label: 'Type',
            render: (e) => {
              const f = e.item as FittingOut;
              return (
                <>
                  {fittingName(vocab, f.type)}
                  {f.existing ? <ExistingMark after /> : null}
                </>
              );
            },
            value: (e) => fittingName(vocab, (e.item as FittingOut).type),
          },
          systemCol,
          sizeCol,
          confidenceCol,
          statusCol,
        ];
      case 'fixture':
        return [
          {
            key: 'type',
            label: 'Type',
            render: (e) => fixtureName(vocab, (e.item as FixtureOut).type),
            value: (e) => fixtureName(vocab, (e.item as FixtureOut).type),
          },
          {
            key: 'tag',
            label: 'Tag',
            width: 96,
            render: (e) => (e.item as FixtureOut).tag ?? <span className="text-ink-faint">—</span>,
            value: (e) => (e.item as FixtureOut).tag ?? '',
          },
          confidenceCol,
          statusCol,
        ];
    }
  }, [kind, vocab]);
}

const isUnknown = (code: string | null | undefined) =>
  !code || code.toUpperCase() === UNKNOWN_SYSTEM;

/** "Existing" beside a figure: left out of the takeoff unless included. */
function ExistingMark({ after = false }: { after?: boolean }) {
  return (
    <span
      className={cn('text-xs text-ink-subtle', after ? 'ml-1.5' : 'mr-1.5')}
      title="Existing work, left out of the takeoff unless you include it"
    >
      Existing
    </span>
  );
}

/** Quiet status text: verified stands out, the rest stays out of the way. */
function StatusText({ status }: { status: AnyItem['item']['status'] }) {
  if (status === 'verified')
    return (
      <span className="inline-flex items-center gap-1 text-success-fg">
        <Check className="size-3.5" aria-hidden="true" strokeWidth={2.25} />
        Verified
      </span>
    );
  return <span className="text-ink-subtle">{status === 'edited' ? 'Edited' : 'Detected'}</span>;
}

function compare(a: string | number | null, b: string | number | null): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1; // missing values last
  if (b == null) return -1;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true });
}

function entriesOf(kind: ItemKind, model: ReturnType<typeof useViewerModel>): AnyItem[] {
  const { detail, visible } = model;
  switch (kind) {
    case 'pipe':
      return detail.pipes
        .filter((i) => visible('pipe', i.system))
        .map((item) => ({ kind: 'pipe', item }));
    case 'fitting':
      return detail.fittings
        .filter((i) => visible('fitting', i.system))
        .map((item) => ({ kind: 'fitting', item }));
    case 'fixture':
      return detail.fixtures
        .filter((i) => visible('fixture', i.system))
        .map((item) => ({ kind: 'fixture', item }));
  }
}

const FILTERS: { value: TableFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'review', label: 'Needs review' },
  { value: 'unverified', label: 'Unverified' },
];

export function ItemsTable() {
  const { store, actions } = useViewerServices();
  const model = useViewerModel();
  const open = useViewer((s) => s.tableOpen);
  const tab = useViewer((s) => s.tableTab);
  const filter = useViewer((s) => s.tableFilter);
  const selection = useViewer((s) => s.selection);
  const hideReference = useViewer((s) => s.hideReference);
  const tableHeight = useViewer((s) => s.tableHeight);
  const columns = useColumns(tab);
  const [sort, setSort] = useState<{ key: SortKey; dir: Exclude<SortDirection, false> } | null>(
    null,
  );
  const scrollRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportH, setViewportH] = useState(TABLE_HEIGHT);

  const counts = useMemo(
    () => ({
      pipe: model.detail.pipes.length,
      fitting: model.detail.fittings.length,
      fixture: model.detail.fixtures.length,
    }),
    [model.detail],
  );

  // Items on this tab shown only for reference (counted on another sheet or plan).
  const referenceCount = useMemo(
    () =>
      entriesOf(tab, model).filter((e) => itemReference(model.reference, e.kind, e.item)).length,
    [tab, model],
  );
  const total = useMemo(() => entriesOf(tab, model).length, [tab, model]);

  const rows = useMemo(() => {
    let list = entriesOf(tab, model);
    if (hideReference) list = list.filter((e) => !itemReference(model.reference, e.kind, e.item));
    if (filter === 'review') list = list.filter(needsReview);
    if (filter === 'unverified') list = list.filter((e) => e.item.status !== 'verified');
    if (sort) {
      const col = columns.find((c) => c.key === sort.key);
      if (col) {
        const sign = sort.dir === 'asc' ? 1 : -1;
        list = list
          .map((e) => ({ e, v: col.value(e) }))
          .sort((a, b) => {
            const c = compare(a.v, b.v);
            // Keep missing values last in both directions.
            return a.v == null || b.v == null ? c : sign * c;
          })
          .map((x) => x.e);
      }
    }
    return list;
  }, [tab, model, filter, sort, columns, hideReference]);
  const filtered = filter !== 'all' || (hideReference && referenceCount > 0);

  // Keep the selected row in view when the selection changes elsewhere (canvas, review).
  const selectedIndex = useMemo(() => {
    if (selection.size !== 1) return -1;
    const key = [...selection][0];
    return rows.findIndex((e) => itemKey(e.kind, e.item.id) === key);
  }, [selection, rows]);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || selectedIndex < 0) return;
    const top = selectedIndex * ROW_H;
    const header = ROW_H;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + ROW_H > el.scrollTop + el.clientHeight - header)
      el.scrollTop = top - el.clientHeight + header + ROW_H * 2;
  }, [selectedIndex]);

  // Switch to the tab of a single selected item.
  useEffect(() => {
    if (selection.size !== 1) return;
    const key = [...selection][0]!;
    const kind = key.slice(0, key.indexOf(':')) as ItemKind;
    if (kind !== store.get().tableTab) store.set({ tableTab: kind });
  }, [selection, store]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const measure = () => setViewportH(el.clientHeight || TABLE_HEIGHT);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [open]);

  const first = Math.max(0, Math.floor(scrollTop / ROW_H) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((scrollTop + viewportH) / ROW_H) + OVERSCAN);
  const visibleRows = rows.slice(first, last);

  const onSort = (key: SortKey) =>
    setSort((s) =>
      !s || s.key !== key ? { key, dir: 'asc' } : s.dir === 'asc' ? { key, dir: 'desc' } : null,
    );

  // Shift-click selects a range from the last plainly clicked row; Cmd/Ctrl-click toggles.
  const anchorRef = useRef<ItemKey | null>(null);
  const onRowClick = (key: ItemKey, mode: 'single' | 'range' | 'toggle') => {
    const anchorIndex = anchorRef.current
      ? rows.findIndex((e) => itemKey(e.kind, e.item.id) === anchorRef.current)
      : -1;
    if (mode === 'range' && anchorIndex >= 0) {
      const index = rows.findIndex((e) => itemKey(e.kind, e.item.id) === key);
      const [from, to] = index < anchorIndex ? [index, anchorIndex] : [anchorIndex, index];
      store.set({
        selection: new Set(rows.slice(from, to + 1).map((e) => itemKey(e.kind, e.item.id))),
      });
      return;
    }
    if (mode !== 'single') {
      anchorRef.current = key;
      store.set((s) => {
        const next = new Set(s.selection);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return { selection: next };
      });
      return;
    }
    anchorRef.current = key;
    actions.focusItem(key);
  };

  // Drag the top edge to resize; double-click resets. Arrow keys work on the handle too.
  const sectionRef = useRef<HTMLElement>(null);
  const setHeight = (h: number | null) =>
    store.set({
      tableHeight: h == null ? null : Math.round(Math.min(maxHeight(), Math.max(MIN_HEIGHT, h))),
    });
  const onResizeStart = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || !sectionRef.current) return;
    e.preventDefault();
    const startY = e.clientY;
    const startH = sectionRef.current.getBoundingClientRect().height;
    const handle = e.currentTarget;
    handle.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => setHeight(startH - (ev.clientY - startY));
    const up = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', up);
      handle.removeEventListener('pointercancel', up);
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', up);
    handle.addEventListener('pointercancel', up);
  };
  const onResizeKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    const h = sectionRef.current?.getBoundingClientRect().height ?? TABLE_HEIGHT;
    setHeight(h + (e.key === 'ArrowUp' ? 32 : -32));
  };

  return (
    <section
      ref={sectionRef}
      aria-label="Items"
      className="relative flex shrink-0 flex-col border-t border-line bg-surface"
      // Leaves the drawing most of the height on a laptop screen, more rows on a large one.
      style={{
        height: open
          ? tableHeight != null
            ? `${tableHeight}px`
            : `clamp(176px, 27vh, ${TABLE_HEIGHT + 56}px)`
          : undefined,
      }}
    >
      {open ? (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize the items table"
          aria-valuemin={MIN_HEIGHT}
          tabIndex={0}
          title="Drag to resize. Double-click to reset."
          onPointerDown={onResizeStart}
          onDoubleClick={() => setHeight(null)}
          onKeyDown={onResizeKey}
          className="focus-ring-inset group absolute inset-x-0 -top-1 z-10 h-2 cursor-row-resize touch-none"
        >
          <span className="pointer-events-none absolute inset-x-0 top-[3px] h-0.5 bg-accent opacity-0 transition-opacity duration-fast group-hover:opacity-60 group-active:opacity-100" />
        </div>
      ) : null}
      <div className="flex h-11 shrink-0 items-center gap-3 border-b border-line px-3">
        <div role="tablist" aria-label="Item type" className="flex items-center gap-0.5">
          {(['pipe', 'fitting', 'fixture'] as const).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={tab === k}
              onClick={() => store.set({ tableTab: k, tableOpen: true })}
              className={cn(
                'focus-ring flex h-7 items-center gap-1.5 rounded px-2 text-sm font-medium transition-colors duration-fast',
                tab === k && open
                  ? 'bg-muted text-ink'
                  : 'text-ink-muted hover:bg-subtle hover:text-ink',
              )}
            >
              {k === 'pipe' ? 'Pipes' : k === 'fitting' ? 'Fittings' : 'Fixtures'}
              <CountBadge
                count={counts[k]}
                tone={tab === k && open ? 'accent' : 'neutral'}
                className={tab === k && open ? '' : 'bg-transparent'}
              />
            </button>
          ))}
        </div>
        {open ? (
          <>
            <span aria-hidden="true" className="h-5 w-px bg-line" />
            <SegmentedControl
              size="sm"
              aria-label="Filter"
              value={filter}
              onValueChange={(v) => store.set({ tableFilter: v })}
              options={FILTERS}
            />
            {referenceCount > 0 ? (
              <Checkbox
                checked={hideReference}
                onCheckedChange={(v) => store.set({ hideReference: v })}
                label={`Hide reference only (${formatInteger(referenceCount)})`}
                className="text-xs max-lg:hidden"
              />
            ) : null}
          </>
        ) : null}
        <span className="num ml-auto whitespace-nowrap text-xs text-ink-subtle" aria-live="polite">
          {open
            ? filtered
              ? `${formatInteger(rows.length)} of ${formatInteger(total)}`
              : `${formatInteger(rows.length)} ${rows.length === 1 ? 'item' : 'items'}`
            : null}
        </span>
        <IconButton
          label={open ? 'Hide table' : 'Show table'}
          shortcut={<Kbd>T</Kbd>}
          icon={open ? <ChevronDown /> : <ChevronUp />}
          size="sm"
          onClick={() => store.set({ tableOpen: !open })}
        />
      </div>

      {open ? (
        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-auto"
          onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
        >
          {rows.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-4 py-8 text-center duration-fast animate-in fade-in-0">
              <p className="text-sm font-medium text-ink">
                {filtered && total > 0
                  ? filter === 'review'
                    ? 'Nothing here needs review.'
                    : filter === 'unverified'
                      ? 'Everything here is verified.'
                      : 'No items match these filters.'
                  : tab === 'pipe'
                    ? 'No pipe on this sheet yet.'
                    : tab === 'fitting'
                      ? 'No fittings on this sheet yet.'
                      : 'No fixtures on this sheet yet.'}
              </p>
              {filtered && total > 0 ? (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => store.set({ tableFilter: 'all', hideReference: false })}
                >
                  Show all {tab === 'pipe' ? 'pipe' : tab === 'fitting' ? 'fittings' : 'fixtures'}
                </Button>
              ) : (
                <p className="text-xs text-ink-subtle">
                  {tab === 'pipe' ? (
                    <>
                      Draw it with Draw pipe (<Kbd>P</Kbd>).
                    </>
                  ) : tab === 'fitting' ? (
                    <>
                      Add one with Add fitting (<Kbd>F</Kbd>).
                    </>
                  ) : (
                    <>
                      Count them with Count fixture (<Kbd>C</Kbd>) or by example (<Kbd>E</Kbd>).
                    </>
                  )}
                </p>
              )}
            </div>
          ) : (
            <Table dense className="table-fixed select-none">
              <THead>
                <tr>
                  <TH width={28} aria-label="Review" />
                  {columns.map((c) => (
                    <TH
                      key={c.key}
                      numeric={c.numeric}
                      width={c.width}
                      sort={sort?.key === c.key ? sort.dir : false}
                      onSort={() => onSort(c.key)}
                    >
                      {c.label}
                    </TH>
                  ))}
                </tr>
              </THead>
              <TBody>
                {first > 0 ? <tr aria-hidden="true" style={{ height: first * ROW_H }} /> : null}
                {visibleRows.map((entry) => {
                  const key = itemKey(entry.kind, entry.item.id);
                  const flagged = needsReview(entry);
                  // Shown for reference (counted on another sheet or plan): dimmed, with why.
                  const ref = itemReference(model.reference, entry.kind, entry.item);
                  const refText = ref ? referenceLabel(ref) : undefined;
                  return (
                    <TR
                      key={key}
                      interactive
                      selected={selection.has(key)}
                      style={{ height: ROW_H }}
                      tabIndex={0}
                      title={refText}
                      data-reference={ref ? 'true' : undefined}
                      className={cn(
                        'outline-offset-[-2px]',
                        ref && 'text-ink-subtle [&_td]:opacity-70',
                      )}
                      onClick={(e) =>
                        onRowClick(
                          key,
                          e.shiftKey ? 'range' : e.metaKey || e.ctrlKey ? 'toggle' : 'single',
                        )
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onRowClick(key, e.shiftKey ? 'toggle' : 'single');
                        }
                      }}
                    >
                      <TD className="w-7 pr-0">
                        {flagged ? (
                          <span
                            role="img"
                            aria-label="Needs review"
                            className="block size-2 rounded-full bg-review ring-1 ring-surface"
                          />
                        ) : refText ? (
                          <span
                            role="img"
                            aria-label={refText}
                            title={refText}
                            className="block size-2 rounded-full border border-ink-subtle"
                          />
                        ) : null}
                      </TD>
                      {columns.map((c) => (
                        <TD key={c.key} numeric={c.numeric} truncate>
                          {c.render(entry)}
                        </TD>
                      ))}
                    </TR>
                  );
                })}
                {last < rows.length ? (
                  <tr aria-hidden="true" style={{ height: (rows.length - last) * ROW_H }} />
                ) : null}
              </TBody>
            </Table>
          )}
        </div>
      ) : null}
    </section>
  );
}
