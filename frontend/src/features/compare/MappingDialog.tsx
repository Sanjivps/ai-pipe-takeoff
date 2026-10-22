/**
 * "Check columns": which column of the uploaded spreadsheet holds what. Shows the first rows
 * of each worksheet under a role picker per column; saving re-reads the file on the server.
 */
import { RotateCcw } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { Badge, Button, Dialog, DialogContent, NumberInput, Select, Switch } from '@/components/ui';
import { cn } from '@/lib/cn';

import { useUpdateBenchmark } from './api';
import {
  columnLetter,
  mappingProblem,
  ROLE_LABELS,
  ROLE_ORDER,
  rolesByColumn,
  setColumnRole,
} from './compareModel';
import type { BenchmarkDetail, ColumnRole, WorksheetMapping, WorksheetPreview } from './types';

const PREVIEW_ROWS = 10;
type RoleValue = ColumnRole | 'none';

const ROLE_OPTIONS: { value: RoleValue; label: string }[] = [
  { value: 'none', label: 'Not used' },
  ...ROLE_ORDER.map((role) => ({ value: role, label: ROLE_LABELS[role] })),
];

export function MappingDialog({
  open,
  onOpenChange,
  benchmark,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  benchmark: BenchmarkDetail;
}) {
  const update = useUpdateBenchmark(benchmark.project_id, benchmark.id);
  const [draft, setDraft] = useState<WorksheetMapping[]>(benchmark.mapping);
  const [active, setActive] = useState(0);

  useEffect(() => {
    if (open) {
      setDraft(benchmark.mapping);
      setActive(
        Math.max(
          benchmark.mapping.findIndex((m) => m.included),
          0,
        ),
      );
    }
  }, [open, benchmark.mapping]);

  const sheet = draft[active];
  const preview = benchmark.previews.find((p) => p.name === sheet?.name);
  const problems = draft.map(mappingProblem);
  const blocking = problems.some(Boolean) || !draft.some((m) => m.included);

  const replace = (next: WorksheetMapping) =>
    setDraft((all) => all.map((m, i) => (i === active ? next : m)));

  const save = async () => {
    await update.mutateAsync({ mapping: draft });
    onOpenChange(false);
  };
  const redetect = async () => {
    await update.mutateAsync({ redetect: true });
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        size="xl"
        className="max-w-6xl"
        title="Check the columns"
        description={`How “${benchmark.filename}” is read. Choose what each column holds; the rows are read again when you save.`}
        footer={
          <div className="flex w-full flex-wrap items-center justify-between gap-2">
            <Button
              variant="ghost"
              leftIcon={<RotateCcw />}
              onClick={() => void redetect()}
              disabled={update.isPending}
            >
              Detect columns again
            </Button>
            <div className="flex items-center gap-2">
              <Button variant="secondary" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                onClick={() => void save()}
                loading={update.isPending}
                disabled={blocking}
              >
                Save and compare
              </Button>
            </div>
          </div>
        }
      >
        {draft.length > 1 ? (
          <div role="tablist" aria-label="Worksheets" className="mb-4 flex flex-wrap gap-2">
            {draft.map((m, i) => (
              <button
                key={m.name}
                type="button"
                role="tab"
                aria-selected={i === active}
                onClick={() => setActive(i)}
                className={cn(
                  'focus-ring inline-flex h-8 items-center gap-2 rounded border px-3 text-sm',
                  i === active
                    ? 'border-accent-muted bg-accent-subtle text-accent-fg'
                    : 'border-line bg-surface text-ink-muted hover:bg-subtle',
                )}
              >
                {m.name}
                {!m.included ? (
                  <Badge tone="neutral" size="sm">
                    Not read
                  </Badge>
                ) : problems[i] ? (
                  <Badge tone="warning" size="sm">
                    Check
                  </Badge>
                ) : null}
              </button>
            ))}
          </div>
        ) : null}

        {sheet ? (
          <WorksheetEditor
            mapping={sheet}
            preview={preview}
            problem={problems[active] ?? null}
            onChange={replace}
          />
        ) : (
          <p className="text-sm text-ink-muted">The file has no worksheet to read.</p>
        )}
      </DialogContent>
    </Dialog>
  );
}

function WorksheetEditor({
  mapping,
  preview,
  problem,
  onChange,
}: {
  mapping: WorksheetMapping;
  preview: WorksheetPreview | undefined;
  problem: string | null;
  onChange: (m: WorksheetMapping) => void;
}) {
  const roles = useMemo(() => rolesByColumn(mapping), [mapping]);
  const nCols = Math.max(
    preview?.n_cols ?? 0,
    ...Object.values(mapping.columns).map((c) => (c ?? 0) + 1),
    1,
  );
  const header = mapping.header_row;
  const start = header ? header - 1 : 0;
  const rows = preview?.rows.slice(start, start + PREVIEW_ROWS + (header ? 1 : 0)) ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-x-8 gap-y-3">
        <Switch
          checked={mapping.included}
          onCheckedChange={(included) => onChange({ ...mapping, included })}
          label="Read this worksheet"
          description="Leave out summaries and cover sheets: their totals would count twice."
        />
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium text-ink">Header row</span>
          <NumberInput
            value={header}
            onChange={(v) => onChange({ ...mapping, header_row: v ? Math.round(v) : null })}
            min={1}
            max={Math.max(preview?.n_rows ?? 1, 1)}
            allowEmpty
            precision={0}
            className="w-28"
            aria-label="Header row"
            placeholder="None"
          />
        </label>
        {preview ? (
          <p className="text-xs text-ink-subtle">
            {preview.n_rows} rows, {preview.n_cols} columns
          </p>
        ) : null}
      </div>

      {mapping.note ? <p className="text-sm text-ink-muted">{mapping.note}</p> : null}
      {problem ? (
        <p
          role="alert"
          className="flex items-center gap-2 rounded-md border border-warning/25 bg-warning-subtle px-3 py-2 text-sm font-medium text-warning-fg animate-in fade-in-0"
        >
          {problem}
        </p>
      ) : null}

      <div className="overflow-x-auto rounded-md border border-line">
        <table className="w-full border-separate border-spacing-0 text-sm">
          <thead>
            <tr>
              <th className="sticky left-0 w-10 border-b border-line bg-muted px-2 text-left text-xs font-medium text-ink-subtle">
                Row
              </th>
              {Array.from({ length: nCols }, (_, col) => {
                const role = roles.get(col) ?? 'none';
                return (
                  <th
                    key={col}
                    className="min-w-36 border-b border-l border-line bg-muted px-2 py-2 text-left align-top"
                  >
                    <span className="mb-1 block text-xs font-medium text-ink-subtle">
                      Column {columnLetter(col)}
                    </span>
                    <Select<RoleValue>
                      value={role}
                      onValueChange={(v) =>
                        onChange(setColumnRole(mapping, col, v === 'none' ? null : v))
                      }
                      options={ROLE_OPTIONS}
                      size="sm"
                      aria-label={`Column ${columnLetter(col)} holds`}
                      className={cn('w-full', role === 'none' && 'text-ink-subtle')}
                    />
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((cells, i) => {
              const rowNumber = start + i + 1;
              const isHeader = header === rowNumber;
              return (
                <tr key={rowNumber} className={cn(isHeader && 'bg-accent-subtle font-medium')}>
                  <td className="num sticky left-0 border-b border-line bg-inherit px-2 text-xs text-ink-subtle">
                    {rowNumber}
                  </td>
                  {Array.from({ length: nCols }, (_, col) => (
                    <td
                      key={col}
                      className={cn(
                        'max-w-64 truncate border-b border-l border-line px-2 py-1',
                        roles.has(col) ? 'text-ink' : 'text-ink-subtle',
                      )}
                      title={cells[col] ?? ''}
                    >
                      {cells[col] ?? ''}
                    </td>
                  ))}
                </tr>
              );
            })}
            {rows.length === 0 ? (
              <tr>
                <td colSpan={nCols + 1} className="px-2 py-6 text-center text-sm text-ink-subtle">
                  The file is not on the server anymore, so its rows can’t be shown.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-ink-subtle">
        Quantity takes its unit from the Unit column, or from the row’s own text (“12 LF”). Length
        is always in feet and Count is always each. Prices are never read.
      </p>
    </div>
  );
}
