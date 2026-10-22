/**
 * Inspector "Notes" section: the sheet's general and keyed notes as read from the drawing,
 * branches flagged against the fixture schedule, and the specification sections on a
 * specification sheet. Clicking a keyed note rings its numbers on the plan and brings them
 * into view; clicking a schedule flag selects the pipe.
 */
import { CircleCheck, Crosshair, ListChecks, X } from 'lucide-react';
import { useEffect, useState } from 'react';

import { IconButton } from '@/components/ui';
import { useSheetNotes } from '@/features/specs/api';
import type { NoteBlockOut, NoteItemOut, SheetNotesOut } from '@/features/specs/types';
import { cn } from '@/lib/cn';
import { formatSize, pluralize } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import { InspectorSection } from '../inspector/InspectorSection';
import { itemKey } from '../lib/items';
import { useViewerServices } from '../state/context';
import { displayTitle } from '../lib/text';
import { framingBox, setNoteFocus, useNoteFocus } from './noteFocus';

/** General-note blocks show this many items before "Show all". */
const COLLAPSED_ITEMS = 4;

export function NotesSection({ sheetId }: { sheetId: string }) {
  const notes = useSheetNotes(sheetId);
  const focus = useNoteFocus(sheetId);
  // Leaving the sheet drops its located markers.
  useEffect(() => () => setNoteFocus(null), [sheetId]);

  const data = notes.data;
  if (!data) return null; // loading, or an older server without notes: nothing to show
  const count = data.blocks.reduce((n, b) => n + b.items.length, 0);
  const empty = count === 0 && data.schedule_flags.length === 0 && data.specifications.length === 0;
  if (empty && data.read) return null;

  return (
    <InspectorSection
      title="Notes"
      aside={
        focus ? (
          <IconButton
            size="sm"
            label="Clear the marked notes"
            icon={<X />}
            onClick={() => setNoteFocus(null)}
          />
        ) : count > 0 ? (
          pluralize(count, 'note')
        ) : null
      }
    >
      {!data.read ? (
        <p className="text-xs text-ink-subtle">
          This sheet was analyzed before notes were read. Re-analyze it from More actions to read
          them.
        </p>
      ) : null}
      <div className="flex flex-col gap-3">
        {data.schedule_flags.length > 0 ? <ScheduleFlags data={data} /> : null}
        {data.blocks.map((block, bi) => (
          <NoteBlock key={`${bi}-${block.heading}`} data={data} block={block} sheetId={sheetId} />
        ))}
        {data.specifications.length > 0 ? <Specifications data={data} /> : null}
      </div>
    </InspectorSection>
  );
}

function NoteBlock({
  data,
  block,
  sheetId,
}: {
  data: SheetNotesOut;
  block: NoteBlockOut;
  sheetId: string;
}) {
  const [showAll, setShowAll] = useState(false);
  const keyed = block.kind === 'keyed';
  const items = keyed || showAll ? block.items : block.items.slice(0, COLLAPSED_ITEMS);
  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-ink-subtle" title={block.heading}>
        {displayTitle(block.heading.replace(/:\s*$/, ''))}
        {keyed ? <span className="sr-only"> (keyed notes)</span> : null}
      </p>
      <ol className="flex flex-col gap-1">
        {items.map((item, i) =>
          keyed ? (
            <KeyedItem key={i} data={data} item={item} sheetId={sheetId} />
          ) : (
            <li key={i} className="flex gap-2 text-xs text-ink-muted">
              {item.number ? (
                <span className="num w-5 shrink-0 text-right text-ink-subtle">{item.number}.</span>
              ) : null}
              <span className="min-w-0">{item.text}</span>
            </li>
          ),
        )}
      </ol>
      {!keyed && block.items.length > COLLAPSED_ITEMS ? (
        <button
          type="button"
          className="focus-ring mt-1.5 rounded-sm text-xs font-medium text-accent hover:underline"
          onClick={() => setShowAll((v) => !v)}
        >
          {showAll ? 'Show fewer' : `Show all ${block.items.length} notes`}
        </button>
      ) : null}
    </div>
  );
}

/**
 * A keyed note as a screen reader should hear it: the drawing's capitals in title case (some
 * readers spell out words in capitals), without its own closing period (the name goes on
 * with ". Show 1 place on the drawing").
 */
function spokenNote(text: string): string {
  return displayTitle(text.trim()).replace(/[.\s]+$/, '');
}

function KeyedItem({
  data,
  item,
  sheetId,
}: {
  data: SheetNotesOut;
  item: NoteItemOut;
  sheetId: string;
}) {
  const { controller } = useViewerServices();
  const focus = useNoteFocus(sheetId);
  const boxes = item.markers.map((m) => data.markers[m]?.bbox).filter((b) => b !== undefined);
  const label = `Keyed note ${item.number ?? ''}`.trim();
  const active = focus?.label === label && boxes.length > 0;
  const number = (
    <span
      aria-hidden="true"
      className={cn(
        'num flex h-5 min-w-5 shrink-0 items-center justify-center rounded border px-1 text-2xs',
        active
          ? 'border-warning-fg bg-warning-subtle text-warning-fg'
          : 'border-line text-ink-muted',
      )}
    >
      {item.number ?? '•'}
    </span>
  );
  if (boxes.length === 0) {
    return (
      <li className="flex gap-2 px-1 text-xs text-ink-muted">
        {number}
        <span className="min-w-0">
          {item.text}
          <span className="block text-ink-subtle">Not found on the drawing</span>
        </span>
      </li>
    );
  }
  const locate = () => {
    setNoteFocus({ sheetId, boxes, label });
    const box = framingBox(boxes, 12);
    if (box) {
      if (boxes.length > 1) controller.fitRect(box);
      else controller.frame(box);
    }
  };
  return (
    <li>
      <button
        type="button"
        onClick={locate}
        aria-pressed={active}
        aria-label={`${label}: ${spokenNote(item.text)}. Show ${pluralize(boxes.length, 'place')} on the drawing`}
        className={cn(
          'focus-ring group flex w-full gap-2 rounded px-1 py-0.5 text-left text-xs text-ink-muted hover:bg-muted',
          active && 'bg-muted text-ink',
        )}
      >
        {number}
        <span className="min-w-0 flex-1">{item.text}</span>
        <span className="flex shrink-0 items-start gap-0.5 pt-0.5 text-ink-subtle">
          {boxes.length > 1 ? <span className="num text-2xs">{boxes.length}</span> : null}
          <Crosshair className="size-3.5 opacity-60 group-hover:opacity-100" aria-hidden="true" />
        </span>
      </button>
    </li>
  );
}

function ScheduleFlags({ data }: { data: SheetNotesOut }) {
  const { actions } = useViewerServices();
  const vocab = useVocabulary();
  return (
    <div>
      <p className="mb-1.5 flex items-center gap-1 text-xs font-medium text-ink-subtle">
        <ListChecks className="size-3.5" aria-hidden="true" />
        Fixture schedule check
      </p>
      <ul className="flex flex-col gap-1">
        {data.schedule_flags.map((f) => (
          <li key={`${f.pipe_id}-${f.system}-${f.fixture_tag}`}>
            <button
              type="button"
              onClick={() => actions.focusItem(itemKey('pipe', f.pipe_id))}
              className="focus-ring flex w-full gap-2 rounded px-1 py-0.5 text-left text-xs hover:bg-muted"
              title={f.reason}
            >
              {f.resolved ? (
                <CircleCheck
                  className="mt-px size-3.5 shrink-0 text-success-fg"
                  aria-label="Checked"
                />
              ) : (
                <span
                  aria-hidden="true"
                  className="mt-1 size-2 shrink-0 rounded-full bg-warning-fg"
                />
              )}
              <span className={cn('min-w-0 flex-1', f.resolved ? 'text-ink-subtle' : 'text-ink')}>
                {f.fixture_tag} {vocab.systemName(f.system).toLowerCase()}: schedule{' '}
                {formatSize(f.schedule_size_in)}, drawn {formatSize(f.drawn_size_in)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <p className="mt-1 text-xs text-ink-subtle">
        The drawn size is kept. Check the branch and verify or edit it.
      </p>
    </div>
  );
}

function Specifications({ data }: { data: SheetNotesOut }) {
  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-ink-subtle">Specification sections</p>
      <ul className="flex flex-col gap-1">
        {data.specifications.map((s) => (
          <li key={`${s.number}-${s.title}`}>
            <details className="group text-xs">
              <summary className="focus-ring cursor-pointer rounded px-1 py-0.5 text-ink-muted hover:bg-muted">
                <span className="num text-ink">{s.number}</span> {s.title}
              </summary>
              <ol className="mt-1 flex flex-col gap-1 pl-3">
                {s.paragraphs.map((p, i) => (
                  <li key={i} className="flex gap-2 text-ink-muted">
                    {p.number ? (
                      <span className="num shrink-0 text-ink-subtle">{p.number}</span>
                    ) : null}
                    <span className="min-w-0">{p.text}</span>
                  </li>
                ))}
              </ol>
            </details>
          </li>
        ))}
      </ul>
    </div>
  );
}
