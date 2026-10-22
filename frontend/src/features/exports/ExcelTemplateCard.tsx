/**
 * Settings card for the client's own Excel template: upload it for a project, check which of its
 * columns get which takeoff field (matched automatically, editable), see the first rows as
 * they will be written, and remove it. Every change is saved right away.
 */
import { ChevronDown, Copy, Download, FileSpreadsheet, Trash2, Upload } from 'lucide-react';
import { useEffect, useRef, useState, type ChangeEvent, type ReactNode } from 'react';

import type { ExportTemplate, TakeoffCategory } from '@/api/types';
import {
  Badge,
  Button,
  Callout,
  Checkbox,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
  Field,
  FileDropzone,
  fileMatchesAccept,
  NumberInput,
  Select,
  Skeleton,
  Spinner,
  Switch,
  Table,
  TableContainer,
  TBody,
  TD,
  TH,
  THead,
  toast,
  TR,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatBytes, formatInteger, formatRelativeDate } from '@/lib/format';
import {
  cancelFocusWhenReady,
  requestFocusWhenReady,
  useFocusWhenReady,
} from '@/lib/useFocusWhenReady';

import {
  MAX_TEMPLATE_BYTES,
  TEMPLATE_ACCEPT,
  useCopyExportTemplate,
  useDeleteExportTemplate,
  useExportTemplate,
  useExportTemplateSources,
  useExtraExport,
  useUpdateExportTemplate,
  useUploadExportTemplate,
} from './api';
import {
  assignField,
  CATEGORY_OPTIONS,
  fieldLabel,
  fieldOptions,
  mappedColumns,
  NO_FIELD,
  placementText,
  previewText,
} from './templateModel';
import type { ExportTemplateInfo, ExportTemplateSource } from './types';

export interface ExcelTemplateCardProps {
  projectId: string;
  /** The saved template (`ProjectSettings.export_template`). */
  template: ExportTemplate | null;
  /** View-only accounts: see the template and download a filled copy; no upload or changes. */
  readOnly?: boolean;
}

export function ExcelTemplateCard({
  projectId,
  template,
  readOnly = false,
}: ExcelTemplateCardProps) {
  const upload = useUploadExportTemplate(projectId);
  const copy = useCopyExportTemplate(projectId);
  const info = useExportTemplate(projectId, template !== null);
  // A company uses one form: offer the templates already on other projects.
  const sources = useExportTemplateSources(projectId, template === null && !readOnly);

  const onFile = (file: File) => {
    // The toast says "Check them below": the Columns heading takes focus once it shows (when
    // focus was lost with the dropzone).
    requestFocusWhenReady(COLUMNS_FOCUS);
    upload.mutate(file, {
      onError: () => cancelFocusWhenReady(COLUMNS_FOCUS),
      onSuccess: (result) => {
        const n = result.columns.filter((c) => c.field).length;
        toast.success(
          'Excel template uploaded',
          n > 0
            ? `${formatInteger(n)} ${n === 1 ? 'column' : 'columns'} matched on the “${result.template.sheet}” worksheet. Check them below.`
            : 'No columns could be matched automatically. Choose them below.',
        );
      },
    });
  };

  if (template === null && !info.data && readOnly) {
    return (
      <p className="px-4 py-4 text-sm text-ink-muted">
        No Excel template is set for this project. Exports use the standard Excel workbook.
      </p>
    );
  }

  const onCopy = (source: ExportTemplateSource) => {
    requestFocusWhenReady(COLUMNS_FOCUS);
    copy.mutate(source.project_id, {
      onError: () => cancelFocusWhenReady(COLUMNS_FOCUS),
      onSuccess: (result) => {
        toast.success(
          'Excel template added',
          `Using ${result.template.filename} from ${source.project_name}, with its column matching. Check it below.`,
        );
      },
    });
  };

  if (template === null && !info.data) {
    const reusable = sources.data ?? [];
    const busy = upload.isPending || copy.isPending;
    return (
      <div className="flex flex-col gap-3 px-4 py-4">
        {/* Stays mounted (disabled) while the file is read, so keyboard focus stays on it. */}
        <FileDropzone
          accept={TEMPLATE_ACCEPT}
          maxSizeBytes={MAX_TEMPLATE_BYTES}
          disabled={busy}
          onFiles={([file]) => file && onFile(file)}
          onReject={([rejection]) =>
            rejection && toast.warning('Choose an Excel workbook', rejection.reason)
          }
          title={
            busy ? (
              <span className="inline-flex items-center gap-2">
                <Spinner size="xs" /> Reading{' '}
                {(upload.isPending
                  ? upload.variables?.name
                  : reusable.find((s) => s.project_id === copy.variables)?.filename) ??
                  'the template'}{' '}
                and matching its columns…
              </span>
            ) : (
              'Drop the Excel template here, or choose a file'
            )
          }
          hint={
            busy
              ? 'Finding the header row and matching each column to the takeoff'
              : `An .xlsx file up to ${formatBytes(MAX_TEMPLATE_BYTES)}. Your logo, header, formulas and totals stay as they are.`
          }
        />
        {reusable.length > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 duration-base animate-in fade-in-0">
            <p className="text-sm text-ink-muted">
              Already set it up on another project? Use that template and its column matching.
            </p>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  size="sm"
                  leftIcon={<Copy />}
                  rightIcon={<ChevronDown className="text-ink-subtle" />}
                  disabled={busy}
                >
                  Use a template from another project
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-80">
                <DropdownMenuLabel>Templates on other projects</DropdownMenuLabel>
                {reusable.map((source) => (
                  <DropdownMenuItem
                    key={source.project_id}
                    icon={<FileSpreadsheet />}
                    className="h-auto min-h-8 items-start py-1.5 [&>span:first-child]:mt-0.5"
                    onSelect={() => onCopy(source)}
                  >
                    <span className="flex min-w-0 flex-col">
                      <span className="truncate text-ink">{source.project_name}</span>
                      <span className="truncate text-xs text-ink-subtle">{source.filename}</span>
                    </span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        ) : null}
      </div>
    );
  }

  if (info.isPending || upload.isPending || copy.isPending) {
    return upload.isPending || copy.isPending ? (
      <div className="px-4 py-4">
        <UploadProgress name={upload.variables?.name} />
      </div>
    ) : (
      <div className="flex flex-col gap-3 px-4 py-4" aria-busy="true" aria-label="Loading template">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (!info.data) {
    return (
      <div className="flex flex-col gap-4 px-4 py-4">
        <Callout tone="danger" title="Couldn’t read the template file">
          {readOnly
            ? 'An estimator or an admin needs to upload it again.'
            : 'Upload it again to keep exporting to the Excel template.'}
        </Callout>
        {readOnly ? null : (
          <FileDropzone
            compact
            accept={TEMPLATE_ACCEPT}
            maxSizeBytes={MAX_TEMPLATE_BYTES}
            onFiles={([file]) => file && onFile(file)}
            title="Upload the template again"
          />
        )}
      </div>
    );
  }

  return (
    <TemplateMapping
      projectId={projectId}
      info={info.data}
      onReplace={readOnly ? undefined : onFile}
    />
  );
}

/**
 * A table that may be wider than the card: when it overflows, the scroller is a labelled,
 * focusable region (arrow keys scroll it) and a fade on the cut-off edge says there is more.
 */
function ScrollTable({ label, children }: { label: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ overflow: false, left: false, right: false });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const max = el.scrollWidth - el.clientWidth;
      const next = { overflow: max > 1, left: el.scrollLeft > 1, right: el.scrollLeft < max - 1 };
      setEdges((prev) =>
        prev.overflow === next.overflow && prev.left === next.left && prev.right === next.right
          ? prev
          : next,
      );
    };
    measure();
    el.addEventListener('scroll', measure, { passive: true });
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(el);
    if (el.firstElementChild) observer?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener('scroll', measure);
      observer?.disconnect();
    };
  }, []);

  const fade = 'pointer-events-none absolute inset-y-px w-8 transition-opacity duration-fast';
  return (
    <div className="relative">
      {/* TableContainer's look, with a ref for measuring. */}
      <div
        ref={ref}
        role={edges.overflow ? 'region' : undefined}
        aria-label={edges.overflow ? label : undefined}
        tabIndex={edges.overflow ? 0 : undefined}
        className="focus-ring relative w-full overflow-auto rounded-md border border-line bg-surface"
      >
        {children}
      </div>
      <span
        aria-hidden="true"
        className={cn(
          fade,
          'left-px rounded-l-md bg-gradient-to-r from-surface to-transparent',
          edges.left ? 'opacity-100' : 'opacity-0',
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          fade,
          'right-px rounded-r-md bg-gradient-to-l from-surface to-transparent',
          edges.right ? 'opacity-100' : 'opacity-0',
        )}
      />
    </div>
  );
}

/** `useFocusWhenReady` key: the Columns heading once a template is read. */
const COLUMNS_FOCUS = 'excel-template-columns';

function UploadProgress({ name }: { name: string | undefined }) {
  return (
    <p className="flex items-center gap-2 rounded-md border border-dashed border-line-strong px-4 py-6 text-sm text-ink-muted">
      <Spinner size="sm" /> Reading {name ?? 'the template'} and matching its columns…
    </p>
  );
}

function TemplateMapping({
  projectId,
  info,
  onReplace,
}: {
  projectId: string;
  info: ExportTemplateInfo;
  /** Left out for view-only accounts: the mapping is shown, not editable. */
  onReplace?: (file: File) => void;
}) {
  const readOnly = !onReplace;
  const update = useUpdateExportTemplate(projectId);
  const remove = useDeleteExportTemplate(projectId);
  const exporter = useExtraExport(projectId);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const columnsHeading = useRef<HTMLHeadingElement>(null);
  useFocusWhenReady(COLUMNS_FOCUS, columnsHeading);
  const { template } = info;
  const busy = update.isPending || readOnly;

  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (!fileMatchesAccept(file, TEMPLATE_ACCEPT)) {
      toast.warning('Choose an Excel workbook', `${file.name} isn’t an .xlsx file.`);
    } else if (file.size > MAX_TEMPLATE_BYTES) {
      toast.warning('Excel template too large', `The limit is ${formatBytes(MAX_TEMPLATE_BYTES)}.`);
    } else {
      onReplace?.(file);
    }
  };

  const setCategories = (category: TakeoffCategory, on: boolean) => {
    const next = CATEGORY_OPTIONS.map((o) => o.value).filter((c) =>
      c === category ? on : template.categories.includes(c),
    );
    if (next.length === 0) {
      toast.warning('Keep at least one kind of line', 'The export needs something to write.');
      return;
    }
    update.mutate({ categories: next });
  };

  const preview = mappedColumns(info);

  return (
    <div className="flex flex-col gap-6 px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-md border border-line bg-subtle text-ink-subtle [&_svg]:size-[18px]">
            <FileSpreadsheet aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="truncate font-medium text-ink" title={template.filename}>
              {template.filename}
            </p>
            <p className="text-xs text-ink-subtle">
              {template.uploaded_at
                ? `Uploaded ${formatRelativeDate(template.uploaded_at)}`
                : 'Uploaded'}
              {update.isPending ? (
                <span className="ml-2 inline-flex items-center gap-1">
                  <Spinner size="xs" /> Saving
                </span>
              ) : null}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            leftIcon={<Download />}
            loading={exporter.pending === 'template'}
            disabled={preview.length === 0}
            onClick={() => void exporter.run('template')}
          >
            Download filled copy
          </Button>
          {readOnly ? null : (
            <>
              <Button size="sm" leftIcon={<Upload />} onClick={() => fileInput.current?.click()}>
                Replace
              </Button>
              <Button
                size="sm"
                variant="ghost"
                leftIcon={<Trash2 />}
                onClick={() => setConfirmRemove(true)}
              >
                Remove
              </Button>
              <input
                ref={fileInput}
                type="file"
                accept={TEMPLATE_ACCEPT}
                className="hidden"
                aria-label="Replace the Excel template"
                onChange={onPick}
              />
            </>
          )}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Worksheet">
          <Select
            value={template.sheet}
            onValueChange={(sheet) => update.mutate({ sheet })}
            options={info.sheets.map((s) => ({ value: s, label: s }))}
            disabled={busy}
          />
        </Field>
        <Field label="Header row" hint="The row with the column names.">
          <div className="w-36">
            <NumberInput
              value={template.header_row}
              onChange={(v) => v && v !== template.header_row && update.mutate({ header_row: v })}
              min={1}
              max={1000}
              precision={0}
              allowEmpty={false}
              disabled={busy}
            />
          </div>
        </Field>
        <Field label="First data row" hint="Its style is used for every row written.">
          <div className="w-36">
            <NumberInput
              value={template.start_row}
              onChange={(v) => v && v !== template.start_row && update.mutate({ start_row: v })}
              min={template.header_row + 1}
              max={1048576}
              precision={0}
              allowEmpty={false}
              disabled={busy}
            />
          </div>
        </Field>
      </div>

      <p className="text-sm text-ink-muted">{placementText(info)}</p>

      {info.warnings.length > 0 ? (
        <Callout tone="warning" title="Check before exporting">
          <ul className="list-disc pl-4">
            {info.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Callout>
      ) : null}

      <section aria-labelledby="template-columns" className="flex flex-col gap-2">
        <h4
          ref={columnsHeading}
          id="template-columns"
          tabIndex={-1}
          className="focus-ring -mx-1 self-start rounded-sm px-1 text-sm font-semibold text-ink"
        >
          Columns
        </h4>
        <TableContainer>
          <Table dense>
            <THead sticky={false}>
              <TR>
                <TH width={72}>Column</TH>
                <TH>Header in your template</TH>
                <TH width={240}>Filled with</TH>
                <TH>First row</TH>
              </TR>
            </THead>
            <TBody>
              {info.columns.map((col) => (
                <TR key={col.column}>
                  <TD>
                    <Badge outline className="num">
                      {col.column}
                    </Badge>
                  </TD>
                  <TD className={col.header ? 'text-ink' : 'text-ink-subtle'}>
                    {col.header || 'No header'}
                  </TD>
                  <TD>
                    <Select
                      size="sm"
                      aria-label={`Column ${col.column} is filled with`}
                      value={col.field ?? NO_FIELD}
                      onValueChange={(v) =>
                        update.mutate({
                          columns: assignField(
                            template.columns,
                            col.column,
                            v === NO_FIELD ? null : v,
                          ),
                        })
                      }
                      options={fieldOptions(info.fields, template.columns, col.column)}
                      disabled={busy}
                    />
                  </TD>
                  <TD className="max-w-[260px] truncate text-ink-muted">
                    {previewText(info.preview[0]?.[col.column])}
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </TableContainer>
      </section>

      {preview.length > 0 && info.preview.length > 0 ? (
        <section aria-labelledby="template-preview" className="flex flex-col gap-2">
          <h4 id="template-preview" className="text-sm font-semibold text-ink">
            Preview of the first rows
          </h4>
          <ScrollTable label="Template preview">
            <Table dense aria-labelledby="template-preview">
              <THead sticky={false}>
                <TR>
                  <TH width={56}>Row</TH>
                  {preview.map((col) => (
                    <TH key={col.column}>
                      {col.header || fieldLabel(info, col.field)}
                      <span className="ml-1 font-normal text-ink-subtle">({col.column})</span>
                    </TH>
                  ))}
                </TR>
              </THead>
              <TBody>
                {info.preview.map((row, i) => (
                  <TR key={i}>
                    <TD numeric className="text-ink-subtle">
                      {template.start_row + i}
                    </TD>
                    {preview.map((col) => {
                      const text = previewText(row[col.column]);
                      const numeric = typeof row[col.column] === 'number';
                      return (
                        <TD key={col.column} numeric={numeric} className="whitespace-nowrap">
                          {numeric ? (
                            text
                          ) : (
                            // Long descriptions and materials stop at a readable width.
                            <span className="block max-w-56 truncate" title={text}>
                              {text}
                            </span>
                          )}
                        </TD>
                      );
                    })}
                  </TR>
                ))}
              </TBody>
            </Table>
          </ScrollTable>
        </section>
      ) : null}

      <div className="flex flex-col gap-4">
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-2 text-sm font-semibold text-ink">Lines to write</legend>
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            {CATEGORY_OPTIONS.map((o) => (
              <Checkbox
                key={o.value}
                label={o.label}
                checked={template.categories.includes(o.value)}
                onCheckedChange={(on) => setCategories(o.value, on)}
                disabled={busy}
              />
            ))}
          </div>
        </fieldset>
        <Switch
          checked={template.add_items_sheet}
          onCheckedChange={(v) => update.mutate({ add_items_sheet: v })}
          disabled={busy}
          label="Add a “Takeoff Items” tab"
          description="Lists every pipe, fitting and fixture behind the quantities, with its sheet and location. Your own worksheets aren’t changed."
        />
      </div>

      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title="Remove the Excel template?"
        description="Exports go back to the standard Excel workbook. Your Excel template is removed from this project; your own copy of the file isn’t affected."
        confirmLabel="Remove template"
        tone="danger"
        onConfirm={async () => {
          await remove.mutateAsync();
          toast.success('Excel template removed');
        }}
      />
    </div>
  );
}
