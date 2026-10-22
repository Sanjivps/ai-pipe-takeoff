/**
 * Route `/projects/:projectId/sheets`.
 *
 * No drawings yet: one large drop zone. Otherwise: the drawing files, filters, and the
 * sheets grouped Plumbing / Mechanical / Other sheets. Sheets appear and update as the
 * analysis progresses (the sheet list polls while anything is busy). Clicking a sheet
 * opens it in the viewer. Drawings (PDF, DXF, DWG) can also be dropped anywhere on the tab.
 */
import { ChevronDown, FileText, FileUp, ListChecks, Upload } from 'lucide-react';
import {
  useCallback,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type ReactNode,
} from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import {
  isDocumentBusy,
  isSheetBusy,
  useDocuments,
  useReanalyzeSheet,
  useSheets,
  useUpdateSheet,
} from '@/api/hooks';
import type { DocumentOut, SheetOut } from '@/api/types';
import { ErrorPanel } from '@/components/layout';
import {
  Button,
  buttonClasses,
  EmptyState,
  FileDropzone,
  fileMatchesAccept,
  SegmentedControl,
  Skeleton,
  Switch,
  toast,
  type FileRejection,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import { formatBytes, formatInteger } from '@/lib/format';

import { useMaxUploadBytes, useMaxUploadPages, useUploads } from './api';
import { DRAWING_ACCEPT, DRAWING_FORMATS } from './cad';
import { Callout } from './Callout';
import { DocumentsPanel } from './DocumentsPanel';
import { EditSheetDialog } from './EditSheetDialog';
import { SheetCard } from './SheetCard';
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
  type DisciplineFilter,
  type SheetGroupKey,
} from './sheetModel';

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(256px,1fr))] gap-4';

function reportRejections(rejections: FileRejection[]) {
  if (rejections.length === 0) return;
  toast.error(
    rejections.length === 1 ? 'File not added' : `${rejections.length} files not added`,
    `${rejections.map((r) => r.reason).join(' ')} Upload ${DRAWING_FORMATS} drawings.`,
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
      rejected.push({ file, reason: `${file.name} isn’t a ${DRAWING_FORMATS} file.` });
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
    },
    [uploads, maxBytes],
  );

  let body: ReactNode;
  let dropEnabled = false;
  if (documents.isPending || sheets.isPending) {
    body = <SheetsSkeleton />;
  } else if (!documents.data || !sheets.data) {
    body = (
      <ErrorPanel
        title="Couldn’t load the drawings"
        error={documents.error ?? sheets.error}
        onRetry={() => {
          void documents.refetch();
          void sheets.refetch();
        }}
        showHomeLink={false}
      />
    );
  } else if (documents.data.length === 0 && uploads.items.length === 0) {
    body = canEdit ? (
      <FirstUpload onFiles={addFiles} maxBytes={maxBytes} />
    ) : (
      <EmptyState
        icon={<FileText />}
        title="No drawings yet"
        description="Sheets appear here once an estimator uploads the drawing set."
        className="rounded-md border border-dashed border-line-strong bg-surface py-16"
      />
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
      <h2 className="sr-only">Sheets</h2>
      {body}
    </PageDropTarget>
  );
}

// ------------------------------------------------------------------ upload

function FirstUpload({
  onFiles,
  maxBytes,
}: {
  onFiles: (files: File[]) => void;
  maxBytes: number;
}) {
  const maxPages = useMaxUploadPages();
  return (
    <div className="flex flex-col gap-4">
      <FileDropzone
        accept={DRAWING_ACCEPT}
        multiple
        maxSizeBytes={maxBytes}
        onFiles={onFiles}
        onReject={reportRejections}
        title={
          <span className="text-lg font-semibold">
            Drop your drawings here ({DRAWING_FORMATS}), or click to browse
          </span>
        }
        hint={
          <span className="text-sm">
            {DRAWING_FORMATS} up to {formatBytes(maxBytes)}
            {maxPages ? ` and ${formatInteger(maxPages)} pages` : ''}. CAD files and vector PDFs
            exported from CAD give the best results; scanned sets work too: pipes are traced from
            the images where they are clear enough, and you check every item.
          </span>
        }
        className="py-20"
      />
      <p className="text-center text-sm text-ink-subtle">
        Each page (or CAD layout) becomes a sheet. Plumbing and mechanical plans are analyzed for
        pipe, fittings and fixtures; specs, schedules and legends are kept for reference.
      </p>
    </div>
  );
}

function DropOverlay() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-4 z-overlay flex items-center justify-center rounded-md border-2 border-dashed border-accent bg-accent-subtle/90"
    >
      <div className="flex flex-col items-center gap-2 text-accent-fg">
        <FileUp className="size-8" />
        <p className="text-lg font-semibold">Drop drawings to add them to this project</p>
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
  const [collapsed, setCollapsed] = useState<Partial<Record<SheetGroupKey, boolean>>>({});
  const [editing, setEditing] = useState<SheetOut | null>(null);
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
  const takeoffSheets = useMemo(
    () => [...groups.plumbing, ...groups.mechanical].filter((s) => s.included),
    [groups],
  );

  const onIncludedChange = useCallback(
    (sheet: SheetOut, included: boolean) => patchSheet({ sheetId: sheet.id, patch: { included } }),
    [patchSheet],
  );
  const onReviewedChange = useCallback(
    (sheet: SheetOut, reviewed: boolean) => patchSheet({ sheetId: sheet.id, patch: { reviewed } }),
    [patchSheet],
  );
  const onReanalyze = useCallback(
    (sheet: SheetOut) =>
      reanalyze(
        { sheetId: sheet.id },
        {
          onSuccess: () =>
            toast.info(
              `Re-analyzing ${sheetLabel(sheet)}`,
              'Reviewed and hand-drawn items are kept.',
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
  // it holds scanned pages counted in the takeoff: those are taken off by hand.
  const noTakeoffGroups = groups.plumbing.length === 0 && groups.mechanical.length === 0;
  const otherNeedsWork = groups.other.some((s) => s.is_raster && s.included);
  const isCollapsed = (key: SheetGroupKey) =>
    collapsed[key] ??
    (key === 'other' ? !(noTakeoffGroups || otherNeedsWork) : DEFAULT_COLLAPSED[key]);

  const scanned = documents.filter((d) => d.kind === 'raster' || d.kind === 'mixed');
  // Scanned pages traced from the image (has_vector) carry detections to check.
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
  const noneReviewed =
    !anyBusy && takeoffSheets.length > 0 && takeoffSheets.every((s) => !s.reviewed);
  const filtered = filters.discipline !== 'all' || filters.needsReviewOnly;
  const nothingVisible = SHEET_GROUPS.every((g) => visible[g.key].length === 0);

  const onFileInput = (event: ChangeEvent<HTMLInputElement>) => {
    onAddFiles?.(Array.from(event.target.files ?? []));
    event.target.value = '';
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-4">
          <SegmentedControl
            aria-label="Discipline"
            value={filters.discipline}
            onValueChange={(discipline) => filters.update({ discipline })}
            options={[
              { value: 'all', label: <FilterLabel text="All" count={sheets.length} /> },
              {
                value: 'plumbing',
                label: <FilterLabel text="Plumbing" count={groups.plumbing.length} />,
              },
              {
                value: 'mechanical',
                label: <FilterLabel text="Mechanical" count={groups.mechanical.length} />,
              },
            ]}
          />
          <Switch
            checked={filters.needsReviewOnly}
            onCheckedChange={(needsReviewOnly) => filters.update({ needsReviewOnly })}
            label={<FilterLabel text="Needs review" count={reviewQueue} />}
          />
        </div>
        {readOnly ? null : (
          <>
            <Button leftIcon={<Upload />} onClick={() => fileInput.current?.click()}>
              Add drawings
            </Button>
            <input
              ref={fileInput}
              type="file"
              accept={DRAWING_ACCEPT}
              multiple
              className="sr-only"
              tabIndex={-1}
              aria-hidden="true"
              onChange={onFileInput}
            />
          </>
        )}
      </div>

      <DocumentsPanel
        projectId={projectId}
        documents={documents}
        sheets={sheets}
        uploads={uploads}
      />

      {scanned.length > 0 && traced ? (
        <Callout
          tone="warning"
          title="Scanned drawings: detected from the images — check sizes and runs"
        >
          {scanned.length === 1 ? scanned[0]?.filename : `${scanned.length} files`}{' '}
          {scanned.length === 1 ? 'contains' : 'contain'} image-only pages. Pipes, labels and tags
          were traced from the pictures, so expect missed or misread items, especially on
          low-resolution scans: calibrate each sheet’s scale and check every item before marking it
          reviewed. The PDF exported from CAD gives far better results.
        </Callout>
      ) : scanned.length > 0 ? (
        <Callout tone="warning" title="Scanned drawings: pipes can’t be detected automatically">
          {scanned.length === 1 ? scanned[0]?.filename : `${scanned.length} files`}{' '}
          {scanned.length === 1 ? 'contains' : 'contain'} image-only pages. Open a sheet to set its
          scale, trace pipe and count fixtures by hand. For automatic takeoff, ask for the PDF
          exported from CAD.
        </Callout>
      ) : null}

      {allReviewed ? (
        <Callout
          tone="success"
          title="Every takeoff sheet is reviewed"
          actions={
            <Link
              to={`/projects/${projectId}/takeoff`}
              className={buttonClasses({ variant: 'primary', size: 'sm' })}
            >
              View takeoff
            </Link>
          }
        >
          The takeoff is ready to export.
        </Callout>
      ) : noneReviewed && !readOnly ? (
        <Callout title="Next: review each sheet">
          {takeoffSheets.every((sheet) => sheet.is_raster) && !traced
            ? 'Open a sheet to set its scale, then trace pipe and count fittings and fixtures by hand. Mark it reviewed when it’s complete; the takeoff updates as you go.'
            : takeoffSheets.every((sheet) => sheet.is_raster)
              ? 'Open a sheet to calibrate its scale, check every pipe, fitting and fixture traced from the scan against the drawing and add what was missed, then mark it reviewed. The takeoff updates as you go.'
              : 'Open a sheet to check the detected pipe, fittings and fixtures against the drawing, then mark it reviewed. The takeoff updates as you go.'}
        </Callout>
      ) : null}

      {preparing.map((doc) => (
        <section
          key={doc.id}
          aria-label={`Preparing ${doc.filename}`}
          className="flex flex-col gap-3"
        >
          <p className="text-sm text-ink-muted">Reading pages of {doc.filename}…</p>
          <div className={GRID}>
            {Array.from({ length: Math.min(Math.max(doc.page_count, 4), 8) }, (_, i) => (
              <SheetCardSkeleton key={i} />
            ))}
          </div>
        </section>
      ))}

      {nothingVisible && sheets.length > 0 ? (
        <EmptyState
          icon={<ListChecks />}
          title={filters.needsReviewOnly ? 'Nothing left to review here' : 'No sheets match'}
          description={
            filters.needsReviewOnly
              ? 'Every included sheet in this view is marked reviewed.'
              : 'Try another discipline.'
          }
          action={
            filtered ? (
              <Button onClick={() => filters.update({ discipline: 'all', needsReviewOnly: false })}>
                Show all sheets
              </Button>
            ) : undefined
          }
          className="rounded-md border border-dashed border-line-strong bg-surface"
        />
      ) : null}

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
            collapsed={isCollapsed(group.key)}
            onToggle={() => setCollapsed((c) => ({ ...c, [group.key]: !isCollapsed(group.key) }))}
          >
            {list.map((sheet) => (
              <SheetCard
                key={sheet.id}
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

      {readOnly ? null : (
        <EditSheetDialog projectId={projectId} sheet={editing} onClose={() => setEditing(null)} />
      )}
    </div>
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

function SheetGroup({
  title,
  description,
  sheets,
  all,
  showStats,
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
  collapsed: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const id = `sheet-group-${title.toLowerCase().replace(/\W+/g, '-')}`;
  const included = all.filter((s) => s.included);
  const reviewed = included.filter((s) => s.reviewed).length;
  // New pipe as the takeoff counts it; existing (E) pipe separately, like the project header.
  const feet = included.reduce((sum, s) => sum + (s.counts.pipe_ft || 0), 0);
  const existingFeet = included.reduce((sum, s) => sum + (s.counts.existing_pipe_ft || 0), 0);

  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1 border-b border-line pb-2">
        <h3 id={`${id}-title`} className="text-lg font-semibold text-ink">
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-controls={id}
            onClick={onToggle}
            className="focus-ring -ml-1 inline-flex items-center gap-2 rounded px-1"
          >
            <ChevronDown
              aria-hidden="true"
              className={cn(
                'size-4 text-ink-subtle transition-transform duration-100',
                collapsed && '-rotate-90',
              )}
            />
            {title}
            <span className="num text-sm font-normal text-ink-subtle">
              {sheets.length === all.length
                ? `${sheets.length} ${sheets.length === 1 ? 'sheet' : 'sheets'}`
                : `${sheets.length} of ${all.length} sheets`}
            </span>
          </button>
        </h3>
        {showStats && included.length > 0 ? (
          <p className="num flex gap-4 text-sm text-ink-muted">
            <span>
              {reviewed} of {included.length} reviewed
            </span>
            <span>
              {formatInteger(feet)} LF new
              {existingFeet > 0 ? (
                <span className="text-ink-subtle"> +{formatInteger(existingFeet)} LF existing</span>
              ) : null}
            </span>
          </p>
        ) : null}
      </div>
      {description && !collapsed ? (
        <p className="-mt-1 text-sm text-ink-subtle">{description}</p>
      ) : null}
      <div id={id} hidden={collapsed} className={GRID}>
        {collapsed ? null : children}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ skeletons

function SheetCardSkeleton() {
  return (
    <div className="overflow-hidden rounded-md border border-line bg-surface" aria-hidden="true">
      <Skeleton className="aspect-[17/11] w-full rounded-none" />
      <div className="flex items-center gap-3 border-t border-line px-3 py-3">
        <Skeleton className="h-3.5 flex-1" />
        <Skeleton className="h-5 w-14" />
      </div>
      <div className="border-t border-line px-3 py-2.5">
        <Skeleton className="h-3.5 w-32" />
      </div>
    </div>
  );
}

function SheetsSkeleton() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading sheets">
      <div className="flex items-center justify-between">
        <Skeleton className="h-8 w-80" />
        <Skeleton className="h-8 w-32" />
      </div>
      <Skeleton className="h-14 w-full" />
      <div className={GRID}>
        {Array.from({ length: 8 }, (_, i) => (
          <SheetCardSkeleton key={i} />
        ))}
      </div>
    </div>
  );
}
