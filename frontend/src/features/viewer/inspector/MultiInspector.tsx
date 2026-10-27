/**
 * Inspector for a multi-selection: bulk reclassify, resize, existing, type, verify, delete.
 * Fields show the shared value, or "Mixed" when the selection disagrees.
 */
import { CircleCheck, Crosshair, Trash2 } from 'lucide-react';
import { Fragment, useId } from 'react';

import { Button, Checkbox, Field, IconButton, Kbd, Measure } from '@/components/ui';
import { formatInteger } from '@/lib/format';
import { itemReference } from '@/lib/referenceViews';

import { describeEntries } from '../lib/commands';
import type { AnyItem, ItemKey } from '../lib/items';
import { formatPipeLength, lengthIsProvisional } from '../lib/measure';
import { awaitingVerification, needsReview } from '../lib/review';
import { useViewerModel, useViewerServices } from '../state/context';
import {
  FittingTypeSelect,
  FixtureTypeSelect,
  SizeSelect,
  SystemChips,
} from '../components/fields';
import { InspectorSection } from './InspectorSection';

/** The value all items share, `undefined` when they differ (or there are none). */
function shared<T>(values: readonly T[]): T | undefined {
  if (values.length === 0) return undefined;
  const first = values[0]!;
  return values.every((v) => v === first) ? first : undefined;
}

export function MultiInspector({
  entries,
  keys,
}: {
  entries: readonly AnyItem[];
  keys: readonly ItemKey[];
}) {
  const { actions, editor, readOnly = false } = useViewerServices();
  const { reference, countsForReview, detail } = useViewerModel();
  const sizeId = useId();
  const typeId = useId();

  const pipes = entries.flatMap((e) => (e.kind === 'pipe' ? [e.item] : []));
  const fittings = entries.flatMap((e) => (e.kind === 'fitting' ? [e.item] : []));
  const fixtures = entries.flatMap((e) => (e.kind === 'fixture' ? [e.item] : []));
  const withSystem = [...pipes, ...fittings];
  const withSize = [...pipes, ...fittings];

  const system = shared(withSystem.map((i) => i.system.toUpperCase()));
  const size = shared(withSize.map((i) => i.size_in));
  const existing = shared(withSystem.map((i) => i.existing));
  const onlyFittings = fittings.length > 0 && pipes.length === 0 && fixtures.length === 0;
  const onlyFixtures = fixtures.length > 0 && pipes.length === 0 && fittings.length === 0;
  const fittingType = shared(fittings.map((f) => f.type));
  const fixtureType = shared(fixtures.map((f) => f.type));
  // Flagged items the takeoff counts: the ones the header's Needs review count holds.
  const flagged = entries.filter((e) => needsReview(e) && countsForReview(e)).length;
  const unverified = entries.filter(awaitingVerification).length;
  const totalFt = pipes.reduce((sum, p) => sum + (p.length_ft ?? 0), 0);
  const referenceCount = entries.filter((e) => itemReference(reference, e.kind, e.item)).length;
  // Figures in tabular digits; the words stay in the text face ("reference-only").
  const summary: [string, string][] = [];
  const provisional = pipes.some((p) => lengthIsProvisional(detail.sheet, p));
  if (pipes.length > 0)
    summary.push([
      formatPipeLength(totalFt, provisional),
      provisional ? 'of pipe (provisional)' : 'of pipe',
    ]);
  if (flagged > 0)
    summary.push([formatInteger(flagged), flagged === 1 ? 'needs review' : 'need review']);
  if (referenceCount > 0) summary.push([formatInteger(referenceCount), 'reference-only']);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-start gap-2 border-b border-line px-4 py-4">
        <div className="min-w-0 flex-1">
          <p className="num text-xs text-ink-subtle">{formatInteger(entries.length)} selected</p>
          <h2
            tabIndex={-1}
            data-inspector-heading=""
            className="rounded-sm text-base font-semibold text-ink focus-ring outline-none"
          >
            {describeEntries(entries)}
          </h2>
          {summary.length > 0 ? (
            <p className="mt-1 text-xs text-ink-muted">
              {summary.map(([figure, words], i) => (
                <Fragment key={words}>
                  {i > 0 ? ' · ' : null}
                  <span className="whitespace-nowrap">
                    <span className="num">
                      <Measure>{figure}</Measure>
                    </span>{' '}
                    {words}
                  </span>
                </Fragment>
              ))}
            </p>
          ) : null}
        </div>
        <IconButton
          label="Zoom to selection"
          icon={<Crosshair />}
          size="sm"
          shortcut={<Kbd>Z</Kbd>}
          onClick={() => actions.zoomToSelection()}
        />
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {readOnly ? (
          <p className="px-4 py-4 text-sm text-ink-subtle">
            Select one item to see its system, size and history.
          </p>
        ) : null}
        {!readOnly && withSystem.length > 0 ? (
          <InspectorSection
            title="System"
            aside={fixtures.length > 0 ? 'Fixtures keep their own' : undefined}
          >
            <SystemChips
              value={system ?? null}
              mixed={system === undefined}
              onChange={(code) => void editor.updateMany(keys, { system: code }, 'Change system')}
            />
          </InspectorSection>
        ) : null}

        {!readOnly && (withSize.length > 0 || onlyFittings || onlyFixtures) ? (
          <InspectorSection title="Properties">
            <div className="flex flex-col gap-4">
              {withSize.length > 0 ? (
                <Field label="Size" id={sizeId}>
                  <SizeSelect
                    id={sizeId}
                    value={size ?? null}
                    mixed={size === undefined}
                    allowNone={false}
                    onChange={(v) => {
                      if (v != null) void editor.updateMany(keys, { size_in: v }, 'Change size');
                    }}
                  />
                </Field>
              ) : null}
              {onlyFittings ? (
                <Field label="Fitting type" id={typeId}>
                  <FittingTypeSelect
                    id={typeId}
                    value={fittingType ?? null}
                    mixed={fittingType === undefined}
                    onChange={(type) =>
                      void editor.updateMany(keys, { type }, 'Change fitting type')
                    }
                  />
                </Field>
              ) : null}
              {onlyFixtures ? (
                <Field label="Fixture type" id={typeId}>
                  <FixtureTypeSelect
                    id={typeId}
                    value={fixtureType ?? null}
                    mixed={fixtureType === undefined}
                    onChange={(type) =>
                      void editor.updateMany(keys, { type }, 'Change fixture type')
                    }
                  />
                </Field>
              ) : null}
              {withSystem.length > 0 ? (
                <Checkbox
                  checked={existing === true}
                  indeterminate={existing === undefined}
                  onCheckedChange={(checked) =>
                    void editor.updateMany(
                      keys,
                      { existing: checked },
                      checked ? 'Mark existing' : 'Mark new',
                    )
                  }
                  label="Existing"
                  description="Existing work is left out of the takeoff unless you include it."
                />
              ) : null}
            </div>
          </InspectorSection>
        ) : null}
      </div>

      {readOnly ? null : (
        <div className="flex items-center gap-2 border-t border-line bg-surface px-4 py-3">
          {unverified > 0 ? (
            <Button
              variant="primary"
              className="flex-1"
              leftIcon={<CircleCheck />}
              onClick={() => actions.verifySelection()}
              data-inspector-primary=""
            >
              Verify {formatInteger(unverified)}
            </Button>
          ) : (
            <p className="flex h-8 flex-1 items-center gap-2 text-sm font-medium text-success-fg">
              <CircleCheck className="size-4 text-success" aria-hidden="true" />
              All verified
            </p>
          )}
          <Button
            variant="secondary"
            leftIcon={<Trash2 />}
            className="hover:border-danger/40 hover:text-danger"
            onClick={() => void editor.remove(keys)}
          >
            Delete {formatInteger(entries.length)}
          </Button>
        </div>
      )}
    </div>
  );
}
