/**
 * "Show on drawing" for a takeoff line: opens the viewer with the items counted in the line
 * traced. When they sit on several sheets, a menu lists each sheet with the line's quantity on
 * it (the per-sheet breakdown, for keyboard users too).
 */
import { ScanEye } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';

import type { TakeoffLine } from '@/api/types';
import {
  buttonClasses,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
  IconButton,
  Tooltip,
} from '@/components/ui';

import { highlightHref } from '@/features/viewer/lib/highlight';

import { formatQty } from './takeoffModel';
import { refsBySheet } from './traceModel';

const itemsText = (n: number) => `${n} ${n === 1 ? 'item' : 'items'}`;

/** "62.4 LF · 4 items" for pipe, "25 EA" for counts; the item count when no quantity is known. */
function sheetQtyText(line: TakeoffLine, label: string, items: number): string {
  const qty: number | undefined = (line.by_sheet as Partial<Record<string, number>> | undefined)?.[
    label
  ];
  if (qty === undefined || !Number.isFinite(qty)) return itemsText(items);
  const amount = `${formatQty(qty, line.unit)} ${line.unit}`;
  return line.unit === 'EA' ? amount : `${amount} · ${itemsText(items)}`;
}

export function ShowOnDrawing({
  projectId,
  line,
  label,
}: {
  projectId: string;
  line: TakeoffLine;
  /** What the line is, shown in the viewer ("4" PVC DWV Sch 40 — Sanitary / Waste"). */
  label: string;
}) {
  const navigate = useNavigate();
  const groups = refsBySheet(line.item_refs);
  if (groups.length === 0) return null;
  const name = `Show ${label} on the drawing`;

  if (groups.length === 1) {
    const g = groups[0]!;
    return (
      <Tooltip content={`Show on drawing (${g.label}, ${itemsText(g.ids.length)})`}>
        <Link
          to={highlightHref(projectId, g.sheetId, g.ids, { label })}
          aria-label={name}
          className={buttonClasses({
            variant: 'ghost',
            size: 'sm',
            iconOnly: true,
            className: 'print:hidden',
          })}
        >
          <ScanEye aria-hidden="true" />
        </Link>
      </Tooltip>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <IconButton
          label={name}
          tooltip={false}
          icon={<ScanEye />}
          size="sm"
          className="print:hidden"
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>Show on which sheet?</DropdownMenuLabel>
        {groups.map((g) => (
          <DropdownMenuItem
            key={g.sheetId}
            onSelect={() => navigate(highlightHref(projectId, g.sheetId, g.ids, { label }))}
          >
            <span className="num flex w-full items-center justify-between gap-6">
              <span className="font-medium">{g.label}</span>
              <span className="text-xs text-ink-subtle">
                {sheetQtyText(line, g.label, g.ids.length)}
              </span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
