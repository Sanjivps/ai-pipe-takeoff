/**
 * Bottom items table: Pipes / Fittings / Fixtures with sortable columns and review filters.
 * Clicking a row selects the item and brings it into view. Rows are windowed so sheets with
 * thousands of pipes scroll smoothly. The table's height can be dragged and is remembered.
 */
import { Check, ChevronDown, ChevronUp, Link2 } from 'lucide-react';
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent as ReactFocusEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';

import type { FittingOut, FixtureOut, ItemKind, PipeOut, SheetOut } from '@/api/types';
import {
  Button,
  Switch,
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
import { itemReference, referenceLabel, type ReferenceRule } from '@/lib/referenceViews';

import { itemKey, type AnyItem, type ItemKey } from '../lib/items';
import { formatLengthFtIn, formatPipeLength, lengthIsProvisional } from '../lib/measure';
import { emptySheetNote } from '../lib/sheetSummary';
import {
  awaitingVerification,
  DISPLAY_STATUS_ORDER,
  displayStatus,
  displayStatusLabel,
  needsReview,
  reviewReasonLabels,
  reviewReasons,
  scheduleMismatch,
} from '../lib/review';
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

/**
 * Columns of the `kind` tab. `counts` is the model's `countsForReview`: an item the takeoff
 * leaves out (reference only, a riser repeat) shows what is missing in muted ink, not amber.
 */
function useColumns(
  kind: ItemKind,
  counts: (entry: AnyItem) => boolean,
  reference: ReferenceRule | undefined,
  sheet: Pick<SheetOut, 'scale' | 'views'>,
): Column[] {
  const vocab = useVocabulary();
  return useMemo(() => {
    const missing = (e: AnyItem) => (counts(e) ? 'text-warning-fg' : 'text-ink-subtle');
    const systemCol = (width?: number): Column => ({
      key: 'system',
      label: 'System',
      width,
      render: (e) => {
        const code = (e.item as PipeOut | FittingOut).system;
        return (
          <span className="flex min-w-0 items-center gap-2">
            <ColorDot color={vocab.systemColor(code)} />
            <span className={cn('truncate', isUnknown(code) && missing(e))}>
              {isUnknown(code) ? 'No system' : vocab.systemName(code)}
            </span>
          </span>
        );
      },
      value: (e) => vocab.systemName((e.item as PipeOut | FittingOut).system),
    });
    const sizeCol: Column = {
      key: 'size',
      label: 'Size',
      numeric: true,
      width: 80,
      render: (e) => {
        const s = (e.item as PipeOut | FittingOut).size_in;
        return s == null ? <span className={missing(e)}>Not set</span> : vocab.sizeLabel(s);
      },
      value: (e) => (e.item as PipeOut | FittingOut).size_in,
    };
    const confidenceCol: Column = {
      key: 'confidence',
      label: 'Confidence',
      numeric: true,
      width: 120,
      render: (e) => <ConfidenceCell entry={e} counts={counts(e)} />,
      value: (e) => (e.item.source === 'manual' ? 2 : e.item.confidence),
    };
    // Last column, no width: it takes the remaining space, so the figures sit close to the
    // item they describe instead of across a wide empty band.
    const statusCol: Column = {
      key: 'status',
      label: 'Status',
      render: (e) => (
        <StatusText
          entry={e}
          counts={counts(e)}
          reference={itemReference(reference, e.kind, e.item) != null}
        />
      ),
      // Sorting by status brings what needs review together, first.
      value: (e) => DISPLAY_STATUS_ORDER[displayStatus(e, counts(e))],
    };
    switch (kind) {
      case 'pipe':
        return [
          systemCol(240),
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
                  {lengthIsProvisional(sheet, p) ? (
                    <span title="Provisional: the sheet’s print size isn’t confirmed">
                      {formatPipeLength(p.length_ft, true)}
                    </span>
                  ) : (
                    formatLengthFtIn(p.length_ft)
                  )}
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
            width: 220,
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
          systemCol(200),
          sizeCol,
          confidenceCol,
          statusCol,
        ];
      case 'fixture':
        return [
          {
            key: 'type',
            label: 'Type',
            width: 240,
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
  }, [kind, vocab, counts, reference, sheet]);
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

/**
 * Confidence, only where it is worth reading (low); the rest would be noise on every row.
 * Amber only while it is what puts the item up for review (not once edited into shape or
 * verified). The schedule check's confidence only flags a pipe (the mismatch is the
 * reason), so such a pipe shows no figure.
 */
function ConfidenceCell({ entry, counts }: { entry: AnyItem; counts: boolean }) {
  const { item } = entry;
  if (item.source === 'manual') return <span className="text-ink-subtle">By hand</span>;
  if (entry.kind === 'pipe' && scheduleMismatch(entry.item)) return null;
  const figure = formatPercent(item.confidence * 100, 0);
  if (item.confidence >= SHOW_CONFIDENCE_BELOW) return <span className="sr-only">{figure}</span>;
  const low = counts && reviewReasons(entry).includes('low-confidence');
  return <span className={low ? 'text-warning-fg' : 'text-ink-muted'}>{figure}</span>;
}

/**
 * Status in words, the same one the inspector shows (`displayStatus`): verified and needs
 * review stand out; edited, unverified and items the takeoff leaves out ("Reference only",
 * "Not counted") stay out of the way.
 */
function StatusText({
  entry,
  counts,
  reference,
}: {
  entry: AnyItem;
  counts: boolean;
  reference: boolean;
}) {
  const status = displayStatus(entry, counts);
  if (status === 'verified')
    return (
      <span className="inline-flex items-center gap-1 text-success-fg">
        <Check className="size-3.5" aria-hidden="true" strokeWidth={2.25} />
        Verified
      </span>
    );
  if (status === 'needs_review')
    return (
      <span
        className="inline-flex items-center gap-1.5 font-medium text-warning-fg"
        title={`Needs review: ${reviewReasonLabels(entry).join('. ')}`}
      >
        <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-warning" />
        Needs review
      </span>
    );
  return <span className="text-ink-subtle">{displayStatusLabel(status, reference)}</span>;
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

const TABS: { kind: ItemKind; label: string }[] = [
  { kind: 'pipe', label: 'Pipes' },
  { kind: 'fitting', label: 'Fittings' },
  { kind: 'fixture', label: 'Fixtures' },
];

/** Height of the tab bar above the rows (px), for "rows visible" on the resize handle. */
const BAR_H = 44;
/** Below this table width (px) the bar drops the item count and lets the filters wrap. */
const COMPACT_BAR = 680;

export function ItemsTable() {
  const { store, actions, readOnly = false } = useViewerServices();
  const model = useViewerModel();
  const open = useViewer((s) => s.tableOpen);
  const tab = useViewer((s) => s.tableTab);
  const filter = useViewer((s) => s.tableFilter);
  const selection = useViewer((s) => s.selection);
  const hideReference = useViewer((s) => s.hideReference);
  const tableHeight = useViewer((s) => s.tableHeight);
  const columns = useColumns(tab, model.countsForReview, model.reference, model.detail.sheet);
  const [sort, setSort] = useState<{ key: SortKey; dir: Exclude<SortDirection, false> } | null>(
    null,
  );
  const scrollRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportH, setViewportH] = useState(TABLE_HEIGHT);
  const ids = useId();
  const tabId = (k: ItemKind) => `${ids}-tab-${k}`;
  const panelId = `${ids}-panel`;
  const tabRefs = useRef<Partial<Record<ItemKind, HTMLButtonElement | null>>>({});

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
    // The items the header counts: flagged and counted in the takeoff.
    if (filter === 'review') list = list.filter((e) => needsReview(e) && model.countsForReview(e));
    if (filter === 'unverified') list = list.filter(awaitingVerification);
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
  const nothingToDraw = emptySheetNote(model.detail.sheet);

  // Keep the selected row in view when the selection changes elsewhere (canvas, review).
  const selectedIndex = useMemo(() => {
    if (selection.size !== 1) return -1;
    const key = [...selection][0];
    return rows.findIndex((e) => itemKey(e.kind, e.item.id) === key);
  }, [selection, rows]);

  /** Scroll so row `index` is in view (below the sticky header). */
  const scrollRowIntoView = (index: number) => {
    const el = scrollRef.current;
    if (!el || index < 0) return;
    const top = index * ROW_H;
    const header = ROW_H;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + ROW_H > el.scrollTop + el.clientHeight - header)
      el.scrollTop = top - el.clientHeight + header + ROW_H * 2;
    // Render the new window now, so the row exists before it is focused.
    setScrollTop(el.scrollTop);
  };
  useEffect(() => {
    scrollRowIntoView(selectedIndex);
  }, [selectedIndex]);

  // Roving focus: one row is the table's Tab stop; arrow keys move it. It follows the
  // selection, so Tab into the table lands on the selected row.
  const [activeIndex, setActiveIndex] = useState(0);
  useEffect(() => {
    if (selectedIndex >= 0) setActiveIndex(selectedIndex);
  }, [selectedIndex]);
  const active = rows.length === 0 ? -1 : Math.min(activeIndex, rows.length - 1);
  const pendingFocus = useRef<number | null>(null);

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
  const activeRendered = active >= first && active < last;

  // Focus a row once it has rendered (after a keyboard move scrolled the window).
  useLayoutEffect(() => {
    const index = pendingFocus.current;
    if (index == null) return;
    const row = scrollRef.current?.querySelector<HTMLElement>(`tr[data-index="${index}"]`);
    if (!row) return;
    pendingFocus.current = null;
    row.focus({ preventScroll: true });
  });

  // Deleted from a focused row: focus (and select) the next row that is still there, or the
  // previous one when the last row went; with no rows left, the item-type tab. Never the page.
  const afterDelete = useRef<{ index: number; rows: readonly AnyItem[]; at: number } | null>(null);
  useLayoutEffect(() => {
    const pending = afterDelete.current;
    if (!pending || pending.rows === rows) return;
    // The delete failed or never happened: stop waiting for it.
    if (Date.now() - pending.at > 5000) {
      afterDelete.current = null;
      return;
    }
    const keyOf = (e: AnyItem) => itemKey(e.kind, e.item.id);
    const focused = pending.rows[pending.index];
    const still = new Set(rows.map(keyOf));
    // Rows refreshed for another reason: keep waiting until the row is gone.
    if (!focused || still.has(keyOf(focused))) return;
    afterDelete.current = null;
    const next =
      pending.rows.slice(pending.index + 1).find((e) => still.has(keyOf(e))) ??
      [...pending.rows.slice(0, pending.index)].reverse().find((e) => still.has(keyOf(e)));
    if (!next) {
      tabRefs.current[tab]?.focus();
      return;
    }
    moveTo(
      rows.findIndex((e) => keyOf(e) === keyOf(next)),
      false,
    );
  }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps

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

  const keyAt = (index: number) => {
    const e = rows[index];
    return e ? itemKey(e.kind, e.item.id) : null;
  };

  /** Move the focus (and the selection) to row `index`. Shift extends from the anchor. */
  const moveTo = (index: number, extend: boolean) => {
    const target = Math.max(0, Math.min(rows.length - 1, index));
    const key = keyAt(target);
    if (!key) return;
    if (extend && !anchorRef.current) anchorRef.current = keyAt(active);
    setActiveIndex(target);
    pendingFocus.current = target;
    scrollRowIntoView(target);
    onRowClick(key, extend ? 'range' : 'single');
  };

  // One handler for every row: arrows, Page Up/Down, Home/End move; Enter/Space select.
  const onRowsKeyDown = (e: ReactKeyboardEvent<HTMLTableSectionElement>) => {
    const row = (e.target as HTMLElement).closest<HTMLElement>('tr[data-index]');
    if (!row || e.altKey) return;
    const index = Number(row.dataset.index);
    const key = keyAt(index);
    if (!key) return;
    const page = Math.max(1, Math.floor(viewportH / ROW_H) - 1);
    const to: Partial<Record<string, number>> = {
      ArrowDown: index + 1,
      ArrowUp: index - 1,
      PageDown: index + page,
      PageUp: index - page,
      Home: 0,
      End: rows.length - 1,
    };
    const target = to[e.key];
    if (target !== undefined && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      moveTo(target, e.shiftKey);
      return;
    }
    if ((e.key === 'Delete' || e.key === 'Backspace') && !readOnly && selection.has(key)) {
      // The viewer's Delete shortcut removes the selection; once the row is gone, the focus
      // moves to the next row (see below) instead of falling back to the page.
      afterDelete.current = { index, rows, at: Date.now() };
      return;
    }
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      setActiveIndex(index);
      onRowClick(key, e.shiftKey || e.metaKey || e.ctrlKey ? 'toggle' : 'single');
    }
  };

  // The active row scrolled out of the rendered window: Tab lands on the list, which hands
  // the focus to that row.
  const onListFocus = (e: ReactFocusEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget || active < 0) return;
    pendingFocus.current = active;
    scrollRowIntoView(active);
  };

  // Item-type tabs: one Tab stop, arrow keys switch.
  const onTabKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    const index = TABS.findIndex((t) => t.kind === tab);
    const next =
      e.key === 'ArrowRight'
        ? (index + 1) % TABS.length
        : e.key === 'ArrowLeft'
          ? (index - 1 + TABS.length) % TABS.length
          : e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? TABS.length - 1
              : null;
    if (next == null) return;
    e.preventDefault();
    const kind = TABS[next]!.kind;
    store.set({ tableTab: kind, tableOpen: true });
    tabRefs.current[kind]?.focus();
  };

  // Drag the top edge to resize; double-click resets. Arrow keys work on the handle too.
  const sectionRef = useRef<HTMLElement>(null);
  const [sectionH, setSectionH] = useState<number | null>(null);
  // Width of the bar: below COMPACT_BAR the item count gives way to the filters (at 200%
  // zoom the table is a few hundred pixels wide), and the filters wrap under the tabs.
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const el = sectionRef.current;
    if (!el || !open) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      setSectionH(Math.round(r.height));
      if (r.width > 0) setCompact(r.width < COMPACT_BAR);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [open]);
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
    const h = sectionRef.current?.getBoundingClientRect().height ?? TABLE_HEIGHT;
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown')
      setHeight(h + (e.key === 'ArrowUp' ? 32 : -32));
    else if (e.key === 'Home') setHeight(MIN_HEIGHT);
    else if (e.key === 'End') setHeight(maxHeight());
    else return;
    e.preventDefault();
  };
  const currentHeight = Math.max(MIN_HEIGHT, tableHeight ?? sectionH ?? TABLE_HEIGHT);
  const rowsShown = Math.max(0, Math.floor((currentHeight - BAR_H - ROW_H) / ROW_H));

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
          aria-valuemax={maxHeight()}
          aria-valuenow={Math.round(currentHeight)}
          aria-valuetext={`${rowsShown} ${rowsShown === 1 ? 'row' : 'rows'} visible`}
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
      <div className="flex min-h-11 shrink-0 items-center gap-3 border-b border-line px-3 py-1.5">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5">
          <div role="tablist" aria-label="Item type" className="flex items-center gap-0.5">
            {TABS.map(({ kind: k, label }) => (
              <button
                key={k}
                ref={(el) => {
                  tabRefs.current[k] = el;
                }}
                id={tabId(k)}
                type="button"
                role="tab"
                aria-selected={tab === k}
                aria-controls={open && tab === k ? panelId : undefined}
                tabIndex={tab === k ? 0 : -1}
                onClick={() => store.set({ tableTab: k, tableOpen: true })}
                onKeyDown={onTabKeyDown}
                className={cn(
                  'focus-ring flex h-7 items-center gap-1.5 rounded px-2 text-sm font-medium transition-colors duration-fast',
                  tab === k && open
                    ? 'bg-muted text-ink'
                    : 'text-ink-muted hover:bg-subtle hover:text-ink',
                )}
              >
                {label}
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
              {compact ? null : <span aria-hidden="true" className="h-5 w-px bg-line" />}
              <SegmentedControl
                size="sm"
                aria-label="Filter"
                value={filter}
                onValueChange={(v) => store.set({ tableFilter: v })}
                options={FILTERS}
              />
              {referenceCount > 0 ? (
                <Switch
                  size="sm"
                  checked={hideReference}
                  onCheckedChange={(v) => store.set({ hideReference: v })}
                  label={
                    <span className="whitespace-nowrap text-xs font-normal text-ink-muted">
                      Hide reference-only items ({formatInteger(referenceCount)})
                    </span>
                  }
                  className="items-center gap-2 max-lg:hidden"
                />
              ) : null}
            </>
          ) : null}
        </div>
        <span
          className={cn(
            'num ml-auto whitespace-nowrap text-xs text-ink-subtle',
            compact && 'sr-only',
          )}
          aria-live="polite"
        >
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
          id={panelId}
          role="tabpanel"
          aria-labelledby={tabId(tab)}
          // Only a Tab stop while the active row is scrolled out of the rendered window.
          tabIndex={rows.length > 0 && !activeRendered ? 0 : -1}
          className="min-h-0 flex-1 overflow-auto outline-none"
          onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
          onFocus={onListFocus}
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
                  : nothingToDraw
                    ? nothingToDraw.title
                    : tab === 'pipe'
                      ? 'No pipe on this sheet yet.'
                      : tab === 'fitting'
                        ? 'No fittings on this sheet yet.'
                        : 'No fixtures on this sheet yet.'}
              </p>
              {filtered && total > 0 ? null : nothingToDraw ? (
                <p className="text-xs text-ink-subtle">{nothingToDraw.detail}</p>
              ) : null}
              {filtered && total > 0 ? (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => store.set({ tableFilter: 'all', hideReference: false })}
                >
                  Show all {tab === 'pipe' ? 'pipe' : tab === 'fitting' ? 'fittings' : 'fixtures'}
                </Button>
              ) : nothingToDraw ? null : (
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
            <Table
              dense
              role="grid"
              aria-label={TABS.find((t) => t.kind === tab)!.label}
              aria-rowcount={rows.length + 1}
              aria-multiselectable="true"
              className="table-fixed select-none"
            >
              <THead>
                <tr aria-rowindex={1}>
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
              <TBody onKeyDown={onRowsKeyDown}>
                {first > 0 ? <tr aria-hidden="true" style={{ height: first * ROW_H }} /> : null}
                {visibleRows.map((entry, localIndex) => {
                  const index = first + localIndex;
                  const key = itemKey(entry.kind, entry.item.id);
                  // Shown for reference (counted on another sheet or plan): dimmed, with why.
                  const ref = itemReference(model.reference, entry.kind, entry.item);
                  const refText = ref ? referenceLabel(ref) : undefined;
                  const selected = selection.has(key);
                  return (
                    <TR
                      key={key}
                      interactive
                      selected={selected}
                      aria-selected={selected}
                      aria-rowindex={index + 2}
                      data-index={index}
                      style={{ height: ROW_H }}
                      tabIndex={index === active ? 0 : -1}
                      title={refText}
                      data-reference={ref ? 'true' : undefined}
                      className={cn(
                        'outline-offset-[-2px]',
                        // Full-strength ink-subtle, never opacity (keeps WCAG AA contrast);
                        // the link icon in the first cell is the visual cue.
                        ref && 'text-ink-subtle',
                      )}
                      onClick={(e) => {
                        setActiveIndex(index);
                        onRowClick(
                          key,
                          e.shiftKey ? 'range' : e.metaKey || e.ctrlKey ? 'toggle' : 'single',
                        );
                      }}
                    >
                      {columns.map((c, ci) => (
                        <TD key={c.key} numeric={c.numeric} truncate>
                          {ci === 0 && refText ? (
                            <span className="flex min-w-0 items-center gap-1.5">
                              <Link2
                                aria-hidden="true"
                                data-reference-icon=""
                                className="size-3.5 shrink-0 text-ink-subtle"
                              />
                              <span className="min-w-0 truncate">{c.render(entry)}</span>
                            </span>
                          ) : (
                            c.render(entry)
                          )}
                          {ci === 0 && refText ? (
                            <span className="sr-only">. {refText}</span>
                          ) : null}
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
