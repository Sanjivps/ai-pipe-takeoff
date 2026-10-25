/**
 * Inspector sections for in-line components and riser marks.
 *
 * - `ComponentTagField`: the plan tag of a valve / specialty ('BV-1').
 * - `RiserFields`: what the riser adds to the takeoff (vertical LF floor to floor, with the
 *   basis or what is missing), its tag, note and direction, the plan's level, and the
 *   estimator's overrides (lowest / highest level, or a length entered outright).
 */
import { useEffect, useId, useState } from 'react';

import type { FittingOut, RiserInfo } from '@/api/types';
import { Field, Input, NumberInput, Select } from '@/components/ui';
import { PROBLEM_TEXT, runForMark, useRiserReport } from '@/features/risers/api';

import { Facts } from '../inspector/Facts';
import { InspectorSection } from '../inspector/InspectorSection';
import { formatLengthFtIn } from '../lib/measure';
import { useViewerServices } from '../state/context';
import { DropFields } from './DropFields';
import { verticalText } from './riserText';

const NONE = '__none';

function useTagEditor(fitting: FittingOut) {
  const { editor } = useViewerServices();
  const [tag, setTag] = useState(fitting.tag ?? '');
  useEffect(() => setTag(fitting.tag ?? ''), [fitting.id, fitting.tag]);
  const commit = () => {
    const next = tag.trim().toUpperCase() || null;
    if (next !== (fitting.tag ?? null))
      void editor.updateItem('fitting', fitting.id, { tag: next }, 'Change tag');
  };
  const reset = () => setTag(fitting.tag ?? '');
  return { tag, setTag, commit, reset };
}

function TagInput({
  fitting,
  id,
  placeholder,
}: {
  fitting: FittingOut;
  id: string;
  placeholder: string;
}) {
  const { tag, setTag, commit, reset } = useTagEditor(fitting);
  return (
    <Input
      id={id}
      size="sm"
      value={tag}
      maxLength={24}
      placeholder={placeholder}
      onChange={(e) => setTag(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          commit();
          (e.target as HTMLInputElement).blur();
        }
        if (e.key === 'Escape') {
          reset();
          (e.target as HTMLInputElement).blur();
        }
      }}
    />
  );
}

export function ComponentTagField({ fitting }: { fitting: FittingOut }) {
  const { readOnly = false } = useViewerServices();
  const id = useId();
  if (readOnly) {
    return (
      <InspectorSection title="Tag">
        <Facts facts={[{ label: 'Tag', value: fitting.tag ?? '—' }]} />
      </InspectorSection>
    );
  }
  return (
    <InspectorSection title="Tag">
      <Field label="Tag" id={id} hint="As written on the plan, e.g. BV-1." hideLabel>
        <TagInput fitting={fitting} id={id} placeholder="No tag" />
      </Field>
    </InspectorSection>
  );
}

const DIRECTIONS = [
  { value: NONE, label: 'Not stated' },
  { value: 'up', label: 'Up' },
  { value: 'down', label: 'Down' },
  { value: 'both', label: 'Up and down' },
];

export function RiserFields({ fitting }: { fitting: FittingOut }) {
  if (fitting.riser?.kind === 'drop') return <DropFields fitting={fitting} />;
  return <PlanRiserFields fitting={fitting} />;
}

function PlanRiserFields({ fitting }: { fitting: FittingOut }) {
  const { editor, readOnly = false, projectId } = useViewerServices();
  const report = useRiserReport(projectId);
  const run = runForMark(report.data, fitting.id);
  const info: RiserInfo = fitting.riser ?? {};
  const levelNames = (report.data?.levels ?? []).map((l) => l.name);
  const levelOptions = [
    { value: NONE, label: 'Not set' },
    ...Array.from(new Set([...levelNames, ...(info.level ? [info.level] : [])])).map((n) => ({
      value: n,
      label: n,
    })),
  ];
  const ids = {
    tag: useId(),
    dir: useId(),
    level: useId(),
    bottom: useId(),
    top: useId(),
    len: useId(),
  };
  const save = (patch: Partial<RiserInfo>, label: string) =>
    void editor.updateItem('fitting', fitting.id, { riser: { ...info, ...patch } }, label);

  return (
    <InspectorSection title="Riser">
      <div className="flex flex-col gap-4">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt className="text-ink-subtle">Vertical pipe</dt>
          <dd
            className={`text-right font-medium ${run?.vertical_ft != null ? 'text-ink' : 'text-warning-fg'}`}
          >
            {report.isLoading ? '…' : verticalText(run)}
          </dd>
          {run?.bottom_level && run.top_level ? (
            <>
              <dt className="text-ink-subtle">Floors</dt>
              <dd className="text-right text-ink">
                {run.bottom_level} → {run.top_level}
              </dd>
            </>
          ) : null}
          {info.note ? (
            <>
              <dt className="text-ink-subtle">Note</dt>
              <dd className="text-right text-ink">{info.note}</dd>
            </>
          ) : null}
          <dt className="text-ink-subtle">On this level</dt>
          <dd className="text-right text-ink">
            {info.kind === 'pass' ? 'Passes through' : 'Turns vertical'}
          </dd>
        </dl>
        {run?.vertical_ft != null && run.basis ? (
          <p className="text-xs text-ink-muted">{run.basis}.</p>
        ) : run?.problem ? (
          <p className="text-xs text-warning-fg">{PROBLEM_TEXT[run.problem] ?? run.problem}</p>
        ) : null}
        {readOnly ? (
          <Facts
            facts={[
              { label: 'Riser tag', value: fitting.tag ?? '—' },
              {
                label: 'Direction',
                value: DIRECTIONS.find((d) => d.value === (info.direction ?? NONE))?.label,
              },
              { label: 'Level of this plan', value: info.level ?? 'Not set' },
              { label: 'From level', value: info.bottom_level ?? 'Automatic' },
              { label: 'To level', value: info.top_level ?? 'Automatic' },
              info.length_ft != null
                ? {
                    label: 'Vertical length',
                    value: formatLengthFtIn(info.length_ft),
                    numeric: true,
                  }
                : null,
            ]}
          />
        ) : (
          <>
            <Field
              label="Riser tag"
              id={ids.tag}
              hint="Ties the same riser together on every level."
            >
              <TagInput fitting={fitting} id={ids.tag} placeholder="e.g. WS-1" />
            </Field>
            <Field label="Direction" id={ids.dir}>
              <Select
                id={ids.dir}
                size="sm"
                value={info.direction ?? NONE}
                options={DIRECTIONS}
                onValueChange={(v) =>
                  save(
                    { direction: v === NONE ? null : (v as RiserInfo['direction']) },
                    'Change riser direction',
                  )
                }
              />
            </Field>
            <Field label="Level of this plan" id={ids.level}>
              <Select
                id={ids.level}
                size="sm"
                value={info.level ?? NONE}
                options={levelOptions}
                onValueChange={(v) => save({ level: v === NONE ? null : v }, 'Change riser level')}
              />
            </Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="From level" id={ids.bottom}>
                <Select
                  id={ids.bottom}
                  size="sm"
                  value={info.bottom_level ?? NONE}
                  options={[{ value: NONE, label: 'Automatic' }, ...levelOptions.slice(1)]}
                  onValueChange={(v) =>
                    save({ bottom_level: v === NONE ? null : v }, 'Change riser levels')
                  }
                />
              </Field>
              <Field label="To level" id={ids.top}>
                <Select
                  id={ids.top}
                  size="sm"
                  value={info.top_level ?? NONE}
                  options={[{ value: NONE, label: 'Automatic' }, ...levelOptions.slice(1)]}
                  onValueChange={(v) =>
                    save({ top_level: v === NONE ? null : v }, 'Change riser levels')
                  }
                />
              </Field>
            </div>
            <Field
              label="Vertical length"
              id={ids.len}
              hint="Leave empty to measure it floor to floor."
            >
              <NumberInput
                id={ids.len}
                size="sm"
                value={info.length_ft ?? null}
                min={0}
                max={2000}
                suffix="ft"
                onChange={(v) => save({ length_ft: v }, 'Set riser length')}
              />
            </Field>
          </>
        )}
      </div>
    </InspectorSection>
  );
}
