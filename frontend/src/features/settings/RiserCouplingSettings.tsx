/**
 * Settings for vertical pipe and couplings (see `api/typesRisers.ts`).
 *
 * - `VerticalPipeSettings`: the floor elevations the takeoff measures risers with. The
 *   elevations printed on the drawings (riser diagrams, sections) are listed read-only;
 *   rows entered here win over them; a typical floor-to-floor height fills levels neither
 *   gives. Every riser that still cannot be measured is listed with the reason.
 * - `CouplingSettings`: couplings on / off and the rule per material (words to look for in
 *   the material, stick length, one per stick, plus one per fitting end).
 * - `HangerSettings`: hanger spacing per material and size (code maxima by default), or one
 *   spacing for all pipe; hangers on pipe below the slab on / off.
 */
import { Plus, Trash2, X } from 'lucide-react';
import { useRef, useState, type KeyboardEvent } from 'react';

import type { CouplingRule, HangerRule, LevelSetting, RiserReport } from '@/api/types';
import { DEFAULT_COUPLING_RULES, DEFAULT_HANGER_RULES } from '@/api/typesRisers';
import { Button, Callout, Field, IconButton, Input, NumberInput, Switch } from '@/components/ui';
import { useRiserReport } from '@/features/risers/api';
import { cn } from '@/lib/cn';
import { formatNumber, pluralize } from '@/lib/format';
import { displayTitle } from '@/lib/sheetLabel';

function formatElevation(ft: number): string {
  const sign = ft < 0 ? '-' : '';
  const total = Math.round(Math.abs(ft) * 12);
  return `${sign}${Math.floor(total / 12)}'-${total % 12}"`;
}

/** The vertical pipe the takeoff counts: floor-to-floor risers and, on a single-storey job, the
 * pieces read from the riser diagrams (heights below). */
function VerticalSummary({ report, counted }: { report: RiserReport; counted: number }) {
  const diagramFt = report.diagram_vertical_ft ?? 0;
  const risers = `${pluralize(counted, 'riser')} counted floor to floor, ${formatNumber(
    report.total_vertical_ft,
    { digits: 1 },
  )} LF`;
  if (diagramFt <= 0) {
    return (
      <p className="num mt-3 text-xs text-ink-subtle">
        {pluralize(counted, 'riser')} counted,{' '}
        {formatNumber(report.total_vertical_ft, { digits: 1 })} LF of vertical pipe.
      </p>
    );
  }
  return (
    <p className="num mt-3 text-xs text-ink-subtle">
      {formatNumber(diagramFt, { digits: 1 })} LF of vertical pipe from the riser diagrams (
      {pluralize(report.diagram_pieces ?? 0, 'piece')}
      {report.diagram_heights_assumed ? ', some on assumed heights: enter them below' : ''})
      {counted > 0 ? `; ${risers}` : ''}.
    </p>
  );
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
    <div className="flex flex-col divide-y divide-line">
      <div className="p-4">
        <p className="text-sm font-semibold text-ink">Read on the drawings</p>
        {printed.length === 0 ? (
          <p className="mt-1 text-sm text-ink-muted">
            {(report.data?.diagram_vertical_ft ?? 0) > 0
              ? // a one-storey job: its vertical pipe comes from the riser diagrams, and floor
                // elevations entered here would count it floor to floor instead
                'No floor elevations were found on the drawings, so the job is taken as one storey: its vertical pipe is read from the riser diagrams.'
              : 'No floor elevations were found on the drawings. Enter them below to count vertical pipe.'}
          </p>
        ) : (
          <ul
            className="mt-1 flex flex-col gap-0.5 text-sm text-ink-muted"
            aria-label="Elevations read on the drawings"
          >
            {printed.map((l) => (
              <li key={l.name} className="grid grid-cols-[8rem_5rem_1fr] gap-2">
                <span className="font-medium text-ink" title={l.name}>
                  {displayTitle(l.name)}
                </span>
                <span className="text-right">{formatElevation(l.elevation_ft)}</span>
                {l.sheet ? <span className="text-ink-subtle">on {l.sheet}</span> : <span />}
              </li>
            ))}
          </ul>
        )}
        {report.data ? <VerticalSummary report={report.data} counted={counted.length} /> : null}
      </div>

      <div className="flex flex-col gap-2 p-4">
        <div>
          <p className="text-sm font-semibold text-ink">Floor elevations</p>
          <p className="text-xs text-ink-subtle">These override the elevations on the drawings.</p>
        </div>
        {levels.length === 0 ? (
          <p className="text-sm text-ink-muted">None entered.</p>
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
        hint="Used for numbered levels (and the roof) with no elevation above. Leave empty to count only floors with an elevation."
        disabled={readOnly}
        className="p-4"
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
        <div className="p-4">
          <Callout
            tone="warning"
            title={`${pluralize(unmeasured.length, 'riser isn’t', 'risers aren’t')} counted yet`}
          >
            <ul className="mt-1 flex list-disc flex-col gap-0.5 pl-4 text-xs">
              {(report.data?.warnings ?? []).slice(0, 8).map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Callout>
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
    <div className="flex flex-col">
      <div className="p-4">
        <Switch
          checked={enabled}
          onCheckedChange={onEnabled}
          disabled={readOnly}
          label="Count couplings"
          description="One coupling per stick of pipe (length ÷ stick length, before waste), plus one per fitting end where the rule says so, such as no-hub bands."
        />
      </div>
      {enabled ? (
        <div className="overflow-x-auto border-t border-line duration-base animate-in fade-in-0">
          <table className="w-full text-sm" aria-label="Coupling rules">
            <thead>
              <tr className="whitespace-nowrap bg-subtle text-left text-xs text-ink-muted">
                <th className="h-8 px-4 font-medium">Rule</th>
                <th className="h-8 px-2 font-medium">Material contains</th>
                <th className="h-8 px-2 font-medium">Stick length</th>
                <th className="h-8 px-2 font-medium">Per fitting end</th>
                <th className="h-8 px-4 font-medium">On</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr
                  key={i}
                  className="border-t border-line align-top [&:hover>td]:bg-subtle [&>td]:transition-colors [&>td]:duration-fast"
                >
                  <td className="whitespace-nowrap px-4 pb-2 pt-3 font-medium leading-5 text-ink">
                    {r.name}
                  </td>
                  <td className="min-w-72 px-2 py-2">
                    <KeywordsInput
                      label={`${r.name}: words in the material`}
                      words={r.match}
                      disabled={readOnly}
                      onChange={(match) => edit(i, { match })}
                    />
                  </td>
                  <td className="w-32 px-2 py-2">
                    <NumberInput
                      size="sm"
                      aria-label={`${r.name}: stick length`}
                      disabled={readOnly}
                      value={r.stick_length_ft ?? null}
                      min={0.5}
                      max={100}
                      precision={1}
                      suffix="ft"
                      placeholder="—"
                      onChange={(v) => edit(i, { stick_length_ft: v })}
                    />
                  </td>
                  <td className="px-2 py-2">
                    <div className="flex h-7 items-center">
                      <Switch
                        size="sm"
                        aria-label={`${r.name}: one per fitting end`}
                        checked={Boolean(r.per_fitting_end)}
                        disabled={readOnly}
                        onCheckedChange={(v) => edit(i, { per_fitting_end: v })}
                      />
                    </div>
                  </td>
                  <td className="px-4 py-2">
                    <div className="flex h-7 items-center">
                      <Switch
                        size="sm"
                        aria-label={`${r.name}: on`}
                        checked={r.enabled !== false}
                        disabled={readOnly}
                        onCheckedChange={(v) => edit(i, { enabled: v })}
                      />
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="border-t border-line px-4 py-3 text-xs text-ink-subtle">
            A rule applies to materials containing any of its words. An empty stick length (—) uses
            the stick length from Materials. A material that no rule matches gets no couplings.
          </p>
        </div>
      ) : null}
    </div>
  );
}

const sizeText = (inches: number) => {
  const whole = Math.floor(inches);
  const frac = inches - whole;
  const eighths = Math.round(frac * 8);
  const part =
    eighths === 0
      ? ''
      : eighths % 2 === 0
        ? eighths % 4 === 0
          ? '1/2'
          : `${eighths / 2}/4`
        : `${eighths}/8`;
  return whole && part ? `${whole}-${part}"` : whole ? `${whole}"` : `${part}"`;
};

/** "All sizes", "Up to 1-1/4"", "Over 1-1/4"", "1" to 2"". */
function sizeRange(r: HangerRule): string {
  const lo = r.min_size_in ?? 0;
  const hi = r.max_size_in ?? 99;
  if (lo <= 0 && hi >= 99) return 'All sizes';
  if (lo <= 0) return `Up to ${sizeText(hi)}`;
  if (hi >= 99) return `Over ${sizeText(lo)}`;
  return `${sizeText(lo)} to ${sizeText(hi)}`;
}

export function HangerSettings({
  rules,
  belowSlab,
  fallbackFt,
  readOnly,
  onRules,
  onBelowSlab,
}: {
  /** null / undefined = the defaults; [] = one spacing for all pipe. */
  rules: HangerRule[] | null | undefined;
  belowSlab: boolean;
  /** The project's single spacing (Takeoff defaults): pipe no rule covers. */
  fallbackFt: number;
  readOnly: boolean;
  onRules: (rules: HangerRule[] | null) => void;
  onBelowSlab: (on: boolean) => void;
}) {
  const perMaterial = rules == null || rules.length > 0;
  const shown = rules == null || rules.length === 0 ? DEFAULT_HANGER_RULES : rules;
  const edit = (i: number, patch: Partial<HangerRule>) =>
    onRules(shown.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  const fallback = fallbackFt > 0 ? `${formatNumber(fallbackFt)} ft` : 'none (hangers off)';
  return (
    <div className="flex flex-col">
      <div className="flex flex-col gap-4 p-4">
        <Switch
          checked={perMaterial}
          onCheckedChange={(on) => onRules(on ? null : [])}
          disabled={readOnly}
          label="Space hangers per material"
          description={`Code maximum spacing per material and size (International Plumbing Code, Table 308.5) unless you change it. Off: every pipe at the hanger spacing in Takeoff defaults (${fallback}).`}
        />
        <Switch
          checked={belowSlab}
          onCheckedChange={onBelowSlab}
          disabled={readOnly}
          label="Hang pipe below the slab"
          description="Off: pipe below the floor is bedded and gets no hangers: runs drawn in the legend’s below-floor line type, pipe on a plan titled below grade or underground, and sanitary and storm on the lowest floor’s plan."
        />
      </div>
      {perMaterial ? (
        <div className="overflow-x-auto border-t border-line duration-base animate-in fade-in-0">
          <table className="w-full text-sm" aria-label="Hanger spacing rules">
            <thead>
              <tr className="whitespace-nowrap bg-subtle text-left text-xs text-ink-muted">
                <th className="h-8 px-4 font-medium">Rule</th>
                <th className="h-8 px-2 font-medium">Material contains</th>
                <th className="h-8 px-2 font-medium">Sizes</th>
                <th className="h-8 px-2 font-medium">Spacing</th>
                <th className="h-8 px-4 font-medium">On</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr
                  key={i}
                  className="border-t border-line align-top [&:hover>td]:bg-subtle [&>td]:transition-colors [&>td]:duration-fast"
                >
                  <td className="whitespace-nowrap px-4 pb-2 pt-3 font-medium leading-5 text-ink">
                    {r.name}
                  </td>
                  <td className="min-w-64 px-2 py-2">
                    <KeywordsInput
                      label={`${r.name}: words in the material`}
                      words={r.match}
                      disabled={readOnly}
                      onChange={(match) => edit(i, { match })}
                    />
                  </td>
                  <td className="whitespace-nowrap px-2 pb-2 pt-3 leading-5 text-ink-muted">
                    {sizeRange(r)}
                  </td>
                  <td className="w-32 px-2 py-2">
                    <NumberInput
                      size="sm"
                      aria-label={`${r.name}: spacing`}
                      disabled={readOnly}
                      value={r.spacing_ft}
                      min={0.5}
                      max={100}
                      precision={2}
                      suffix="ft"
                      allowEmpty={false}
                      onChange={(v) => edit(i, { spacing_ft: v ?? r.spacing_ft })}
                    />
                  </td>
                  <td className="px-4 py-2">
                    <div className="flex h-7 items-center">
                      <Switch
                        size="sm"
                        aria-label={`${r.name}: on`}
                        checked={r.enabled !== false}
                        disabled={readOnly}
                        onCheckedChange={(v) => edit(i, { enabled: v })}
                      />
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="border-t border-line px-4 py-3 text-xs text-ink-subtle">
            The first rule whose words are in the pipe’s material and whose sizes hold its size sets
            the spacing: one hanger per that many feet of pipe, rounded up, before waste. A material
            no rule matches uses the hanger spacing in Takeoff defaults ({fallback}).
          </p>
        </div>
      ) : null}
    </div>
  );
}

/**
 * Material codes the drawings' readers write (CU_L, CI_NOHUB), kept in a rule so it matches
 * them, but not shown: an estimator reads and edits the plain words.
 */
const isMaterialCode = (word: string) => /^[A-Z]+_[A-Z0-9_]*$/.test(word);

/** Material abbreviations kept in capitals when a keyword is shown. */
const KEEP_UPPER = new Set([
  'PVC',
  'CPVC',
  'ABS',
  'PEX',
  'DWV',
  'HDPE',
  'CI',
  'CU',
  'PP',
  'SS',
  'CISPI',
  'ACR',
  'STL',
]);

/**
 * A stored keyword in sentence case ("NO-HUB" -> "No-hub", "TYPE L" -> "Type L", "PVC" stays):
 * matching ignores case, so the capitals are only how the rule is stored.
 */
function keywordText(word: string): string {
  const text = word
    .split(/(\s+|-|\/)/)
    .map((part) => (KEEP_UPPER.has(part) || /^[A-Z]$|\d/.test(part) ? part : part.toLowerCase()))
    .join('');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Words to look for in a material, as removable chips. Enter, comma or Tab adds the word
 * being typed; Backspace in an empty field removes the last one. Stored upper-case. Material
 * codes in the rule stay in it, out of sight (`isMaterialCode`).
 */
function KeywordsInput({
  label,
  words,
  disabled,
  onChange,
}: {
  label: string;
  words: string[];
  disabled: boolean;
  onChange: (words: string[]) => void;
}) {
  const [text, setText] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const codes = words.filter(isMaterialCode);
  const shown = words.filter((w) => !isMaterialCode(w));
  const change = (next: string[]) => onChange([...next, ...codes]);
  const commit = () => {
    const next = text
      .split(',')
      .map((w) => w.trim().toUpperCase())
      .filter((w) => w && !words.includes(w));
    if (next.length > 0) change([...shown, ...next].slice(0, 20 - codes.length));
    setText('');
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if ((e.key === 'Enter' || e.key === ',') && text.trim()) {
      e.preventDefault();
      commit();
    } else if (e.key === 'Backspace' && !text && shown.length > 0) {
      change(shown.slice(0, -1));
    }
  };
  return (
    <div
      // A click on the field's empty space types into it: the input is narrow until focused
      // (then it takes a new line if the chips leave no room), so no empty line is reserved.
      onMouseDown={(e) => {
        if (disabled || e.target !== e.currentTarget) return;
        e.preventDefault();
        input.current?.focus();
      }}
      className={cn(
        // One control tall (28px, like the stick length beside it); grows only when chips wrap.
        'flex min-h-7 cursor-text flex-wrap items-center gap-1 rounded border border-line-strong bg-surface px-1.5 py-[3px] shadow-xs',
        'transition-[border-color,box-shadow] duration-fast focus-within:border-accent focus-within:ring-[3px] focus-within:ring-accent/15',
        disabled && 'cursor-default bg-subtle shadow-none',
      )}
    >
      {shown.map((w) => (
        <span
          key={w}
          className="inline-flex h-5 items-center rounded-sm bg-muted pl-1.5 text-xs font-medium text-ink-muted"
        >
          {keywordText(w)}
          {disabled ? null : (
            // A 24px target (WCAG 2.5.8) that overhangs the 20px chip; the hover fill stays 16px.
            <button
              type="button"
              aria-label={`Remove ${keywordText(w)}`}
              onClick={() => change(shown.filter((x) => x !== w))}
              className="focus-ring group/remove -mr-0.5 flex size-6 shrink-0 items-center justify-center rounded-sm text-ink-subtle hover:text-ink"
            >
              <span className="flex size-4 items-center justify-center rounded-sm group-hover/remove:bg-line">
                <X className="size-3" aria-hidden="true" />
              </span>
            </button>
          )}
        </span>
      ))}
      {disabled ? null : (
        <input
          ref={input}
          aria-label={label}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          onBlur={commit}
          placeholder={shown.length === 0 ? 'Add a word' : ''}
          className="-my-0.5 h-6 w-6 min-w-6 flex-1 bg-transparent focus:min-w-16 px-1 text-xs text-ink outline-none placeholder:text-ink-subtle"
        />
      )}
    </div>
  );
}
