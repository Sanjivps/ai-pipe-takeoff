/**
 * Route `/projects/:projectId/sheets`.
 *
 * No drawings yet: one large drop zone with the three steps of a takeoff. Otherwise: the
 * tab header with the next step (review the next sheet, or view the takeoff), the drawing
 * sets, filters, and the sheets grouped Plumbing / Mechanical / Other sheets. Sheets appear
 * and update as the analysis runs (the sheet list polls while anything is busy). Clicking a
 * sheet opens it in the viewer. Drawings (PDF, DXF, DWG) can also be dropped anywhere on the
 * tab.
 */
import { ArrowRight, ChevronDown, FileText, FileUp, ListChecks, Upload } from 'lucide-react';
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type ReactNode,
} from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import {
  isDocumentBusy,
  isSheetBusy,
  useDocuments,
  useReanalyzeSheet,
  useSheets,
  useTakeoff,
  useUpdateSheet,
} from '@/api/hooks';
import type { DocumentOut, SheetOut } from '@/api/types';
import { ErrorPanel, SectionHeader } from '@/components/layout';
import {
  Button,
  buttonClasses,
  Callout,
  Collapse,
  ConfirmDialog,
  CountBadge,
  EmptyState,
  FileDropzone,
  fileMatchesAccept,
  SegmentedControl,
  Skeleton,
  toast,
  Tooltip,
  type FileRejection,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import { formatBytes, formatInteger } from '@/lib/format';
import { requestFocusWhenReady, useFocusWhenReady } from '@/lib/useFocusWhenReady';

import { useMaxUploadBytes, useMaxUploadPages, useUploads } from './api';
import { DRAWING_ACCEPT, DRAWING_FORMATS } from './cad';
import { DocumentsPanel } from './DocumentsPanel';
import { planPipeNote } from './projectsModel';
import { EditSheetDialog } from './EditSheetDialog';
import { SheetCard } from './SheetCard';
import { TAKEOFF_STEPS } from './takeoffSteps';
import {
  fileNamesOf,
  groupSheets,
  matchesFilters,
  moveToGroupPatch,
  needsAnalysisAfterMove,
  needsReview,
  SHEET_GROUPS,
  sharedSheetNumbers,
  sheetGroupKey,
  sheetLabel,
  verticalByGroup,
  type DisciplineFilter,
  type SheetGroupKey,
} from './sheetModel';

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(272px,1fr))] gap-4';

/** "PDF, DXF or DWG" → "a PDF, DXF or DWG". */
const A_DRAWING = `a ${DRAWING_FORMATS}`;

function reportRejections(rejections: FileRejection[]) {
  if (rejections.length === 0) return;
  const wrongType = rejections.some((r) => !fileMatchesAccept(r.file, DRAWING_ACCEPT));
  toast.error(
    rejections.length === 1 ? 'File not added' : `${rejections.length} files not added`,
    `${rejections.map((r) => r.reason).join(' ')}${wrongType ? ` Upload ${A_DRAWING}.` : ''}`,
  );
}

/** Split dropped/chosen files into accepted drawings (PDF, DXF, DWG) and rejections (type and size). */
function validateFiles(
  files: readonly File[],
  maxBytes: number,
): { accepted: File[]; rejected: FileRejection[] } {
  const accepted: File[] = [];
  const rejected: FileRejection[] = [];
  for (const file of files) {
    if (!fileMatchesAccept(file, DRAWING_ACCEPT)) {
      rejected.push({ file, reason: `${file.name} isn’t a drawing.` });
    } else if (file.size > maxBytes) {
      rejected.push({
        file,
        reason: `${file.name} is ${formatBytes(file.size)}; the limit is ${formatBytes(maxBytes)}.`,
      });
    } else {
      accepted.push(file);
    }
  }
  return { accepted, rejected };
}

/** The drop zone checks type and size itself; say it in the tab's words. */
function rewordRejections(rejections: FileRejection[]): FileRejection[] {
  return rejections.map((r) =>
    fileMatchesAccept(r.file, DRAWING_ACCEPT)
      ? r
      : { ...r, reason: `${r.file.name} isn’t a drawing.` },
  );
}

export function SheetsTab() {
  const { projectId = '' } = useParams();
  const documents = useDocuments(projectId);
  const sheets = useSheets(projectId);
  const uploads = useUploads();
  const maxBytes = useMaxUploadBytes();
  // View-only accounts browse the sheets but can't upload, include, review or edit them.
  const canEdit = useCanEdit();

  const addFiles = useCallback(
    (files: readonly File[]) => {
      const { accepted, rejected } = validateFiles(files, maxBytes);
      reportRejections(rejected);
      if (accepted.length > 0) uploads.add(accepted);
      return accepted.length > 0;
    },
    [uploads, maxBytes],
  );

  let body: ReactNode;
  let dropEnabled = false;
  if (documents.isPending || sheets.isPending) {
    body = <SheetsSkeleton />;
  } else if (!documents.data || !sheets.data) {
    body = (
      <>
        <SectionHeader title="Sheets" />
        <ErrorPanel
          title="Couldn’t load the sheets"
          error={documents.error ?? sheets.error}
          onRetry={() => {
            void documents.refetch();
            void sheets.refetch();
          }}
          showHomeLink={false}
        />
      </>
    );
  } else if (documents.data.length === 0 && uploads.items.length === 0) {
    body = canEdit ? (
      <FirstUpload
        onFiles={(files) => {
          // The dropzone gives way to the sheets list: focus its heading, not <body>.
          if (addFiles(files)) requestFocusWhenReady(SHEETS_HEADING_FOCUS);
        }}
        maxBytes={maxBytes}
      />
    ) : (
      <>
        <SectionHeader title="Sheets" />
        <EmptyState
          variant="section"
          icon={<FileText />}
          title="No drawings yet"
          description="Sheets appear here once an estimator adds the drawing set."
          className="py-16"
        />
      </>
    );
  } else {
    dropEnabled = canEdit;
    body = (
      <SheetsOverview
        projectId={projectId}
        documents={documents.data}
        sheets={sheets.data}
        onAddFiles={canEdit ? addFiles : undefined}
      />
    );
  }

  return (
    <PageDropTarget enabled={dropEnabled} onFiles={addFiles}>
      <div className="flex flex-col gap-6">{body}</div>
    </PageDropTarget>
  );
}

// ------------------------------------------------------------------ upload

/** `useFocusWhenReady` key: the Sheets heading after the first upload. */
const SHEETS_HEADING_FOCUS = 'sheets-heading';

function FirstUpload({
  onFiles,
  maxBytes,
}: {
  onFiles: (files: File[]) => void;
  maxBytes: number;
}) {
  const maxPages = useMaxUploadPages();
  return (
    <>
      <SectionHeader
        title="Sheets"
        description="Start with the drawing set. Sheets appear here as they’re analyzed."
      />
      <FileDropzone
        accept={DRAWING_ACCEPT}
        multiple
        maxSizeBytes={maxBytes}
        onFiles={onFiles}
        onReject={(rejections) => reportRejections(rewordRejections(rejections))}
        title={
          <span className="text-lg font-semibold text-ink">
            Drop the drawing set here, or choose a file
          </span>
        }
        hint={
          <span className="mx-auto block max-w-xl text-sm">
            {DRAWING_FORMATS} up to {formatBytes(maxBytes)}
            {maxPages ? ` and ${formatInteger(maxPages)} pages` : ''}. Drawings exported from CAD
            give the best results. Scanned sets work too: pipe is traced from the images, and you
            check every item.
          </span>
        }
        className="py-16"
      />
      <ol className="grid gap-4 sm:grid-cols-3" aria-label="How a takeoff works">
        {TAKEOFF_STEPS.map((step, i) => (
          <li key={step.title} className="flex gap-3 rounded-md border border-line bg-surface p-4">
            <span
              aria-hidden="true"
              className="flex size-8 shrink-0 items-center justify-center rounded-md border border-line bg-subtle text-ink-subtle [&_svg]:size-4"
            >
              <step.icon />
            </span>
            <div className="min-w-0">
              <p className="text-sm font-semibold text-ink">
                <span className="num mr-1.5 text-ink-subtle">{i + 1}.</span>
                {step.title}
              </p>
              <p className="mt-0.5 text-sm text-ink-muted">{step.text}</p>
            </div>
          </li>
        ))}
      </ol>
    </>
  );
}

function DropOverlay() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-4 z-overlay flex items-center justify-center rounded-lg border-2 border-dashed border-accent bg-accent-subtle/90 duration-fast animate-in fade-in-0"
    >
      <div className="flex flex-col items-center gap-2 text-accent-fg">
        <FileUp className="size-6" />
        <p className="text-lg font-semibold">Drop to add these drawings to the project</p>
      </div>
    </div>
  );
}

/**
 * Drag-and-drop of files anywhere on the tab (drags of text or links are ignored). Drops
 * already handled by a child (e.g. a FileDropzone) are left alone.
 */
function PageDropTarget({
  enabled,
  onFiles,
  children,
}: {
  enabled: boolean;
  onFiles: (files: File[]) => void;
  children: ReactNode;
}) {
  const [active, setActive] = useState(false);
  const depth = useRef(0);
  const accepts = (e: DragEvent) => enabled && Array.from(e.dataTransfer.types).includes('Files');
  const reset = () => {
    depth.current = 0;
    setActive(false);
  };

  return (
    <div
      className="relative"
      onDragEnter={(e) => {
        if (!accepts(e)) return;
        e.preventDefault();
        depth.current += 1;
        setActive(true);
      }}
      onDragOver={(e) => {
        if (accepts(e)) e.preventDefault();
      }}
      onDragLeave={(e) => {
        if (!accepts(e)) return;
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setActive(false);
      }}
      onDrop={(e) => {
        if (!accepts(e) || e.isDefaultPrevented()) {
          reset();
          return;
        }
        e.preventDefault();
        reset();
        onFiles(Array.from(e.dataTransfer.files));
      }}
    >
      {children}
      {active ? <DropOverlay /> : null}
    </div>
  );
}

// ------------------------------------------------------------------ overview

/** The card of one sheet on screen (SheetCard marks its article with `data-sheet-id`). */
function findCard(root: HTMLElement | null, sheetId: string): HTMLElement | null {
  if (!root) return null;
  return (
    Array.from(root.querySelectorAll<HTMLElement>('[data-sheet-id]')).find(
      (el) => el.dataset.sheetId === sheetId,
    ) ?? null
  );
}

const DEFAULT_COLLAPSED: Record<SheetGroupKey, boolean> = {
  plumbing: false,
  mechanical: false,
  other: true,
};

function useSheetFilters() {
  const [params, setParams] = useSearchParams();
  const raw = params.get('discipline');
  const discipline: DisciplineFilter = raw === 'plumbing' || raw === 'mechanical' ? raw : 'all';
  const needsReviewOnly = params.get('review') === '1';

  const update = (change: { discipline?: DisciplineFilter; needsReviewOnly?: boolean }) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        const d = change.discipline ?? discipline;
        const r = change.needsReviewOnly ?? needsReviewOnly;
        if (d === 'all') next.delete('discipline');
        else next.set('discipline', d);
        if (r) next.set('review', '1');
        else next.delete('review');
        return next;
      },
      { replace: true },
    );
  return { discipline, needsReviewOnly, update };
}

function SheetsOverview({
  projectId,
  documents,
  sheets,
  onAddFiles,
}: {
  projectId: string;
  documents: DocumentOut[];
  sheets: SheetOut[];
  /** Left out for view-only accounts: no uploads, and the sheet cards are read-only. */
  onAddFiles?: (files: File[]) => void;
}) {
  const uploads = useUploads();
  const readOnly = !onAddFiles;
  const filters = useSheetFilters();
  // Back from the viewer, "Back to sheets" names the sheet that was open (see below).
  const location = useLocation();
  const navigate = useNavigate();
  const fromSheet = (location.state as { fromSheet?: unknown } | null)?.fromSheet;
  // A sheet under "Other sheets" opens its group, closed by default, to come back to it.
  const [collapsed, setCollapsed] = useState<Partial<Record<SheetGroupKey, boolean>>>(() => {
    const back = sheets.find((s) => s.id === fromSheet);
    return back && sheetGroupKey(back) === 'other' ? { other: false } : {};
  });
  const [editing, setEditing] = useState<SheetOut | null>(null);
  // The sheet stays set while the confirm closes, so its title doesn't change mid-animation.
  const [reanalyzing, setReanalyzing] = useState<{ sheet: SheetOut; open: boolean } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const { mutate: patchSheet } = useUpdateSheet(projectId);
  const { mutate: reanalyze } = useReanalyzeSheet(projectId);

  const groups = useMemo(() => groupSheets(sheets), [sheets]);
  // Sheet numbers that appear in more than one file (or twice in one): cards name the file.
  const shared = useMemo(
    () => sharedSheetNumbers(sheets, fileNamesOf(documents)),
    [sheets, documents],
  );
  const { discipline, needsReviewOnly } = filters;
  const visible = useMemo(
    () => groupSheets(sheets.filter((s) => matchesFilters(s, { discipline, needsReviewOnly }))),
    [sheets, discipline, needsReviewOnly],
  );
  const reviewQueue = useMemo(() => sheets.filter(needsReview).length, [sheets]);
  const headingRef = useRef<HTMLHeadingElement>(null);
  useFocusWhenReady(SHEETS_HEADING_FOCUS, headingRef);

  // Once the change shows: if the card went (filtered out) and took focus with it, focus the
  // next card's review toggle (or the previous card's, when it was the last one).
  useLayoutEffect(() => {
    const pending = refocus.current;
    const grid = gridRef.current;
    if (!pending || !grid) return;
    if (sheets.find((s) => s.id === pending.id)?.reviewed !== pending.reviewed) return;
    refocus.current = null;
    const card = (id: string) => findCard(grid, id);
    if (card(pending.id)) return;
    const active = document.activeElement;
    if (active && active !== document.body && document.contains(active)) return;
    const i = pending.order.indexOf(pending.id);
    const candidates = [...pending.order.slice(i + 1), ...pending.order.slice(0, i).reverse()];
    for (const id of candidates) {
      const next = card(id);
      const target =
        next?.querySelector<HTMLElement>('[data-review-toggle]:not(:disabled)') ??
        next?.querySelector<HTMLElement>('[data-sheet-open]');
      if (target) {
        target.focus();
        return;
      }
    }
    // None left in this view: the empty state's Clear filters.
    document.querySelector<HTMLElement>('[data-sheets-empty-action]')?.focus();
  }, [sheets, visible]);

  // Back from the viewer ("Back to sheets" carries the sheet): the list scrolls to that card
  // and focus lands on its link, so a reviewer picks up where they left off. Once only: the
  // state is cleared so a refresh doesn't repeat it.
  const [returnedTo, setReturnedTo] = useState<string | null>(null);
  useLayoutEffect(() => {
    if (typeof fromSheet !== 'string') return;
    const card = findCard(gridRef.current, fromSheet);
    if (card) {
      // Focus now, so the page's heading doesn't take it; scroll on the next frame, after the
      // scroll restoration's reset to the top for a new page.
      card.querySelector<HTMLElement>('[data-sheet-open]')?.focus({ preventScroll: true });
      requestAnimationFrame(() => card.scrollIntoView({ block: 'center' }));
      setReturnedTo(fromSheet);
    }
    // Not on screen (filtered out, or in a closed group): the page opens as usual.
    navigate(`${location.pathname}${location.search}`, {
      replace: true,
      state: null,
      preventScrollReset: true,
    });
  }, [fromSheet, location.pathname, location.search, navigate]);
  useEffect(() => {
    if (!returnedTo) return;
    const timer = window.setTimeout(() => setReturnedTo(null), 1600);
    return () => window.clearTimeout(timer);
  }, [returnedTo]);
  // Sheet numbers the takeoff counts more than once (two included copies).
  const countedTwice = useMemo(
    () => [
      ...new Set(sheets.filter((s) => shared.get(s.id)?.countedTwice).map((s) => sheetLabel(s))),
    ],
    [sheets, shared],
  );
  // The sheets in the takeoff, wherever they are listed (a riser diagram under Other sheets
  // too): the same set as the tab's "to review" count and the header's "Sheets reviewed".
  const takeoffSheets = useMemo(() => sheets.filter((s) => s.included), [sheets]);
  // Those on the plans (Plumbing and Mechanical): what decides whether the takeoff is by hand.
  const planTakeoffSheets = useMemo(
    () => [...groups.plumbing, ...groups.mechanical].filter((s) => s.included),
    [groups],
  );

  const onIncludedChange = useCallback(
    (sheet: SheetOut, included: boolean) => patchSheet({ sheetId: sheet.id, patch: { included } }),
    [patchSheet],
  );
  // Marking a sheet reviewed with "Not reviewed" on hides its card, and focus with it: the
  // cards on screen are noted first, so focus can move on to the next one (see below).
  const gridRef = useRef<HTMLDivElement>(null);
  const refocus = useRef<{ id: string; reviewed: boolean; order: string[] } | null>(null);
  const onReviewedChange = useCallback(
    (sheet: SheetOut, reviewed: boolean) => {
      const cards = gridRef.current?.querySelectorAll<HTMLElement>('[data-sheet-id]') ?? [];
      refocus.current = {
        id: sheet.id,
        reviewed,
        order: Array.from(cards, (el) => el.dataset.sheetId ?? ''),
      };
      // A card the filters now hide ("Not reviewed" on) leaves without a trace: say what
      // happened, with Undo to bring it back. A card that stays shows its own Reviewed state.
      const view = { discipline, needsReviewOnly };
      const leaves = matchesFilters(sheet, view) && !matchesFilters({ ...sheet, reviewed }, view);
      patchSheet(
        { sheetId: sheet.id, patch: { reviewed } },
        {
          onSuccess: () => {
            if (!leaves || !reviewed) return;
            const left = sheets.filter((s) => s.id !== sheet.id && needsReview(s)).length;
            const sheetsLeft =
              left > 0
                ? `${formatInteger(left)} ${left === 1 ? 'sheet' : 'sheets'} left to review.`
                : 'Every takeoff sheet is reviewed.';
            const open = sheet.status === 'ready' ? Math.max(0, sheet.counts.needs_review ?? 0) : 0;
            toast.undo(
              `${sheetLabel(sheet)} marked reviewed`,
              () => patchSheet({ sheetId: sheet.id, patch: { reviewed: false } }),
              {
                description:
                  open > 0
                    ? `${formatInteger(open)} ${open === 1 ? 'item still needs' : 'items still need'} review. ${sheetsLeft}`
                    : sheetsLeft,
              },
            );
          },
          onError: () => {
            if (refocus.current?.id === sheet.id) refocus.current = null;
          },
        },
      );
    },
    [patchSheet, sheets, discipline, needsReviewOnly],
  );
  // The card's "Re-analyze sheet…" asks first, with the viewer's wording.
  const onReanalyze = useCallback((sheet: SheetOut) => setReanalyzing({ sheet, open: true }), []);
  const runReanalyze = useCallback(
    (sheet: SheetOut) =>
      reanalyze(
        { sheetId: sheet.id },
        {
          onSuccess: () =>
            toast.info(
              `Re-analyzing ${sheetLabel(sheet)}`,
              'Your corrections and items you marked verified are kept.',
            ),
        },
      ),
    [reanalyze],
  );

  // Working through "Other sheets" (e.g. sorting a scanned set) keeps it open, even once
  // the takeoff groups fill up and its default would be collapsed.
  const keepOpen = useCallback((sheet: SheetOut) => {
    const key = sheetGroupKey(sheet);
    setCollapsed((c) => (key in c ? c : { ...c, [key]: false }));
  }, []);
  const onEdit = useCallback(
    (sheet: SheetOut) => {
      keepOpen(sheet);
      setEditing(sheet);
    },
    [keepOpen],
  );

  const onMoveToGroup = useCallback(
    (sheet: SheetOut, group: 'plumbing' | 'mechanical') => {
      keepOpen(sheet);
      patchSheet(
        { sheetId: sheet.id, patch: moveToGroupPatch(sheet, group) },
        {
          onSuccess: () => {
            const where = group === 'plumbing' ? 'Plumbing' : 'Mechanical';
            if (needsAnalysisAfterMove(sheet)) {
              reanalyze({ sheetId: sheet.id });
              toast.info(`${sheetLabel(sheet)} listed under ${where}`, 'Analyzing it now.');
            } else {
              toast.success(`${sheetLabel(sheet)} listed under ${where}`);
            }
          },
        },
      );
    },
    [keepOpen, patchSheet, reanalyze],
  );

  // "Other sheets" opens by default when it is all there is (e.g. a scanned set), or when
  // it holds scanned sheets counted in the takeoff: those are taken off by hand.
  const noTakeoffGroups = groups.plumbing.length === 0 && groups.mechanical.length === 0;
  // Scans counted in the takeoff are taken off by hand, and a sheet in the takeoff still to
  // review (a riser diagram) is part of the review: either keeps the group open. With "Not
  // reviewed" on, the sheets left to review under Other sheets show too.
  const otherToReview = groups.other.filter(needsReview).length;
  const otherNeedsWork =
    groups.other.some((s) => s.is_raster && s.included) ||
    otherToReview > 0 ||
    (needsReviewOnly && visible.other.length > 0);
  const isCollapsed = (key: SheetGroupKey) =>
    collapsed[key] ??
    (key === 'other' ? !(noTakeoffGroups || otherNeedsWork) : DEFAULT_COLLAPSED[key]);

  const scanned = documents.filter((d) => d.kind === 'raster' || d.kind === 'mixed');
  // Scanned sheets traced from the image (has_vector) carry detections to check.
  const traced = sheets.some(
    (s) =>
      s.is_raster &&
      s.has_vector &&
      s.status !== 'skipped' &&
      scanned.some((d) => d.id === s.document_id),
  );
  const preparing = documents.filter(
    (d) => isDocumentBusy(d) && !sheets.some((s) => s.document_id === d.id),
  );
  const anyBusy = sheets.some(isSheetBusy) || documents.some(isDocumentBusy);
  const allReviewed =
    !anyBusy && takeoffSheets.length > 0 && takeoffSheets.every((s) => s.reviewed);
  const handOnly =
    planTakeoffSheets.length > 0 && planTakeoffSheets.every((s) => s.is_raster) && !traced;
  // The review queue in group order (Plumbing, then Mechanical), as the viewer steps it.
  const nextToReview = [...groups.plumbing, ...groups.mechanical, ...groups.other].find(
    needsReview,
  );
  const filtered = filters.discipline !== 'all' || filters.needsReviewOnly;
  const nothingVisible = SHEET_GROUPS.every((g) => visible[g.key].length === 0);
  const clearFilters = () => filters.update({ discipline: 'all', needsReviewOnly: false });

  const onFileInput = (event: ChangeEvent<HTMLInputElement>) => {
    onAddFiles?.(Array.from(event.target.files ?? []));
    event.target.value = '';
  };
  const addDrawings = readOnly ? null : (
    <Button size="sm" leftIcon={<Upload />} onClick={() => fileInput.current?.click()}>
      Add drawings
    </Button>
  );

  // The drawing sets fold into a "2 drawing sets" control beside the filters, so the sheets
  // start higher up. The full list shows inline while an upload, an analysis or a failure
  // needs to be seen.
  const setsNeedAttention =
    uploads.items.length > 0 || documents.some((d) => isDocumentBusy(d) || d.status === 'error');
  const setsCompact = sheets.length > 0 && !setsNeedAttention;
  const [setsOpen, setSetsOpen] = useState(false);
  const setsId = useId();

  // Vertical pipe between floors, per group: the Measured pipe the header shows is the plan
  // pipe on the groups' lines plus this.
  const takeoff = useTakeoff(projectId);
  const vertical = useMemo(
    () => verticalByGroup(takeoff.data?.lines, [...groups.plumbing, ...groups.mechanical]),
    [takeoff.data, groups],
  );

  // Once every sheet is reviewed, the next step depends on the takeoff's approval. Until the
  // takeoff has loaded, the sentence says only what is known.
  const approval = takeoff.data ? takeoff.data.approval : undefined;
  const approved = Boolean(approval?.approved);
  const approvalStale = approved && Boolean(approval?.stale);
  // Items still to review in the takeoff (the Takeoff tab's "items still need review"): an
  // approval with some open is not a finished review.
  const openItems = Math.max(0, takeoff.data?.summary.items_to_review ?? 0);
  const itemsOpen = approved && !approvalStale && openItems > 0;
  const itemsPhrase = `${formatInteger(openItems)} ${openItems === 1 ? 'item' : 'items'}`;
  // The first sheet in the takeoff with items to review, in group order (as the viewer steps).
  const nextWithItems = itemsOpen
    ? [...groups.plumbing, ...groups.mechanical, ...groups.other].find(
        (s) => s.included && s.status === 'ready' && (s.counts.needs_review ?? 0) > 0,
      )
    : undefined;
  const description = readOnly
    ? 'Open a sheet to see what was found on it.'
    : allReviewed
      ? approval === undefined
        ? 'Every takeoff sheet is reviewed.'
        : approvalStale
          ? 'Every takeoff sheet is reviewed. The quantities changed after the takeoff was approved, so approve it again.'
          : itemsOpen
            ? `Every takeoff sheet is reviewed. The takeoff was approved with ${itemsPhrase} still needing review.`
            : approved
              ? 'Every takeoff sheet is reviewed and the takeoff is approved.'
              : 'Every takeoff sheet is reviewed. The takeoff is ready to approve.'
      : anyBusy && sheets.length === 0
        ? 'Sheets appear here as the analysis reads them.'
        : handOnly
          ? 'Open each sheet to set its scale, trace pipe and count fittings and fixtures with the drawing tools, then mark it reviewed.'
          : 'Open each sheet, check what was found against the drawing, then mark it reviewed.';

  const primary = readOnly ? null : allReviewed && nextWithItems ? (
    <Tooltip
      content={`${itemsPhrase} still ${openItems === 1 ? 'needs' : 'need'} review. Opens ${sheetLabel(nextWithItems)}.`}
    >
      <Link
        to={`/projects/${projectId}/sheets/${nextWithItems.id}`}
        className={buttonClasses({ variant: 'primary' })}
      >
        Review items
        <ArrowRight aria-hidden="true" />
      </Link>
    </Tooltip>
  ) : allReviewed ? (
    <Link to={`/projects/${projectId}/takeoff`} className={buttonClasses({ variant: 'primary' })}>
      View takeoff
      <ArrowRight aria-hidden="true" />
    </Link>
  ) : nextToReview ? (
    <Tooltip
      content={`${formatInteger(reviewQueue)} ${reviewQueue === 1 ? 'sheet' : 'sheets'} to review. Opens ${sheetLabel(nextToReview)}.`}
    >
      <Link
        to={`/projects/${projectId}/sheets/${nextToReview.id}?review=1`}
        className={buttonClasses({ variant: 'primary' })}
      >
        Review next sheet
        <ArrowRight aria-hidden="true" />
      </Link>
    </Tooltip>
  ) : null;

  return (
    <>
      <SectionHeader
        title="Sheets"
        description={description}
        actions={primary}
        headingRef={headingRef}
      />

      {scanned.length > 0 ? (
        <Callout
          tone="warning"
          title={
            traced
              ? 'Scanned drawings: check every item and calibrate each sheet’s scale'
              : 'Scanned drawings: take these sheets off by hand'
          }
        >
          {traced
            ? 'Pipe, labels and tags were traced from the images, so expect missed or misread items. A PDF exported from CAD gives far better results.'
            : 'These sheets are images, so pipe can’t be found automatically. Open a sheet to set its scale, trace pipe and count fixtures with the drawing tools. For an automatic takeoff, ask for the PDF exported from CAD.'}
        </Callout>
      ) : null}

      {countedTwice.length > 0 ? (
        <Callout
          tone="warning"
          title={
            countedTwice.length === 1
              ? `${countedTwice[0]} is counted twice`
              : `${countedTwice.length} sheets are counted twice`
          }
        >
          {countedTwice.length === 1
            ? 'Two drawing sets in the takeoff have this sheet number. '
            : `Two drawing sets in the takeoff have each of these sheet numbers (${countedTwice.join(', ')}). `}
          {readOnly
            ? 'An estimator can turn off In takeoff on the copy that isn’t needed.'
            : `Turn off In takeoff on the ${countedTwice.length === 1 ? 'copy' : 'copies'} you don’t need.`}
        </Callout>
      ) : null}

      {readOnly ? null : (
        <input
          ref={fileInput}
          type="file"
          accept={DRAWING_ACCEPT}
          multiple
          data-upload="drawings"
          className="sr-only"
          tabIndex={-1}
          aria-hidden="true"
          onChange={onFileInput}
        />
      )}

      {setsCompact ? null : (
        <DocumentsPanel
          projectId={projectId}
          documents={documents}
          sheets={sheets}
          uploads={uploads}
          actions={addDrawings}
        />
      )}

      {preparing.map((doc) => (
        <section key={doc.id} aria-label={`Reading ${doc.filename}`} aria-busy="true">
          <div className={GRID}>
            {Array.from({ length: Math.min(Math.max(doc.page_count, 4), 8) }, (_, i) => (
              <SheetCardSkeleton key={i} />
            ))}
          </div>
        </section>
      ))}

      {sheets.length > 0 ? (
        // Pulled up to the section header: the filters and drawing sets are its controls.
        <div className="-mt-2 flex flex-col">
          <div className="flex flex-wrap items-center gap-3">
            <div
              className="flex flex-wrap items-center gap-3"
              role="toolbar"
              aria-label="Filter sheets"
            >
              <SegmentedControl
                aria-label="Discipline"
                value={filters.discipline}
                onValueChange={(discipline) => filters.update({ discipline })}
                options={[
                  { value: 'all', label: <FilterLabel text="All" count={sheets.length} /> },
                  {
                    value: 'plumbing',
                    label: <FilterLabel text="Plumbing" count={groups.plumbing.length} />,
                    disabled: groups.plumbing.length === 0 && filters.discipline !== 'plumbing',
                  },
                  {
                    value: 'mechanical',
                    label: <FilterLabel text="Mechanical" count={groups.mechanical.length} />,
                    disabled: groups.mechanical.length === 0 && filters.discipline !== 'mechanical',
                  },
                ]}
              />
              <FilterChip
                pressed={filters.needsReviewOnly}
                onPressedChange={(needsReviewOnly) => filters.update({ needsReviewOnly })}
                count={reviewQueue}
                disabled={reviewQueue === 0 && !filters.needsReviewOnly}
              >
                Not reviewed
              </FilterChip>
              {filtered ? (
                <Button variant="ghost" size="sm" onClick={clearFilters}>
                  Clear filters
                </Button>
              ) : null}
            </div>
            {setsCompact ? (
              <div className="ml-auto flex items-center gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  leftIcon={<FileText />}
                  aria-expanded={setsOpen}
                  aria-controls={setsId}
                  onClick={() => setSetsOpen((open) => !open)}
                  className="text-ink-muted"
                >
                  {formatInteger(documents.length)}{' '}
                  {documents.length === 1 ? 'drawing set' : 'drawing sets'}
                  <ChevronDown
                    aria-hidden="true"
                    className={cn(
                      'transition-transform duration-base ease-out motion-reduce:transition-none',
                      !setsOpen && '-rotate-90',
                    )}
                  />
                </Button>
                {addDrawings}
              </div>
            ) : null}
          </div>
          {setsCompact ? (
            <Collapse open={setsOpen} id={setsId}>
              {/* Padding inside the clipped box: closed, it takes no space at all. */}
              <div className="pt-3">
                <DocumentsPanel
                  projectId={projectId}
                  documents={documents}
                  sheets={sheets}
                  uploads={uploads}
                  bare
                />
              </div>
            </Collapse>
          ) : null}
        </div>
      ) : null}

      {nothingVisible && sheets.length > 0 ? (
        <EmptyState
          variant="section"
          icon={<ListChecks />}
          title={
            filters.needsReviewOnly
              ? 'Nothing left to review here'
              : 'No sheets match these filters'
          }
          description={
            filters.needsReviewOnly
              ? 'Every included sheet in this view is marked reviewed.'
              : 'Try another discipline, or clear the filters.'
          }
          action={
            filtered ? (
              <Button onClick={clearFilters} data-sheets-empty-action="">
                Clear filters
              </Button>
            ) : undefined
          }
        />
      ) : null}

      <div ref={gridRef} className="contents">
        {SHEET_GROUPS.map((group) => {
          const list = visible[group.key];
          if (list.length === 0) return null;
          return (
            <SheetGroup
              key={group.key}
              title={group.title}
              description={group.description}
              sheets={list}
              all={groups[group.key]}
              showStats={group.key !== 'other'}
              toReview={group.key === 'other' ? otherToReview : 0}
              vertical={vertical[group.key]}
              collapsed={isCollapsed(group.key)}
              onToggle={() => setCollapsed((c) => ({ ...c, [group.key]: !isCollapsed(group.key) }))}
            >
              {list.map((sheet) => (
                <SheetCard
                  key={sheet.id}
                  highlighted={returnedTo === sheet.id}
                  sheet={sheet}
                  source={shared.get(sheet.id)?.source}
                  countedTwice={shared.get(sheet.id)?.countedTwice}
                  href={`/projects/${projectId}/sheets/${sheet.id}`}
                  readOnly={readOnly}
                  onIncludedChange={onIncludedChange}
                  onReviewedChange={onReviewedChange}
                  onEdit={onEdit}
                  onReanalyze={onReanalyze}
                  onMoveToGroup={onMoveToGroup}
                />
              ))}
            </SheetGroup>
          );
        })}
      </div>

      {readOnly ? null : (
        <>
          <EditSheetDialog projectId={projectId} sheet={editing} onClose={() => setEditing(null)} />
          <ConfirmDialog
            open={reanalyzing?.open ?? false}
            onOpenChange={(open) => {
              if (!open) setReanalyzing((r) => (r ? { ...r, open: false } : r));
            }}
            title={
              reanalyzing ? `Re-analyze ${sheetLabel(reanalyzing.sheet)}?` : 'Re-analyze the sheet?'
            }
            description="Detection runs again on this sheet. Your corrections and items you marked verified are kept."
            confirmLabel="Re-analyze sheet"
            onConfirm={() => {
              if (reanalyzing) runReanalyze(reanalyzing.sheet);
            }}
          />
        </>
      )}
    </>
  );
}

function FilterLabel({ text, count }: { text: string; count: number }) {
  return (
    <span className="inline-flex items-baseline gap-1.5">
      {text}
      <span className="num text-xs font-normal text-ink-subtle">{count}</span>
    </span>
  );
}

/**
 * A toggle filter that reads like the segmented control next to it: "Not reviewed 2" (sheets
 * not yet marked reviewed; "Needs review" is kept for flagged items).
 */
function FilterChip({
  pressed,
  onPressedChange,
  count,
  disabled,
  children,
}: {
  pressed: boolean;
  onPressedChange: (pressed: boolean) => void;
  count: number;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      disabled={disabled}
      onClick={() => onPressedChange(!pressed)}
      className={cn(
        'focus-ring inline-flex h-8 items-center gap-1.5 rounded border px-3 text-sm font-medium shadow-xs',
        'transition-colors duration-fast disabled:cursor-not-allowed disabled:opacity-50',
        pressed
          ? 'border-accent-muted bg-accent-subtle text-accent-fg'
          : 'border-line-strong bg-surface text-ink-muted hover:border-line-hover hover:text-ink',
      )}
    >
      {children}
      <CountBadge count={count} />
    </button>
  );
}

const PLAN_PIPE_HINT =
  'New pipe measured on the plans of this group’s sheets in the takeoff. Vertical pipe between floors is counted in Measured pipe and on the Takeoff tab.';
const PLAN_PIPE_HINT_VERTICAL =
  'New pipe measured on the plans of this group’s sheets in the takeoff, then the vertical pipe between floors from its riser marks. Together they make this group’s Measured pipe, as on the Takeoff tab.';

function SheetGroup({
  title,
  description,
  sheets,
  all,
  showStats,
  toReview = 0,
  vertical = 0,
  collapsed,
  onToggle,
  children,
}: {
  title: string;
  description?: string;
  /** Sheets shown (after filters). */
  sheets: SheetOut[];
  /** Every sheet of the group, for the stats line. */
  all: SheetOut[];
  showStats: boolean;
  /**
   * Sheets in the takeoff left to review in a group without the stats line (Other sheets):
   * "· 1 to review" after the count, so a collapsed group says why the tab counts it.
   */
  toReview?: number;
  /** Vertical pipe between floors counted from this group's riser marks (LF). */
  vertical?: number;
  collapsed: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const id = `sheet-group-${title.toLowerCase().replace(/\W+/g, '-')}`;
  const included = all.filter((s) => s.included);
  const reviewed = included.filter((s) => s.reviewed).length;
  // New pipe measured on the plans, as the takeoff counts it (reference-only pipe is already
  // left out of each sheet's pipe_ft). Vertical pipe between floors, then existing and
  // reference pipe follow, muted: plan + vertical is this group's share of Measured pipe.
  const feet = included.reduce((sum, s) => sum + (s.counts.pipe_ft || 0), 0);
  const existingFeet = included.reduce((sum, s) => sum + (s.counts.existing_pipe_ft || 0), 0);
  const referenceFeet = included.reduce((sum, s) => sum + (s.counts.reference_pipe_ft || 0), 0);
  const verticalNote = vertical >= 0.5 ? `+${formatInteger(vertical)} LF vertical` : null;
  const extra = [
    verticalNote,
    planPipeNote({ existing_pipe_ft: existingFeet, reference_pipe_ft: referenceFeet }),
  ].filter(Boolean);

  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-3">
      <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-6 gap-y-1 border-b border-line pb-2">
        <h3 id={`${id}-title`} className="text-base font-semibold text-ink">
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-controls={id}
            onClick={onToggle}
            className="focus-ring -ml-1.5 inline-flex h-8 items-center gap-2 rounded px-1.5 transition-colors duration-fast hover:bg-ink/[0.04]"
          >
            <ChevronDown
              aria-hidden="true"
              className={cn(
                'size-4 text-ink-subtle transition-transform duration-base motion-reduce:transition-none ease-out',
                collapsed && '-rotate-90',
              )}
            />
            {title}
            <span className="num text-sm font-normal text-ink-subtle">
              {sheets.length === all.length
                ? `${sheets.length} ${sheets.length === 1 ? 'sheet' : 'sheets'}`
                : `${sheets.length} of ${all.length} sheets`}
              {toReview > 0 ? (
                <span className="text-ink-muted"> · {formatInteger(toReview)} to review</span>
              ) : null}
            </span>
          </button>
        </h3>
        {showStats && included.length > 0 ? (
          <p className="num flex flex-wrap items-baseline gap-x-2 text-sm text-ink-muted">
            <span>
              {reviewed} of {included.length} reviewed
            </span>
            <span aria-hidden="true" className="text-ink-faint">
              ·
            </span>
            <span>
              <Tooltip content={verticalNote ? PLAN_PIPE_HINT_VERTICAL : PLAN_PIPE_HINT}>
                <span className="cursor-help underline decoration-ink-faint/60 decoration-dotted underline-offset-4">
                  <span className="font-medium text-ink">{formatInteger(feet)} LF</span> on the
                  plans
                </span>
              </Tooltip>
              {extra.length > 0 ? (
                <span className="ml-2 text-xs text-ink-subtle">{extra.join(' · ')}</span>
              ) : null}
            </span>
          </p>
        ) : null}
      </div>
      {description && !collapsed ? (
        <p className="-mt-1 text-sm text-ink-subtle">{description}</p>
      ) : null}
      <div
        id={id}
        hidden={collapsed}
        className={cn(GRID, !collapsed && 'duration-base animate-in fade-in-0 slide-in-from-top-1')}
      >
        {collapsed ? null : children}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ skeletons

function SheetCardSkeleton() {
  return (
    <div className="overflow-hidden rounded-md border border-line bg-surface" aria-hidden="true">
      <Skeleton className="aspect-[3/2] w-full rounded-none" />
      <div className="flex flex-col gap-2 px-3 pb-3 pt-2.5">
        <Skeleton className="h-4 w-16" />
        <Skeleton className="h-3 w-40" />
        <Skeleton className="mt-1 h-3 w-28" />
        <Skeleton className="h-3.5 w-44" />
      </div>
      <div className="flex items-center justify-between border-t border-line px-3 py-3">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-6 w-24" />
      </div>
    </div>
  );
}

function SheetsSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading sheets">
      <div className="flex items-end justify-between">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-6 w-24" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <Skeleton className="h-8 w-40" />
      </div>
      <div className="overflow-hidden rounded-md border border-line bg-surface">
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <Skeleton className="h-4 w-28" />
          <Skeleton className="h-7 w-28" />
        </div>
        <div className="flex items-center gap-3 px-4 py-3">
          <Skeleton className="size-8" />
          <div className="flex flex-col gap-1.5">
            <Skeleton className="h-3.5 w-48" />
            <Skeleton className="h-3 w-32" />
          </div>
        </div>
      </div>
      <Skeleton className="h-8 w-72" />
      <div className={GRID}>
        {Array.from({ length: 8 }, (_, i) => (
          <SheetCardSkeleton key={i} />
        ))}
      </div>
    </div>
  );
}
