/**
 * Inspector for a multi-selection: bulk reclassify, resize, existing, type, verify, delete.
 * Fields show the shared value, or "Mixed" when the selection disagrees.
 */
import { CheckCircle2, Crosshair, Trash2 } from 'lucide-react';
import { useId } from 'react';

import { Button, Checkbox, Field, IconButton, Kbd } from '@/components/ui';
import { formatInteger } from '@/lib/format';

import { describeEntries } from '../lib/commands';
import type { AnyItem, ItemKey } from '../lib/items';
import { formatLengthFtIn } from '../lib/measure';
import { needsReview } from '../lib/review';
import { useViewerServices } from '../state/context';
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
  const flagged = entries.filter(needsReview).length;
  const unverified = entries.filter((e) => e.item.status !== 'verified').length;
  const totalFt = pipes.reduce((sum, p) => sum + (p.length_ft ?? 0), 0);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-start gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="text-xs text-ink-subtle">{formatInteger(entries.length)} selected</p>
          <h2 className="text-base font-semibold text-ink">{describeEntries(entries)}</h2>
          <p className="num mt-0.5 text-xs text-ink-subtle">
            {pipes.length > 0 ? `${formatLengthFtIn(totalFt)} of pipe` : null}
            {pipes.length > 0 && flagged > 0 ? ', ' : null}
            {flagged > 0 ? `${formatInteger(flagged)} need review` : null}
          </p>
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
        {withSystem.length > 0 ? (
          <InspectorSection
            title="System"
            aside={fixtures.length > 0 ? 'Fixtures keep their own' : undefined}
          >
            <SystemChips
              value={system ?? null}
              mixed={system === undefined}
              disabled={readOnly}
              onChange={(code) => void editor.updateMany(keys, { system: code }, 'Change system')}
            />
          </InspectorSection>
        ) : null}

        {withSize.length > 0 || onlyFittings || onlyFixtures ? (
          <InspectorSection title="Properties">
            <div className="flex flex-col gap-3">
              {withSize.length > 0 ? (
                <Field label="Size" id={sizeId} disabled={readOnly}>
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
                <Field label="Fitting type" id={typeId} disabled={readOnly}>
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
                <Field label="Fixture type" id={typeId} disabled={readOnly}>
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
                  disabled={readOnly}
                  onCheckedChange={(checked) =>
                    void editor.updateMany(
                      keys,
                      { existing: checked },
                      checked ? 'Mark existing' : 'Mark new',
                    )
                  }
                  label="Existing (E)"
                  description="Existing items are left out of purchase totals by default."
                />
              ) : null}
            </div>
          </InspectorSection>
        ) : null}
      </div>

      {readOnly ? null : (
        <div className="flex items-center gap-2 border-t border-line px-4 py-3">
          <Button
            variant={unverified > 0 ? 'primary' : 'secondary'}
            className="flex-1"
            disabled={unverified === 0}
            leftIcon={<CheckCircle2 />}
            onClick={() => actions.verifySelection()}
          >
            {unverified > 0 ? `Verify ${formatInteger(unverified)}` : 'All verified'}
          </Button>
          <Button
            variant="secondary"
            leftIcon={<Trash2 />}
            onClick={() => void editor.remove(keys)}
          >
            Delete
          </Button>
        </div>
      )}
    </div>
  );
}
