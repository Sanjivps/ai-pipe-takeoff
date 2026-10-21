/**
 * Extra export controls for the Takeoff tab: "Export to client template" (when the project
 * has one) and the CSV menu (takeoff lines, or every counted item with its sheet location).
 */
import { ChevronDown, FileDown, FileSpreadsheet, ListTree, Rows3 } from 'lucide-react';

import type { ExportTemplate, TakeoffQuery } from '@/api/types';
import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Tooltip,
} from '@/components/ui';

import { useExtraExport } from './api';

export interface TemplateExportButtonProps {
  projectId: string;
  query: TakeoffQuery;
  /** The project's template (`ProjectSettings.export_template`); nothing renders without one. */
  template: ExportTemplate | null | undefined;
  disabled?: boolean;
}

/** Fills the client's own Excel form with the takeoff (same filters as the other exports). */
export function TemplateExportButton({
  projectId,
  query,
  template,
  disabled,
}: TemplateExportButtonProps) {
  const exporter = useExtraExport(projectId, query);
  if (!template) return null;
  return (
    <Tooltip content={`Your form ${template.filename}, filled with this takeoff`}>
      <Button
        leftIcon={<FileSpreadsheet />}
        loading={exporter.pending === 'template'}
        disabled={disabled}
        onClick={() => void exporter.run('template')}
      >
        Export to client template
      </Button>
    </Tooltip>
  );
}

export interface CsvExportMenuProps {
  projectId: string;
  query: TakeoffQuery;
  /** Download the takeoff-lines CSV (the Takeoff tab's own exporter). */
  onLines: () => void;
  linesPending: boolean;
  disabled?: boolean;
}

/** "CSV" with a choice: one row per takeoff line, or one row per counted drawing item. */
export function CsvExportMenu({
  projectId,
  query,
  onLines,
  linesPending,
  disabled,
}: CsvExportMenuProps) {
  const items = useExtraExport(projectId, query);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          leftIcon={<FileDown />}
          rightIcon={<ChevronDown />}
          loading={linesPending || items.pending === 'items'}
          disabled={disabled}
        >
          CSV
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem icon={<Rows3 />} onSelect={onLines}>
          Takeoff lines
        </DropdownMenuItem>
        <DropdownMenuItem icon={<ListTree />} onSelect={() => void items.run('items')}>
          Every counted item, with its sheet and location
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
