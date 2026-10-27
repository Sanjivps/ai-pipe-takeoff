/**
 * Inspector for one selected item: what it is and where it came from, why it needs review,
 * then its system, size, existing, type and tag; its history; and Mark verified / Delete.
 * A view-only account sees the same values as text.
 */
import { CircleCheck, Crosshair, Info, PencilLine, Trash2, TriangleAlert } from 'lucide-react';
import { useEffect, useId, useState } from 'react';

import type { FittingOut, FixtureOut, PipeOut } from '@/api/types';
import {
  Button,
  ColorDot,
  Field,
  IconButton,
  Input,
  Kbd,
  StatusBadge,
  Switch,
} from '@/components/ui';
import { formatPercent } from '@/lib/format';
import { itemReference, referencePlace } from '@/lib/referenceViews';
import { HistoryList } from '@/features/history/HistoryList';
import { UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';
import { COMPONENT_TYPES, RISER_TYPE } from '@/api/typesRisers';

import { type AnyItem, itemKey } from '../lib/items';
import { formatPipeLength, lengthIsProvisional, scaleAt } from '../lib/measure';
import {
  awaitingVerification,
  blockingReasons,
  displayStatus,
  isSuggestion,
  notesWithoutSchedule,
  resolvedScheduleFinding,
  needsReview,
  notCountedLabel,
  reviewReasonLabels,
  reviewReasons,
  scheduleMismatch,
} from '../lib/review';
import { notCountedReason } from '../lib/takeoffScope';
import { materialBasis } from '../lib/material';
import { useViewerModel, useViewerServices } from '../state/context';
import { fittingName, fixtureName } from '../vocabulary';
import {
  FittingTypeSelect,
  FixtureTypeSelect,
  SizeSelect,
  SystemChips,
} from '../components/fields';
import { ComponentTagField, RiserFields } from '../risers/RiserFields';
import { Facts, type Fact } from './Facts';
import { InspectorSection } from './InspectorSection';

/** End with a period unless the text already ends with punctuation. */
function sentence(text: string): string {
  const t = text.trimEnd();
  return /[.!?:;…]$/.test(t) ? t : `${t}.`;
}

const EXISTING_HELP = 'Existing work is left out of the takeoff unless you include it.';

/**
 * Why the item needs review, in plain words (the badge above already says it does). For an
 * item the takeoff leaves out (`counts` false) the same reasons are a quiet note under the
 * reference or not-counted notice: nothing to fix on this sheet.
 */
function ReviewNotice({ entry, counts }: { entry: AnyItem; counts: boolean }) {
  const { reference } = useViewerModel();
  const reasons = reviewReasonLabels(entry);
  if (reasons.length === 0) return null;
  if (!counts) {
    const ref = itemReference(reference, entry.kind, entry.item);
    const where = ref
      ? ref.kind === 'duplicate'
        ? 'Fix it on the other plan, where it is counted.'
        : `Fix it on ${referencePlace(ref)}, where it is counted.`
      : 'It is not in the takeoff, so it doesn’t need review here.';
    return (
      <p className="pl-6 text-xs text-ink-subtle">
        {sentence(reasons.join('. '))} {where}
      </p>
    );
  }
  return (
    <p className="flex items-start gap-2 text-sm text-ink">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
      <span>{sentence(reasons.join('. '))}</span>
    </p>
  );
}

/**
 * The item is drawn in a reference-only view (shown here, counted elsewhere), or the takeoff
 * leaves it out for another reason (a riser or detail repeat, excluded existing work).
 */
function ReferenceNotice({ entry, counts }: { entry: AnyItem; counts: boolean }) {
  const { reference, scope } = useViewerModel();
  const ref = itemReference(reference, entry.kind, entry.item);
  if (!ref) {
    const why = counts ? null : notCountedReason(entry, scope);
    if (!why) return null;
    return (
      <p role="note" className="flex items-start gap-2 text-sm text-ink-muted">
        <Info className="mt-0.5 size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
        <span>
          <span className="font-medium text-ink">Not counted here.</span> {why}
        </span>
      </p>
    );
  }
  const where = `Reference only, counted on ${referencePlace(ref)}`;
  return (
    <p role="note" className="flex items-start gap-2 text-sm text-ink-muted">
      <Info className="mt-0.5 size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
      <span>
        <span className="font-medium text-ink">{where}.</span> Not in this sheet’s takeoff.
      </span>
    </p>
  );
}

/**
 * "Detected automatically · 61% confidence": where the item came from, on one quiet line.
 * The confidence is amber only while it is what puts the item up for review. The schedule
 * check sets an artificial confidence to flag a pipe, so such a pipe shows no figure: the
 * mismatch itself is the reason.
 */
function SourceLine({ entry, counts }: { entry: AnyItem; counts: boolean }) {
  const { item } = entry;
  if (item.source === 'manual')
    // The "Added" badge already says it; verified or flagged, say where it came from.
    return displayStatus(entry, counts) === 'added' ? null : (
      <span className="text-xs text-ink-subtle">Added by hand</span>
    );
  const from = item.source === 'detector' ? 'Found by symbol match' : 'Detected automatically';
  if (entry.kind === 'pipe' && scheduleMismatch(entry.item))
    return <span className="text-xs text-ink-subtle">{from}</span>;
  const low = counts && reviewReasons(entry).includes('low-confidence');
  return (
    <span className="num text-xs text-ink-subtle">
      {from} ·{' '}
      <span className={low ? 'text-warning-fg' : undefined}>
        {formatPercent(item.confidence * 100, 0)} confidence
      </span>
    </span>
  );
}

function ItemStatus({ entry, counts }: { entry: AnyItem; counts: boolean }) {
  const { reference } = useViewerModel();
  const status = displayStatus(entry, counts);
  if (status === 'edited') return <StatusBadge status="detected">Edited</StatusBadge>;
  if (status === 'added') return <StatusBadge status="detected">Added</StatusBadge>;
  if (status === 'detected') return <StatusBadge status="unverified" />;
  if (status === 'not_counted')
    return (
      <StatusBadge status="detected">
        {notCountedLabel(itemReference(reference, entry.kind, entry.item) != null)}
      </StatusBadge>
    );
  return <StatusBadge status={status} />;
}

/**
 * "How it was read": the detection's own notes ("size from an identical labeled branch"),
 * without the schedule check's sentence, which is the review reason while it applies. Once
 * the size was changed or the pipe verified, what the schedule said stays here, muted.
 */
function ReadingNotes({ pipe, entry }: { pipe: PipeOut; entry: AnyItem }) {
  const notes = notesWithoutSchedule(pipe.notes);
  const finding = resolvedScheduleFinding(entry);
  const label = pipe.material_label?.trim();
  if (!notes && !finding && !label) return null;
  return (
    <InspectorSection title="How it was read">
      <div className="flex flex-col gap-1 text-xs text-ink-muted">
        {label ? <p className="num">Label on the drawing: {label}</p> : null}
        {notes ? <p>{sentence(notes.charAt(0).toUpperCase() + notes.slice(1))}</p> : null}
        {finding ? <p className="num text-ink-subtle">Original reading: {finding}.</p> : null}
      </div>
    </InspectorSection>
  );
}

function SystemText({ code }: { code: string }) {
  const vocab = useVocabulary();
  return (
    <span className="inline-flex items-center justify-end gap-1.5">
      <ColorDot color={vocab.systemColor(code)} />
      {code.toUpperCase() === UNKNOWN_SYSTEM ? 'No system' : vocab.systemName(code)}
    </span>
  );
}

function PipeFields({ pipe }: { pipe: PipeOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const { detail } = useViewerModel();
  const vocab = useVocabulary();
  const sizeId = useId();
  const scale = scaleAt(detail.sheet, pipe.points[0] ?? [0, 0]);
  // Measured with a scale whose print size isn't confirmed: shown as approximate until it is.
  const provisional = lengthIsProvisional(detail.sheet, pipe);
  const length =
    pipe.length_ft != null
      ? formatPipeLength(pipe.length_ft, provisional)
      : scale.nts
        ? 'Not to scale'
        : 'No scale set';
  const provisionalNote = provisional ? (
    <p className="mt-1.5 text-xs leading-5 text-ink-subtle">
      Provisional: the sheet’s print size isn’t confirmed. Calibrate the scale or pick the print
      size to settle it.
    </p>
  ) : null;
  // What the takeoff orders for this pipe (resolved on the server), with its basis in quiet
  // text. The raw label is under "How it was read", never the material itself.
  const basis = materialBasis(pipe, vocab);
  const material: Fact | null = pipe.material ? { label: 'Material', value: pipe.material } : null;
  // Under the figures, full width: a long basis wraps as a sentence, not a ragged column.
  const basisNote =
    pipe.material && basis ? (
      <p className="mt-1.5 text-xs leading-5 text-ink-subtle">{sentence(basis)}</p>
    ) : null;

  if (readOnly) {
    return (
      <InspectorSection title="Pipe">
        <Facts
          facts={[
            { label: 'System', value: <SystemText code={pipe.system} /> },
            {
              label: 'Size',
              value: pipe.size_in != null ? vocab.sizeLabel(pipe.size_in) : 'Not set',
              numeric: true,
            },
            { label: 'Length', value: length, numeric: true, strong: true },
            { label: 'Existing', value: pipe.existing ? 'Yes' : 'No' },
            material,
          ]}
        />
        {provisionalNote}
        {basisNote}
      </InspectorSection>
    );
  }

  return (
    <>
      <InspectorSection title="System">
        <SystemChips
          value={pipe.system}
          onChange={(system) => {
            if (system !== pipe.system)
              void editor.updateItem('pipe', pipe.id, { system }, 'Change system');
          }}
        />
      </InspectorSection>
      <InspectorSection title="Pipe">
        <div className="flex flex-col gap-4">
          <div data-inspector-field="size">
            <Field label="Size" id={sizeId}>
              <SizeSelect
                id={sizeId}
                value={pipe.size_in}
                onChange={(size_in) => {
                  if (size_in !== pipe.size_in)
                    void editor.updateItem('pipe', pipe.id, { size_in }, 'Change size');
                }}
              />
            </Field>
          </div>
          <Switch
            size="sm"
            checked={pipe.existing}
            onCheckedChange={(existing) =>
              void editor.updateItem(
                'pipe',
                pipe.id,
                { existing },
                existing ? 'Mark existing' : 'Mark new',
              )
            }
            label="Existing"
            description={EXISTING_HELP}
          />
          <div>
            <Facts
              facts={[{ label: 'Length', value: length, numeric: true, strong: true }, material]}
            />
            {provisionalNote}
            {basisNote}
          </div>
        </div>
      </InspectorSection>
    </>
  );
}

function FittingFields({ fitting }: { fitting: FittingOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const vocab = useVocabulary();
  const typeId = useId();
  const sizeId = useId();

  if (readOnly) {
    return (
      <InspectorSection title="Fitting">
        <Facts
          facts={[
            { label: 'Type', value: fittingName(vocab, fitting.type) },
            { label: 'System', value: <SystemText code={fitting.system} /> },
            {
              label: 'Size',
              value:
                fitting.size_label ??
                (fitting.size_in != null ? vocab.sizeLabel(fitting.size_in) : 'Not set'),
              numeric: true,
            },
            { label: 'Existing', value: fitting.existing ? 'Yes' : 'No' },
          ]}
        />
      </InspectorSection>
    );
  }

  return (
    <>
      <InspectorSection title="Fitting">
        <div className="flex flex-col gap-4">
          <Field label="Type" id={typeId}>
            <FittingTypeSelect
              id={typeId}
              value={fitting.type}
              onChange={(type) =>
                type !== fitting.type &&
                void editor.updateItem('fitting', fitting.id, { type }, 'Change fitting type')
              }
            />
          </Field>
          <Field label="Size" id={sizeId}>
            <SizeSelect
              id={sizeId}
              value={fitting.size_in}
              onChange={(size_in) =>
                size_in !== fitting.size_in &&
                void editor.updateItem('fitting', fitting.id, { size_in }, 'Change size')
              }
            />
          </Field>
          <Switch
            size="sm"
            checked={fitting.existing}
            onCheckedChange={(existing) =>
              void editor.updateItem(
                'fitting',
                fitting.id,
                { existing },
                existing ? 'Mark existing' : 'Mark new',
              )
            }
            label="Existing"
            description={EXISTING_HELP}
          />
        </div>
      </InspectorSection>
      <InspectorSection title="System">
        <SystemChips
          value={fitting.system}
          onChange={(system) =>
            system !== fitting.system &&
            void editor.updateItem('fitting', fitting.id, { system }, 'Change system')
          }
        />
      </InspectorSection>
    </>
  );
}

function FixtureFields({ fixture }: { fixture: FixtureOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const vocab = useVocabulary();
  const typeId = useId();
  const tagId = useId();
  const [tag, setTag] = useState(fixture.tag ?? '');
  useEffect(() => setTag(fixture.tag ?? ''), [fixture.id, fixture.tag]);
  const commitTag = () => {
    const next = tag.trim() || null;
    if (next !== (fixture.tag ?? null))
      void editor.updateItem('fixture', fixture.id, { tag: next }, 'Change tag');
  };

  if (readOnly) {
    return (
      <InspectorSection title="Fixture">
        <Facts
          facts={[
            { label: 'Type', value: fixtureName(vocab, fixture.type) },
            { label: 'Tag', value: fixture.tag ?? '—' },
          ]}
        />
      </InspectorSection>
    );
  }

  return (
    <InspectorSection title="Fixture">
      <div className="flex flex-col gap-4">
        <Field label="Type" id={typeId}>
          <FixtureTypeSelect
            id={typeId}
            value={fixture.type}
            onChange={(type) =>
              type !== fixture.type &&
              void editor.updateItem('fixture', fixture.id, { type }, 'Change fixture type')
            }
          />
        </Field>
        <Field label="Tag" id={tagId} hint="As written on the plan, e.g. WC-1.">
          <Input
            id={tagId}
            size="sm"
            value={tag}
            maxLength={24}
            onChange={(e) => setTag(e.target.value)}
            onBlur={commitTag}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                commitTag();
                (e.target as HTMLInputElement).blur();
              }
              if (e.key === 'Escape') {
                setTag(fixture.tag ?? '');
                (e.target as HTMLInputElement).blur();
              }
            }}
          />
        </Field>
      </div>
    </InspectorSection>
  );
}

/** Kind label above the title: Pipe, Fixture, Riser, Valve / in-line component, Fitting. */
function kindLabel(entry: AnyItem): string {
  if (entry.kind === 'pipe') return 'Pipe';
  if (entry.kind === 'fixture') return 'Fixture';
  if (entry.item.type === RISER_TYPE) return 'Riser';
  if (COMPONENT_TYPES.includes(entry.item.type)) return 'Valve / in-line component';
  return 'Fitting';
}

/**
 * The inspector for one item. Its heading takes focus (not a Tab stop) when the button that
 * had it goes away (Inspector `useKeepFocus`).
 */
export function ItemInspector({ entry }: { entry: AnyItem }) {
  const { actions, editor, readOnly = false } = useViewerServices();
  const { reference, countsForReview } = useViewerModel();
  const vocab = useVocabulary();
  const key = itemKey(entry.kind, entry.item.id);
  // Verified and complete: a verified pipe with no size or system is back in the loop.
  const verified = entry.item.status === 'verified' && blockingReasons(entry).length === 0;
  const awaiting = awaitingVerification(entry);
  const suggestion = isSuggestion(entry.item);
  const counts = countsForReview(entry);

  let title: string;
  let color: string | null = null;
  switch (entry.kind) {
    case 'pipe': {
      const system =
        entry.item.system.toUpperCase() === UNKNOWN_SYSTEM
          ? 'Pipe, no system'
          : vocab.systemName(entry.item.system);
      title = `${entry.item.size_in != null ? `${vocab.sizeLabel(entry.item.size_in)} ` : ''}${system}`;
      color = vocab.systemColor(entry.item.system);
      break;
    }
    case 'fitting':
      title = fittingName(vocab, entry.item.type);
      if (entry.item.tag) title = `${title} (${entry.item.tag})`;
      color = vocab.systemColor(entry.item.system);
      break;
    case 'fixture':
      title = `${fixtureName(vocab, entry.item.type)}${entry.item.tag ? ` (${entry.item.tag})` : ''}`;
      break;
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="border-b border-line px-4 py-4">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className="text-xs text-ink-subtle">{kindLabel(entry)}</p>
            <h2
              tabIndex={-1}
              data-inspector-heading=""
              className="flex items-center gap-2 rounded-sm text-base font-semibold text-ink focus-ring outline-none"
            >
              {color ? <ColorDot color={color} size="md" /> : null}
              <span className="truncate" title={title}>
                {title}
              </span>
            </h2>
          </div>
          <IconButton
            label="Zoom to item"
            icon={<Crosshair />}
            size="sm"
            shortcut={<Kbd>Z</Kbd>}
            onClick={() => actions.focusItem(key)}
          />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1">
          <ItemStatus entry={entry} counts={counts} />
          <SourceLine entry={entry} counts={counts} />
        </div>
        {needsReview(entry) || itemReference(reference, entry.kind, entry.item) ? (
          <div className="mt-3 flex flex-col gap-2">
            {counts ? (
              <ReviewNotice entry={entry} counts />
            ) : (
              <>
                <ReferenceNotice entry={entry} counts={false} />
                <ReviewNotice entry={entry} counts={false} />
              </>
            )}
            {counts ? <ReferenceNotice entry={entry} counts /> : null}
          </div>
        ) : null}
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {entry.kind === 'pipe' ? <PipeFields pipe={entry.item} /> : null}
        {entry.kind === 'fitting' ? <FittingFields fitting={entry.item} /> : null}
        {entry.kind === 'fitting' && entry.item.type === RISER_TYPE ? (
          <RiserFields fitting={entry.item} />
        ) : null}
        {entry.kind === 'fitting' && COMPONENT_TYPES.includes(entry.item.type) ? (
          <ComponentTagField fitting={entry.item} />
        ) : null}
        {entry.kind === 'fixture' ? <FixtureFields fixture={entry.item} /> : null}
        {entry.kind === 'pipe' ? <ReadingNotes pipe={entry.item} entry={entry} /> : null}
        <InspectorSection title="History">
          <HistoryList
            sheetId={entry.item.sheet_id}
            itemId={entry.item.id}
            emptyText="Not changed since it was detected."
          />
        </InspectorSection>
      </div>

      {readOnly ? null : (
        <div className="flex items-center gap-2 border-t border-line bg-surface px-4 py-3">
          {verified ? (
            <p className="flex h-8 flex-1 items-center gap-2 text-sm font-medium text-success-fg">
              <CircleCheck className="size-4 text-success" aria-hidden="true" />
              Verified
            </p>
          ) : !awaiting ? (
            // Drawn or counted by hand: it counts as reviewed, nothing to verify.
            <p className="flex h-8 flex-1 items-center gap-2 text-sm text-ink-muted">
              <PencilLine className="size-4 text-ink-subtle" aria-hidden="true" />
              Added by hand, counts as reviewed
            </p>
          ) : (
            <Button
              variant="primary"
              className="flex-1"
              leftIcon={<CircleCheck />}
              onClick={() => actions.verifySelection()}
              aria-keyshortcuts="Enter"
              data-inspector-primary=""
            >
              {suggestion ? 'Accept suggestion' : 'Mark verified'}
              <Kbd
                decorative
                className="ml-1 [&_kbd]:border-white/30 [&_kbd]:bg-white/10 [&_kbd]:text-white [&_kbd]:shadow-none"
              >
                ↵
              </Kbd>
            </Button>
          )}
          <IconButton
            label={suggestion ? 'Dismiss suggestion' : 'Delete'}
            icon={<Trash2 />}
            variant="secondary"
            shortcut={<Kbd>Del</Kbd>}
            className="hover:border-danger/40 hover:text-danger"
            onClick={() => void editor.remove([key])}
          />
        </div>
      )}
    </div>
  );
}
