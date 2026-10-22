/**
 * "Before you export": the takeoff's warnings grouped by what to do about them (items that
 * need review, unreviewed sheets, missing scales, …), one row per group with its count and the fix.
 * Each row expands to the server's sentences, with every sheet they name linked to it. A
 * view-only account gets "Open <sheet>" instead of "Start review": it can look, not review.
 */
import { ChevronRight, Info, TriangleAlert } from 'lucide-react';
import { Fragment, useId, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';

import { Collapse } from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatInteger, pluralize } from '@/lib/format';
import {
  groupWarnings,
  isFlaggedItemsWarning,
  splitWarning,
  type WarningGroup,
  type WarningKind,
} from './takeoffModel';

const LINK = 'focus-ring rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline';
const SHEETS_TAB = /the Sheets tab/;

export function TakeoffChecks({
  projectId,
  warnings,
  sheetLinks,
  canEdit = true,
}: {
  projectId: string;
  warnings: string[];
  /** Takeoff sheet label -> sheet id. */
  sheetLinks: ReadonlyMap<string, string>;
  /** False for a view-only account: no review actions. */
  canEdit?: boolean;
}) {
  const groups = useMemo(() => groupWarnings(warnings), [warnings]);
  if (groups.length === 0) return null;
  const toFix = groups.filter((g) => g.tone === 'warning').length;
  return (
    <section
      aria-labelledby="takeoff-checks"
      className="flex flex-col rounded-md border border-line bg-surface"
    >
      <div className="flex items-baseline justify-between gap-3 border-b border-line px-4 py-3">
        <h3 id="takeoff-checks" className="text-base font-semibold text-ink">
          Before you export
        </h3>
        <p className="num text-xs text-ink-subtle">
          {toFix === 0 ? 'Nothing to check' : `${formatInteger(toFix)} to check`}
        </p>
      </div>
      <ul className="divide-y divide-line">
        {groups.map((group) => (
          <CheckRow
            key={group.kind}
            group={group}
            projectId={projectId}
            sheetLinks={sheetLinks}
            canEdit={canEdit}
          />
        ))}
      </ul>
    </section>
  );
}

function CheckRow({
  group,
  projectId,
  sheetLinks,
  canEdit,
}: {
  group: WarningGroup;
  projectId: string;
  sheetLinks: ReadonlyMap<string, string>;
  canEdit: boolean;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const action = quickAction(group, projectId, sheetLinks, canEdit);
  const Icon = group.tone === 'warning' ? TriangleAlert : Info;
  return (
    <li className="flex flex-col">
      <div className="flex min-h-11 items-center gap-2 px-2 py-1.5">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
          className="focus-ring group flex min-w-0 flex-1 items-center gap-2 rounded px-2 py-1.5 text-left text-sm transition-colors duration-fast hover:bg-subtle"
        >
          <ChevronRight
            aria-hidden="true"
            className={cn(
              'size-4 shrink-0 text-ink-subtle transition-transform duration-base motion-reduce:transition-none ease-out',
              open && 'rotate-90',
            )}
          />
          <Icon
            aria-hidden="true"
            className={cn(
              'size-4 shrink-0',
              group.tone === 'warning' ? 'text-warning' : 'text-ink-subtle',
            )}
          />
          <span className="num truncate font-medium text-ink">{group.title}</span>
          {group.warnings.length > 1 ? (
            <span className="num shrink-0 text-xs text-ink-subtle">
              {groupCount(group.kind, group.warnings.length)}
            </span>
          ) : null}
        </button>
        {action ? (
          <Link
            to={action.to}
            className={cn(LINK, 'mr-2 shrink-0 text-sm print:hidden')}
            title={action.title}
          >
            {action.label}
          </Link>
        ) : null}
      </div>
      <Collapse open={open} id={id}>
        <ul className="flex flex-col gap-1.5 pb-3 pl-[52px] pr-4 text-sm leading-5 text-ink-muted">
          {group.warnings.map((w) => (
            <li key={w} className="break-words">
              <WarningText
                projectId={projectId}
                text={w}
                sheetLinks={sheetLinks}
                canEdit={canEdit}
              />
            </li>
          ))}
        </ul>
      </Collapse>
    </li>
  );
}

/** The one-click fix for a group, when there is an obvious one. */
function quickAction(
  group: WarningGroup,
  projectId: string,
  sheetLinks: ReadonlyMap<string, string>,
  canEdit: boolean,
): { to: string; label: string; title?: string } | null {
  const firstSheet = () => {
    for (const w of group.warnings) {
      for (const part of splitWarning(w, sheetLinks.keys())) {
        if (typeof part !== 'string' && sheetLinks.has(part.label)) {
          return { id: sheetLinks.get(part.label)!, label: part.label };
        }
      }
    }
    return null;
  };
  switch (group.kind) {
    case 'flagged': {
      const sheet = firstSheet();
      if (sheet && !canEdit) {
        return { to: `/projects/${projectId}/sheets/${sheet.id}`, label: `Open ${sheet.label}` };
      }
      return sheet
        ? {
            to: `/projects/${projectId}/sheets/${sheet.id}?review=1`,
            label: 'Start review',
            title: `Open ${sheet.label} at the first item that needs review`,
          }
        : null;
    }
    case 'unreviewed':
      return { to: `/projects/${projectId}/sheets?review=1`, label: 'Show sheets' };
    case 'repeated':
      return { to: `/projects/${projectId}/sheets`, label: 'Go to sheets' };
    case 'scale':
    case 'fix': {
      const sheet = firstSheet();
      return sheet
        ? { to: `/projects/${projectId}/sheets/${sheet.id}`, label: `Open ${sheet.label}` }
        : null;
    }
    default:
      return null;
  }
}

/** One warning sentence with the sheets it names linked to the viewer. */
function WarningText({
  projectId,
  text,
  sheetLinks,
  canEdit,
}: {
  projectId: string;
  text: string;
  sheetLinks: ReadonlyMap<string, string>;
  canEdit: boolean;
}) {
  const parts = splitWarning(text, sheetLinks.keys());
  const review = canEdit && isFlaggedItemsWarning(text);
  return (
    <>
      {parts.map((part, i) => {
        if (typeof part === 'string') {
          // "Turn off In takeoff on the copy you don’t need on the Sheets tab": link the tab.
          const [before, after] = part.split(SHEETS_TAB);
          if (after === undefined) return part;
          return (
            <Fragment key={i}>
              {before}
              <Link to={`/projects/${projectId}/sheets`} className={LINK}>
                the Sheets tab
              </Link>
              {after}
            </Fragment>
          );
        }
        const sheetId = sheetLinks.get(part.label);
        if (!sheetId) return part.label;
        return (
          <Link
            key={i}
            to={`/projects/${projectId}/sheets/${sheetId}${review ? '?review=1' : ''}`}
            className={LINK}
            title={
              review ? `Open ${part.label} at the items that need review` : `Open ${part.label}`
            }
          >
            {part.label}
          </Link>
        );
      })}
    </>
  );
}

/**
 * The count beside a group's title, in its own words: "Notes" is kept for text printed on
 * the drawing, so the analysis's findings are things to check or items left out.
 */
function groupCount(kind: WarningKind, n: number): string {
  if (kind === 'fix') return `${formatInteger(n)} to check`;
  if (kind === 'not_counted') return `${formatInteger(n)} left out`;
  return pluralize(n, 'item');
}
