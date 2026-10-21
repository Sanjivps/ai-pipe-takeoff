/**
 * Settings for vertical pipe and couplings (see `api/typesRisers.ts`).
 *
 * - `VerticalPipeSettings`: the floor elevations the takeoff measures risers with. The
 *   elevations printed on the drawings (riser diagrams, sections) are listed read-only;
 *   rows entered here win over them; a typical floor-to-floor height fills levels neither
 *   gives. Every riser that still cannot be measured is listed with the reason.
 * - `CouplingSettings`: couplings on / off and the rule per material (words to look for in
 *   the material, stick length, one per stick, plus one per fitting end).
 */
import { Plus, Trash2 } from 'lucide-react';

import type { CouplingRule, LevelSetting } from '@/api/types';
import { DEFAULT_COUPLING_RULES } from '@/api/typesRisers';
import { Button, Field, IconButton, Input, NumberInput, Switch } from '@/components/ui';
import { useRiserReport } from '@/features/risers/api';

function formatElevation(ft: number): string {
  const sign = ft < 0 ? '-' : '';
  const total = Math.round(Math.abs(ft) * 12);
  return `${sign}${Math.floor(total / 12)}'-${total % 12}"`;
}

export function VerticalPipeSettings({
  projectId,
  levels,
  typicalHeight,
  readOnly,
  onLevels,
  onTypicalHeight,
}: {
  projectId: string;
  levels: LevelSetting[];
  typicalHeight: number | null;
  readOnly: boolean;
  onLevels: (levels: LevelSetting[]) => void;
  onTypicalHeight: (ft: number | null) => void;
}) {
  const report = useRiserReport(projectId);
  const printed = (report.data?.levels ?? []).filter((l) => l.source === 'drawing');
  const unmeasured = (report.data?.runs ?? []).filter((r) => r.vertical_ft == null);
  const counted = (report.data?.runs ?? []).filter((r) => r.counted);
  return (
    <div className="flex flex-col gap-5 px-4 py-4">
      <div>
        <p className="text-sm font-medium text-ink">Read on the drawings</p>
        {printed.length === 0 ? (
          <p className="mt-1 text-sm text-ink-muted">
            No floor elevations were found on the drawings. Enter them below to count vertical pipe.
          </p>
        ) : (
          <ul
            className="mt-1 flex flex-col gap-0.5 text-sm text-ink-muted"
            aria-label="Elevations read on the drawings"
          >
            {printed.map((l) => (
              <li key={l.name} className="flex gap-2">
                <span className="w-28 font-medium text-ink">{l.name}</span>
                <span className="num">{formatElevation(l.elevation_ft)}</span>
                {l.sheet ? <span className="text-ink-subtle">({l.sheet})</span> : null}
              </li>
            ))}
          </ul>
        )}
        {report.data ? (
          <p className="mt-2 text-xs text-ink-subtle">
            {counted.length} riser{counted.length === 1 ? '' : 's'} counted,{' '}
            {report.data.total_vertical_ft.toLocaleString(undefined, { maximumFractionDigits: 1 })}{' '}
            LF of vertical pipe.
          </p>
        ) : null}
      </div>

      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium text-ink">
          Floor elevations entered here (they win over the drawings)
        </p>
        {levels.length === 0 ? (
          <p className="text-sm text-ink-muted">None.</p>
        ) : (
          <div className="flex flex-col gap-2">
            {levels.map((lv, i) => (
              <div key={i} className="flex items-end gap-2">
                <Field label="Level" hideLabel={i > 0} disabled={readOnly} className="w-44">
                  <Input
                    size="sm"
                    value={lv.name}
                    maxLength={40}
                    placeholder="LEVEL 2"
                    onChange={(e) =>
                      onLevels(
                        levels.map((x, k) =>
                          k === i ? { ...x, name: e.target.value.toUpperCase() } : x,
                        ),
                      )
                    }
                  />
                </Field>
                <Field label="Elevation" hideLabel={i > 0} disabled={readOnly} className="w-36">
                  <NumberInput
                    size="sm"
                    value={lv.elevation_ft}
                    allowEmpty={false}
                    min={-1000}
                    max={10000}
                    precision={2}
                    suffix="ft"
                    onChange={(v) =>
                      onLevels(levels.map((x, k) => (k === i ? { ...x, elevation_ft: v ?? 0 } : x)))
                    }
                  />
                </Field>
                {readOnly ? null : (
                  <IconButton
                    label={`Remove ${lv.name || 'level'}`}
                    icon={<Trash2 />}
                    size="sm"
                    variant="ghost"
                    onClick={() => onLevels(levels.filter((_, k) => k !== i))}
                  />
                )}
              </div>
            ))}
          </div>
        )}
        {readOnly ? null : (
          <div>
            <Button
              size="sm"
              variant="secondary"
              leftIcon={<Plus />}
              onClick={() =>
                onLevels([
                  ...levels,
                  {
                    name: levels.length === 0 ? 'LEVEL 1' : `LEVEL ${levels.length + 1}`,
                    elevation_ft: 0,
                  },
                ])
              }
            >
              Add level
            </Button>
          </div>
        )}
      </div>

      <Field
        label="Typical floor-to-floor height"
        hint="Used for numbered levels (and the roof) that have no elevation above. Leave empty to count only measured floors."
        disabled={readOnly}
      >
        <div className="w-36">
          <NumberInput
            value={typicalHeight}
            onChange={onTypicalHeight}
            min={0}
            max={100}
            precision={2}
            suffix="ft"
          />
        </div>
      </Field>

      {unmeasured.length > 0 ? (
        <div className="rounded-md border border-warning/30 bg-warning-subtle px-3 py-2 text-sm text-warning-fg">
          <p className="font-medium">
            {unmeasured.length} riser{unmeasured.length === 1 ? ' is' : 's are'} not counted yet
          </p>
          <ul className="mt-1 list-disc pl-4 text-xs">
            {(report.data?.warnings ?? []).slice(0, 8).map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

export function CouplingSettings({
  enabled,
  rules,
  readOnly,
  onEnabled,
  onRules,
}: {
  enabled: boolean;
  rules: CouplingRule[];
  readOnly: boolean;
  onEnabled: (on: boolean) => void;
  onRules: (rules: CouplingRule[]) => void;
}) {
  const shown = rules.length > 0 ? rules : DEFAULT_COUPLING_RULES;
  const edit = (i: number, patch: Partial<CouplingRule>) =>
    onRules(shown.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  return (
    <div className="flex flex-col gap-4 px-4 py-4">
      <Switch
        checked={enabled}
        onCheckedChange={onEnabled}
        disabled={readOnly}
        label="Count couplings"
        description="Per material: one coupling per stick (pipe length ÷ stick length, no waste), plus one per fitting end where the rule says so (no-hub cast iron bands). Each coupling line shows how it was worked out."
      />
      {enabled ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm" aria-label="Coupling rules">
            <thead>
              <tr className="text-left text-xs text-ink-subtle">
                <th className="py-1 pr-2 font-medium">Rule</th>
                <th className="py-1 pr-2 font-medium">Material contains</th>
                <th className="py-1 pr-2 font-medium">Stick</th>
                <th className="py-1 pr-2 font-medium">Per fitting end</th>
                <th className="py-1 font-medium">On</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr key={i} className="border-t border-line align-middle">
                  <td className="py-1.5 pr-2 font-medium text-ink">{r.name}</td>
                  <td className="py-1.5 pr-2">
                    <Input
                      size="sm"
                      aria-label={`${r.name}: words in the material`}
                      disabled={readOnly}
                      value={r.match.join(', ')}
                      onChange={(e) =>
                        edit(i, {
                          match: e.target.value
                            .split(',')
                            .map((w) => w.trimStart().toUpperCase())
                            .slice(0, 20),
                        })
                      }
                      onBlur={() =>
                        edit(i, { match: r.match.map((w) => w.trim()).filter(Boolean) })
                      }
                    />
                  </td>
                  <td className="w-28 py-1.5 pr-2">
                    <NumberInput
                      size="sm"
                      aria-label={`${r.name}: stick length`}
                      disabled={readOnly}
                      value={r.stick_length_ft ?? null}
                      min={0.5}
                      max={100}
                      precision={1}
                      suffix="ft"
                      placeholder="material"
                      onChange={(v) => edit(i, { stick_length_ft: v })}
                    />
                  </td>
                  <td className="py-1.5 pr-2">
                    <Switch
                      size="sm"
                      aria-label={`${r.name}: one per fitting end`}
                      checked={Boolean(r.per_fitting_end)}
                      disabled={readOnly}
                      onCheckedChange={(v) => edit(i, { per_fitting_end: v })}
                    />
                  </td>
                  <td className="py-1.5">
                    <Switch
                      size="sm"
                      aria-label={`${r.name}: on`}
                      checked={r.enabled !== false}
                      disabled={readOnly}
                      onCheckedChange={(v) => edit(i, { enabled: v })}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-ink-subtle">
            An empty stick length uses the material’s own stick length from the material rules. A
            material no rule matches gets no couplings.
          </p>
        </div>
      ) : null}
    </div>
  );
}
