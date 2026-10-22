import { ChevronDown, Layers } from 'lucide-react';

import type { SheetOut } from '@/api/types';
import { Button, Checkbox, Popover, PopoverContent, PopoverTrigger } from '@/components/ui';
import { sheetLabel } from '@/features/projects/sheetModel';
import { displayTitle } from '@/lib/sheetLabel';

export interface SheetFilterProps {
  /** Sheets that count toward the takeoff (included). */
  sheets: SheetOut[];
  /**
   * What tells apart included sheets that share a number (usually the file name), by sheet
   * id; see `sharedSheetNumbers`.
   */
  sources?: ReadonlyMap<string, { source: string }>;
  /** Selected sheet ids, or `null` for all of them. */
  value: string[] | null;
  onChange: (value: string[] | null) => void;
}

/**
 * Restrict the takeoff (and CSV / Excel exports) to some sheets. At least one sheet stays
 * selected; selecting every sheet returns to "all".
 */
export function SheetFilter({ sheets, sources, value, onChange }: SheetFilterProps) {
  const ids = sheets.map((s) => s.id);
  const selected = new Set(value ?? ids);
  const count = ids.filter((id) => selected.has(id)).length;
  const all = value === null || count === ids.length;

  const toggle = (id: string, on: boolean) => {
    const next = new Set(selected);
    if (on) next.add(id);
    else next.delete(id);
    const list = ids.filter((i) => next.has(i));
    onChange(list.length === ids.length ? null : list);
  };

  const label = all ? `All included sheets (${ids.length})` : `${count} of ${ids.length} sheets`;

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          leftIcon={<Layers />}
          rightIcon={<ChevronDown className="text-ink-subtle" />}
          disabled={ids.length === 0}
          aria-label={`Sheets: ${label}`}
        >
          <span className="num">{label}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-80 p-0" aria-label="Sheets in the takeoff" align="start">
        <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
          <p className="text-sm font-medium text-ink">Sheets in the takeoff</p>
          <Button variant="ghost" size="sm" disabled={all} onClick={() => onChange(null)}>
            Select all
          </Button>
        </div>
        <ul className="max-h-72 overflow-y-auto p-2">
          {sheets.map((sheet) => {
            const checked = selected.has(sheet.id);
            const source = sources?.get(sheet.id)?.source;
            return (
              <li key={sheet.id} className="rounded px-1 py-1 hover:bg-subtle">
                <Checkbox
                  checked={checked}
                  // Keep at least one sheet: an empty selection would mean "everything".
                  disabled={checked && count === 1}
                  onCheckedChange={(on) => toggle(sheet.id, on)}
                  label={
                    <span className="flex min-w-0 flex-col">
                      <span className="flex min-w-0 gap-2">
                        <span className="num shrink-0 font-medium text-ink">
                          {sheetLabel(sheet)}
                        </span>
                        <span className="truncate text-ink-muted">{displayTitle(sheet.title)}</span>
                      </span>
                      {/* Two sheets with this number: say which file each one is from. */}
                      {source ? (
                        <span className="truncate text-xs text-ink-subtle">{source}</span>
                      ) : null}
                    </span>
                  }
                />
              </li>
            );
          })}
        </ul>
        <p className="border-t border-line px-3 py-2 text-xs text-ink-subtle">
          Applies to the table and to Excel and CSV exports.
        </p>
      </PopoverContent>
    </Popover>
  );
}
