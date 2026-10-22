/**
 * Inspector for one selected item: reclassify (system), size, existing, type, tag; review
 * state with the reasons it was flagged; Mark verified and Delete.
 */
import { AlertTriangle, CheckCircle2, Crosshair, Info, Trash2 } from 'lucide-react';
import { useEffect, useId, useState } from 'react';

import type { FittingOut, FixtureOut, PipeOut } from '@/api/types';
import { Badge, Button, ColorDot, Field, IconButton, Input, Kbd, Switch } from '@/components/ui';
import { formatPercent } from '@/lib/format';
import { itemReference, referenceLabel } from '@/lib/referenceViews';
import { HistoryList } from '@/features/history/HistoryList';
import { ITEM_STATUS, useVocabulary } from '@/lib/systems';

import { type AnyItem, itemKey } from '../lib/items';
import { formatLengthFtIn, scaleAt } from '../lib/measure';
import { isSuggestion, reviewReasonLabels } from '../lib/review';
import { useViewerModel, useViewerServices } from '../state/context';
import { fittingName, fixtureName } from '../vocabulary';
import {
  FittingTypeSelect,
  FixtureTypeSelect,
  SizeSelect,
  SystemChips,
} from '../components/fields';
import { InspectorSection } from './InspectorSection';
import { COMPONENT_TYPES, RISER_TYPE } from '@/api/typesRisers';
import { ComponentTagField, RiserFields } from '../risers/RiserFields';

/** End with a period unless the text already ends with punctuation. */
function sentence(text: string): string {
  const t = text.trimEnd();
  return /[.!?:;…]$/.test(t) ? t : `${t}.`;
}

function ReviewNotice({ entry }: { entry: AnyItem }) {
  const reasons = reviewReasonLabels(entry);
  if (reasons.length === 0) return null;
  return (
    <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning-subtle px-3 py-2 text-sm text-warning-fg">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div>
        <p className="font-medium">Needs review</p>
        <p className="text-xs">{sentence(reasons.join('. '))}</p>
      </div>
    </div>
  );
}

/** The item is drawn in a reference-only view: shown here, counted elsewhere. */
function ReferenceNotice({ entry }: { entry: AnyItem }) {
  const { reference } = useViewerModel();
  const ref = itemReference(reference, entry.kind, entry.item);
  if (!ref) return null;
  return (
    <div
      role="note"
      className="mb-2 flex items-start gap-2 rounded-md border border-line bg-muted px-3 py-2 text-sm text-ink-muted"
    >
      <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div>
        <p className="font-medium text-ink">{referenceLabel(ref)}</p>
        <p className="text-xs">
          Not counted on this sheet&rsquo;s takeoff.{ref.note ? ` ${ref.note}` : ''}
        </p>
      </div>
    </div>
  );
}

function Provenance({ entry }: { entry: AnyItem }) {
  const { item } = entry;
  const status = ITEM_STATUS[item.status];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
      <dt className="text-ink-subtle">Status</dt>
      <dd className="flex justify-end">
        <Badge tone={status.tone} dot>
          {status.label}
        </Badge>
      </dd>
      <dt className="text-ink-subtle">Source</dt>
      <dd className="text-right text-ink">
        {item.source === 'manual'
          ? 'Added by hand'
          : item.source === 'detector'
            ? 'Symbol detector'
            : 'Detected automatically'}
      </dd>
      {item.source !== 'manual' ? (
        <>
          <dt className="text-ink-subtle">Confidence</dt>
          <dd className="num text-right text-ink">{formatPercent(item.confidence * 100, 0)}</dd>
        </>
      ) : null}
      {entry.kind === 'pipe' && entry.item.notes ? (
        <>
          <dt className="col-span-2 mt-1 text-ink-subtle">How it was read</dt>
          <dd className="col-span-2 text-xs text-ink-muted">
            {sentence(entry.item.notes.charAt(0).toUpperCase() + entry.item.notes.slice(1))}
          </dd>
        </>
      ) : null}
    </dl>
  );
}

function PipeFields({ pipe }: { pipe: PipeOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const { detail } = useViewerModel();
  const sizeId = useId();
  const scale = scaleAt(detail.sheet, pipe.points[0] ?? [0, 0]);
  return (
    <>
      <InspectorSection title="System">
        <SystemChips
          value={pipe.system}
          disabled={readOnly}
          onChange={(system) => {
            if (system !== pipe.system)
              void editor.updateItem('pipe', pipe.id, { system }, 'Change system');
          }}
        />
      </InspectorSection>
      <InspectorSection title="Pipe">
        <div className="flex flex-col gap-3">
          <Field label="Size" id={sizeId} disabled={readOnly}>
            <SizeSelect
              id={sizeId}
              value={pipe.size_in}
              onChange={(size_in) => {
                if (size_in !== pipe.size_in)
                  void editor.updateItem('pipe', pipe.id, { size_in }, 'Change size');
              }}
            />
          </Field>
          <Switch
            size="sm"
            checked={pipe.existing}
            disabled={readOnly}
            onCheckedChange={(existing) =>
              void editor.updateItem(
                'pipe',
                pipe.id,
                { existing },
                existing ? 'Mark existing' : 'Mark new',
              )
            }
            label="Existing (E)"
            description="Existing pipe is left out of purchase totals by default."
          />
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-ink-subtle">Length</dt>
            <dd className="num text-right font-medium text-ink">
              {pipe.length_ft != null
                ? formatLengthFtIn(pipe.length_ft)
                : scale.nts
                  ? 'Not to scale'
                  : 'No scale set'}
            </dd>
            {pipe.material ? (
              <>
                <dt className="text-ink-subtle">Material</dt>
                <dd className="text-right text-ink">{pipe.material}</dd>
              </>
            ) : pipe.material_label ? (
              <>
                <dt className="text-ink-subtle">Material</dt>
                <dd
                  className="text-right text-ink"
                  title="Named in the pipe's label; the takeoff uses it"
                >
                  From label {pipe.material_label}
                </dd>
              </>
            ) : null}
          </dl>
        </div>
      </InspectorSection>
    </>
  );
}

function FittingFields({ fitting }: { fitting: FittingOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const typeId = useId();
  const sizeId = useId();
  return (
    <>
      <InspectorSection title="Fitting">
        <div className="flex flex-col gap-3">
          <Field label="Type" id={typeId} disabled={readOnly}>
            <FittingTypeSelect
              id={typeId}
              value={fitting.type}
              onChange={(type) =>
                type !== fitting.type &&
                void editor.updateItem('fitting', fitting.id, { type }, 'Change fitting type')
              }
            />
          </Field>
          <Field label="Size" id={sizeId} disabled={readOnly}>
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
            disabled={readOnly}
            onCheckedChange={(existing) =>
              void editor.updateItem(
                'fitting',
                fitting.id,
                { existing },
                existing ? 'Mark existing' : 'Mark new',
              )
            }
            label="Existing (E)"
            description="Existing fittings are left out of purchase totals by default."
          />
        </div>
      </InspectorSection>
      <InspectorSection title="System">
        <SystemChips
          value={fitting.system}
          disabled={readOnly}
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
  const typeId = useId();
  const tagId = useId();
  const [tag, setTag] = useState(fixture.tag ?? '');
  useEffect(() => setTag(fixture.tag ?? ''), [fixture.id, fixture.tag]);
  const commitTag = () => {
    const next = tag.trim() || null;
    if (next !== (fixture.tag ?? null))
      void editor.updateItem('fixture', fixture.id, { tag: next }, 'Change tag');
  };
  return (
    <InspectorSection title="Fixture">
      <div className="flex flex-col gap-3">
        <Field label="Type" id={typeId} disabled={readOnly}>
          <FixtureTypeSelect
            id={typeId}
            value={fixture.type}
            onChange={(type) =>
              type !== fixture.type &&
              void editor.updateItem('fixture', fixture.id, { type }, 'Change fixture type')
            }
          />
        </Field>
        <Field label="Tag" id={tagId} hint="As written on the plan, e.g. WC-1." disabled={readOnly}>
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

export function ItemInspector({ entry }: { entry: AnyItem }) {
  const { actions, editor, readOnly = false } = useViewerServices();
  const vocab = useVocabulary();
  const key = itemKey(entry.kind, entry.item.id);
  const verified = entry.item.status === 'verified';
  const suggestion = isSuggestion(entry.item);

  let title: string;
  let color: string | null = null;
  switch (entry.kind) {
    case 'pipe':
      title = `${entry.item.size_in != null ? `${vocab.sizeLabel(entry.item.size_in)} ` : ''}${vocab.systemName(entry.item.system)}`;
      color = vocab.systemColor(entry.item.system);
      break;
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
      <div className="flex items-start gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="text-xs text-ink-subtle">
            {entry.kind === 'pipe'
              ? 'Pipe'
              : entry.kind === 'fixture'
                ? 'Fixture'
                : entry.item.type === RISER_TYPE
                  ? 'Riser'
                  : COMPONENT_TYPES.includes(entry.item.type)
                    ? 'Valve / in-line component'
                    : 'Fitting'}
          </p>
          <h2 className="flex items-center gap-2 text-base font-semibold text-ink">
            {color ? <ColorDot color={color} size="md" /> : null}
            <span className="truncate">{title}</span>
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

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        <div className="px-4 pt-3">
          <ReferenceNotice entry={entry} />
          <ReviewNotice entry={entry} />
        </div>
        {entry.kind === 'pipe' ? <PipeFields pipe={entry.item} /> : null}
        {entry.kind === 'fitting' ? <FittingFields fitting={entry.item} /> : null}
        {entry.kind === 'fitting' && entry.item.type === RISER_TYPE ? (
          <RiserFields fitting={entry.item} />
        ) : null}
        {entry.kind === 'fitting' && COMPONENT_TYPES.includes(entry.item.type) ? (
          <ComponentTagField fitting={entry.item} />
        ) : null}
        {entry.kind === 'fixture' ? <FixtureFields fixture={entry.item} /> : null}
        <InspectorSection title="Review">
          <Provenance entry={entry} />
        </InspectorSection>
        <InspectorSection title="History">
          <HistoryList
            sheetId={entry.item.sheet_id}
            itemId={entry.item.id}
            emptyText="Not changed since it was detected."
          />
        </InspectorSection>
      </div>

      {readOnly ? null : (
        <div className="flex items-center gap-2 border-t border-line px-4 py-3">
          <Button
            variant={verified ? 'secondary' : 'primary'}
            className="flex-1"
            disabled={verified}
            leftIcon={<CheckCircle2 />}
            onClick={() => actions.verifySelection()}
          >
            {verified ? 'Verified' : suggestion ? 'Accept suggestion' : 'Mark verified'}
            {verified ? null : (
              <Kbd className="ml-1 [&_kbd]:border-white/30 [&_kbd]:bg-white/10 [&_kbd]:text-white [&_kbd]:shadow-none">
                ↵
              </Kbd>
            )}
          </Button>
          <IconButton
            label={suggestion ? 'Dismiss suggestion' : 'Delete'}
            icon={<Trash2 />}
            variant="secondary"
            shortcut={<Kbd>Del</Kbd>}
            onClick={() => void editor.remove([key])}
          />
        </div>
      )}
    </div>
  );
}
