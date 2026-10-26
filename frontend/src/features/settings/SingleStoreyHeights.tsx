/**
 * Heights for vertical pipe on a single-storey job (`ProjectSettings.vertical_heights`, backend
 * `app.takeoff.vertical_drops`): the overhead piping elevation, the roof deck, the depth below
 * the slab, the vent's extension above the roof, the rough-in heights of each fixture type and
 * the rim of each receptor (where a condensate or indirect drain dropped down a wall ends).
 * Empty fields use the defaults shown as placeholders, and every piece that uses one says
 * "height assumed" in the takeoff until it is entered here.
 */
import type { RoughIn, VerticalHeights } from '@/api/types';
import { ROUGH_IN_DEFAULTS, VERTICAL_DEFAULTS } from '@/api/typesRisers';
import { Field, NumberInput } from '@/components/ui';

type HeightKey = Exclude<keyof VerticalHeights, 'rough_in'>;

const FIELDS: { key: HeightKey; label: string; hint: string }[] = [
  {
    key: 'piping_elevation_ft',
    label: 'Overhead piping',
    hint: 'Mains and vent header, above the floor',
  },
  { key: 'roof_deck_ft', label: 'Roof deck', hint: 'Above the floor' },
  { key: 'below_slab_ft', label: 'Below the slab', hint: 'Drainage depth at the stack bases' },
  { key: 'vtr_above_roof_ft', label: 'Vent above the roof', hint: 'Vent through roof extension' },
  { key: 'drop_end_ft', label: 'Drop to no fixture', hint: 'A drop ending at nothing readable' },
];

export function SingleStoreyHeights({
  value,
  readOnly,
  onChange,
}: {
  value: VerticalHeights | null;
  readOnly: boolean;
  onChange: (next: VerticalHeights) => void;
}) {
  const v: VerticalHeights = value ?? {};
  const rough = new Map((v.rough_in ?? []).map((r) => [r.fixture_type, r]));
  const setRough = (type: string, patch: Partial<RoughIn>) => {
    const row = { fixture_type: type, ...rough.get(type), ...patch };
    const others = (v.rough_in ?? []).filter((r) => r.fixture_type !== type);
    const keep = row.supply_ft != null || row.drain_ft != null || row.rim_ft != null;
    onChange({ ...v, rough_in: keep ? [...others, row] : others });
  };
  return (
    <div className="flex flex-col gap-3 p-4">
      <div>
        <p className="text-sm font-semibold text-ink">Single-storey heights</p>
        <p className="text-xs text-ink-subtle">
          On a one-storey job the vertical pipe is read from the riser diagrams, which are not to
          scale: its length comes from these heights (feet above the floor). Empty fields use the
          defaults shown, and the takeoff marks those pieces “height assumed”.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint} disabled={readOnly}>
            <NumberInput
              size="sm"
              value={v[f.key] ?? null}
              min={0}
              max={200}
              precision={2}
              suffix="ft"
              placeholder={String(VERTICAL_DEFAULTS[f.key as keyof typeof VERTICAL_DEFAULTS])}
              onChange={(x) => onChange({ ...v, [f.key]: x })}
            />
          </Field>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="text-sm" aria-label="Rough-in heights">
          <thead>
            <tr className="text-left text-xs text-ink-subtle">
              <th className="py-1 font-medium">Fixture</th>
              <th className="py-1 font-medium">Water connection</th>
              <th className="py-1 font-medium">Drain</th>
              <th
                className="py-1 font-medium"
                title="Where a condensate or indirect drain ends above it"
              >
                Receptor rim
              </th>
            </tr>
          </thead>
          <tbody>
            {ROUGH_IN_DEFAULTS.map((d) => {
              const row = rough.get(d.fixture_type);
              return (
                <tr key={d.fixture_type}>
                  <td className="py-1 pr-2 text-ink">{d.name}</td>
                  <td className="py-1 pr-2">
                    <NumberInput
                      size="sm"
                      aria-label={`${d.name} water connection`}
                      disabled={readOnly}
                      value={row?.supply_ft ?? null}
                      min={0}
                      max={60}
                      precision={2}
                      suffix="ft"
                      placeholder={d.supply == null ? '—' : String(d.supply)}
                      onChange={(x) => setRough(d.fixture_type, { supply_ft: x })}
                    />
                  </td>
                  <td className="py-1 pr-2">
                    <NumberInput
                      size="sm"
                      aria-label={`${d.name} drain`}
                      disabled={readOnly}
                      value={row?.drain_ft ?? null}
                      min={-30}
                      max={60}
                      precision={2}
                      suffix="ft"
                      placeholder={d.drain == null ? 'floor' : String(d.drain)}
                      onChange={(x) => setRough(d.fixture_type, { drain_ft: x })}
                    />
                  </td>
                  <td className="py-1">
                    {d.rim == null ? null : (
                      <NumberInput
                        size="sm"
                        aria-label={`${d.name} receptor rim`}
                        disabled={readOnly}
                        value={row?.rim_ft ?? null}
                        min={0}
                        max={60}
                        precision={2}
                        suffix="ft"
                        placeholder={String(d.rim)}
                        onChange={(x) => setRough(d.fixture_type, { rim_ft: x })}
                      />
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
