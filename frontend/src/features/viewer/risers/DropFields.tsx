/**
 * Inspector section for one vertical piece of a single-storey riser diagram, or of a note on a
 * plan (a riser mark of kind `drop`, backend `app.pipeline.iso_risers`): what it runs between and the length the
 * estimator may enter outright. Its length is worked out from the job's heights (Settings,
 * Vertical pipe), AFF notes and the rough-in table, never from the drawn length.
 */
import { useId } from 'react';

import type { FittingOut, RiserInfo } from '@/api/types';
import { Field, NumberInput } from '@/components/ui';

import { Facts } from '../inspector/Facts';
import { InspectorSection } from '../inspector/InspectorSection';
import { formatLengthFtIn } from '../lib/measure';
import { useViewerServices } from '../state/context';
import { anchorText } from './riserText';

export function DropFields({ fitting }: { fitting: FittingOut }) {
  const { editor, readOnly = false } = useViewerServices();
  const info: RiserInfo = fitting.riser ?? {};
  // Drawn on a riser diagram (it has a span there), or read from a keyed / DOWN WALL note.
  const onDiagram = (info.span?.length ?? 0) > 0;
  const id = useId();
  const save = (patch: Partial<RiserInfo>, label: string) =>
    void editor.updateItem('fitting', fitting.id, { riser: { ...info, ...patch } }, label);
  return (
    <InspectorSection title="Vertical pipe">
      <div className="flex flex-col gap-3">
        <Facts
          facts={[
            { label: 'From', value: anchorText(info.top) },
            { label: 'To', value: anchorText(info.bottom) },
            info.vtr ? { label: 'Vent through roof', value: `${info.vtr}"` } : null,
            info.note ? { label: 'Note', value: info.note } : null,
            readOnly && info.length_ft != null
              ? { label: 'Vertical length', value: formatLengthFtIn(info.length_ft), numeric: true }
              : null,
          ]}
        />
        <p className="text-xs text-ink-muted">
          {onDiagram
            ? 'Read on a not-to-scale riser diagram: its length comes from the job’s heights in Settings (Vertical pipe), never from the drawing.'
            : 'Read from a note on the plan: its length comes from the job’s heights in Settings (Vertical pipe) and the fixtures the note names.'}
        </p>
        {readOnly ? null : (
          <Field label="Vertical length" id={id} hint="Leave empty to use the job’s heights.">
            <NumberInput
              id={id}
              size="sm"
              value={info.length_ft ?? null}
              min={0}
              max={2000}
              suffix="ft"
              onChange={(v) => save({ length_ft: v }, 'Set vertical length')}
            />
          </Field>
        )}
      </div>
    </InspectorSection>
  );
}
