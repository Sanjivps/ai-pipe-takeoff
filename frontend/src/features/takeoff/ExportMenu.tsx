/**
 * The Takeoff tab's exports in one control: "Export to Excel" (the standard workbook) with a
 * menu beside it for the client's own form, the CSVs, the marked-up PDF and printing. Every
 * export uses the takeoff's current filters (existing work, sheets). The ⌘K palette's export
 * commands run the same downloads.
 */
import { ChevronDown, FileDown, FileSpreadsheet, ListTree, Printer, Rows3 } from 'lucide-react';
import type { ReactNode } from 'react';

import type { ExportTemplate, TakeoffQuery } from '@/api/types';
import { useRegisterCommands } from '@/components/layout';
import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Spinner,
} from '@/components/ui';
import { cn } from '@/lib/cn';

import { useExtraExport } from '@/features/exports/api';

import { useExport } from './api';

export interface ExportMenuProps {
  projectId: string;
  query: TakeoffQuery;
  /** The project's Excel template (`ProjectSettings.export_template`), offered when set. */
  template: ExportTemplate | null | undefined;
  /** The main action of the page (the takeoff is approved, or the viewer can't approve). */
  primary: boolean;
}

/** Two-line menu items: room for the hint, icon aligned with the title. */
const TWO_LINE = 'h-auto min-h-8 items-start py-1.5 [&>span:first-child]:mt-0.5';

function ItemText({ title, hint }: { title: string; hint: ReactNode }) {
  return (
    <span className="flex min-w-0 flex-col whitespace-normal">
      <span className="text-ink">{title}</span>
      <span className="text-xs text-ink-subtle">{hint}</span>
    </span>
  );
}

export function ExportMenu({ projectId, query, template, primary }: ExportMenuProps) {
  const exporter = useExport(projectId, query);
  const extra = useExtraExport(projectId, query);
  const busy = exporter.pending !== null || extra.pending !== null;
  const otherBusy = busy && exporter.pending !== 'xlsx';

  useRegisterCommands(
    [
      {
        id: 'export-xlsx',
        label: 'Export to Excel',
        icon: <FileSpreadsheet />,
        disabled: busy,
        run: () => void exporter.run('xlsx'),
      },
      {
        id: 'export-csv',
        label: 'Export takeoff lines to CSV',
        icon: <Rows3 />,
        disabled: busy,
        run: () => void exporter.run('csv'),
      },
      {
        id: 'export-pdf',
        label: 'Export marked-up PDF',
        icon: <FileDown />,
        disabled: busy,
        run: () => void exporter.run('pdf'),
      },
      ...(template
        ? [
            {
              id: 'export-template',
              label: 'Export to your Excel template',
              hint: template.filename,
              icon: <FileSpreadsheet />,
              disabled: busy,
              run: () => void extra.run('template'),
            },
          ]
        : []),
    ],
    [busy, exporter.run, extra.run, template?.filename],
  );

  const variant = primary ? 'primary' : 'secondary';
  const working = exporter.pending ?? extra.pending;

  return (
    <div className="inline-flex items-stretch print:hidden" role="group" aria-label="Export">
      <Button
        variant={variant}
        leftIcon={<FileSpreadsheet />}
        loading={exporter.pending === 'xlsx'}
        disabled={otherBusy}
        onClick={() => void exporter.run('xlsx')}
        className="rounded-r-none"
      >
        Export to Excel
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant={variant}
            aria-label="More export options"
            disabled={exporter.pending === 'xlsx'}
            className={cn(
              '-ml-px rounded-l-none px-2',
              primary ? 'border-l border-l-accent-active/60' : '',
            )}
          >
            {working && working !== 'xlsx' ? (
              <Spinner size="xs" />
            ) : (
              <ChevronDown aria-hidden="true" />
            )}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-[22rem]">
          {template ? (
            <>
              <DropdownMenuLabel>Your Excel template</DropdownMenuLabel>
              <DropdownMenuItem
                icon={<FileSpreadsheet />}
                className={TWO_LINE}
                disabled={busy}
                onSelect={() => void extra.run('template')}
              >
                <ItemText title="Export to your Excel template" hint={template.filename} />
              </DropdownMenuItem>
              <DropdownMenuSeparator />
            </>
          ) : null}
          <DropdownMenuLabel>Other formats</DropdownMenuLabel>
          <DropdownMenuItem
            icon={<FileDown />}
            className={TWO_LINE}
            disabled={busy}
            onSelect={() => void exporter.run('pdf')}
          >
            <ItemText
              title="Export marked-up PDF"
              hint="Each included sheet with the takeoff drawn on it"
            />
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<Rows3 />}
            className={TWO_LINE}
            disabled={busy}
            onSelect={() => void exporter.run('csv')}
          >
            <ItemText
              title="Export takeoff lines to CSV"
              hint="One row per line in the table below"
            />
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<ListTree />}
            className={TWO_LINE}
            disabled={busy}
            onSelect={() => void extra.run('items')}
          >
            <ItemText title="Export every counted item to CSV" hint="With its sheet and location" />
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<Printer />} onSelect={() => window.print()}>
            Print…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
