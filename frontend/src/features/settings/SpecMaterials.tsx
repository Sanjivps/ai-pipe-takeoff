/**
 * Settings › "Materials from specifications": the pipe material rules read from the
 * project's specification sheets (per system, above / below grade and size range), each with
 * the sheet, CSI section and paragraph it came from. The estimator can change a rule's
 * material or stick length, turn it off, or reset it to what the specification says; each
 * change is saved right away (like the Excel template) and the takeoff follows.
 *
 * The takeoff resolves a pipe's material in this order: the estimator's own material on the
 * pipe, a material named in the pipe's label, these rules, then the Materials table.
 */
import { BookText, RotateCcw } from 'lucide-react';
import { useEffect, useState } from 'react';

import type { SpecMaterialRuleOut } from '@/features/specs/types';
import { useMaterialRules, useUpdateMaterialRule } from '@/features/specs/api';
import { sizeRangeText, sourceText } from '@/features/specs/format';
import {
  Badge,
  EmptyState,
  IconButton,
  Input,
  NumberInput,
  Skeleton,
  Switch,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
  toast,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { useVocabulary } from '@/lib/systems';

const LOCATION_LABELS = { above_grade: 'Above grade', below_grade: 'Below grade' } as const;

export function SpecMaterialsSection({
  projectId,
  readOnly,
}: {
  projectId: string;
  readOnly: boolean;
}) {
  const rules = useMaterialRules(projectId);
  const data = rules.data;
  const id = 'settings-materials-from-specifications';
  return (
    <section
      aria-labelledby={id}
      className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)] lg:gap-8"
    >
      <div>
        <h3 id={id} className="text-lg font-semibold text-ink">
          Materials from specifications
        </h3>
        <p className="mt-1 text-sm text-ink-muted">
          Read from the specification sheets in this project. A pipe’s own label (for example 4"S
          PVC) wins over these rules; these win over the Materials table. Changes are saved right
          away.
        </p>
      </div>
      <div className="min-w-0 rounded-md border border-line bg-surface">
        {rules.isPending ? (
          <div className="flex flex-col gap-2 p-4" aria-busy="true">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        ) : !data ? (
          <p className="px-4 py-3 text-sm text-ink-subtle">
            The specification rules could not be loaded.
          </p>
        ) : data.rules.length === 0 ? (
          <EmptyState
            compact
            icon={<BookText />}
            title="No specification rules"
            description={
              data.sections.length > 0
                ? `${data.sections.length} specification sections were read, but none sets a pipe material by system.`
                : 'When a set includes a specification sheet (CSI sections such as 22 13 16), its pipe materials appear here.'
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <RulesTable projectId={projectId} rules={data.rules} readOnly={readOnly} />
          </div>
        )}
        {data && data.unstructured.length > 0 ? (
          <p className="border-t border-line px-4 py-2 text-xs text-warning-fg">
            Section{data.unstructured.length === 1 ? '' : 's'} {data.unstructured.join(', ')} name
            pipe materials that could not be read as rules. Check them and set the materials in the
            Materials table.
          </p>
        ) : null}
      </div>
    </section>
  );
}

function RulesTable({
  projectId,
  rules,
  readOnly,
}: {
  projectId: string;
  rules: SpecMaterialRuleOut[];
  readOnly: boolean;
}) {
  return (
    <Table dense>
      <THead sticky={false}>
        <TR>
          <TH width={190}>System</TH>
          <TH width={130}>Sizes</TH>
          <TH>Material</TH>
          <TH numeric width={104}>
            Stick length
          </TH>
          <TH width={150}>Source</TH>
          <TH width={readOnly ? 56 : 92}>Use</TH>
        </TR>
      </THead>
      <TBody>
        {rules.map((rule) => (
          <RuleRow key={rule.key} projectId={projectId} rule={rule} readOnly={readOnly} />
        ))}
      </TBody>
    </Table>
  );
}

function RuleRow({
  projectId,
  rule,
  readOnly,
}: {
  projectId: string;
  rule: SpecMaterialRuleOut;
  readOnly: boolean;
}) {
  const vocab = useVocabulary();
  const update = useUpdateMaterialRule(projectId);
  const [material, setMaterial] = useState(rule.material);
  useEffect(() => setMaterial(rule.material), [rule.material]);
  const name = `${vocab.systemName(rule.system)}${rule.location ? `, ${LOCATION_LABELS[rule.location].toLowerCase()}` : ''}`;

  const save = (body: Parameters<typeof update.mutate>[0]['body'], done: string) =>
    update.mutate(
      { key: rule.key, body },
      {
        onSuccess: () => toast.success(done),
        onError: (e) => {
          setMaterial(rule.material);
          toast.error('Couldn’t save the rule', e instanceof Error ? e.message : undefined);
        },
      },
    );

  const commitMaterial = () => {
    const next = material.trim();
    if (!next) {
      setMaterial(rule.material);
      return;
    }
    if (next !== rule.material) save({ material: next }, 'Material rule saved');
  };

  return (
    <TR className={cn('align-top', !rule.enabled && 'text-ink-faint')}>
      <TD>
        <div className="flex flex-col gap-0.5">
          <span className="flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-0.5 w-3 shrink-0 rounded-full"
              style={{ backgroundColor: vocab.systemColor(rule.system) }}
            />
            {vocab.systemName(rule.system)}
          </span>
          {rule.location ? (
            <span className="text-xs text-ink-subtle">{LOCATION_LABELS[rule.location]}</span>
          ) : null}
        </div>
      </TD>
      <TD className="text-sm">{sizeRangeText(rule.min_size_in, rule.max_size_in)}</TD>
      <TD>
        {readOnly ? (
          <span>{rule.material}</span>
        ) : (
          <Input
            size="sm"
            aria-label={`${name} material`}
            value={material}
            maxLength={120}
            disabled={!rule.enabled || update.isPending}
            onChange={(e) => setMaterial(e.target.value)}
            onBlur={commitMaterial}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.currentTarget.blur();
              if (e.key === 'Escape') setMaterial(rule.material);
            }}
          />
        )}
        {rule.edited && rule.material !== rule.derived_material ? (
          <p className="mt-1 text-xs text-ink-subtle">Specification: {rule.derived_material}</p>
        ) : null}
      </TD>
      <TD>
        {readOnly ? (
          <span className="num">{rule.stick_length_ft} ft</span>
        ) : (
          <NumberInput
            size="sm"
            aria-label={`${name} stick length in feet`}
            value={rule.stick_length_ft}
            disabled={!rule.enabled || update.isPending}
            onChange={(v) => {
              if (v != null && v > 0 && v !== rule.stick_length_ft)
                save({ stick_length_ft: v }, 'Stick length saved');
            }}
            min={1}
            max={100}
            precision={2}
            suffix="ft"
            allowEmpty={false}
          />
        )}
      </TD>
      <TD>
        <span className="text-xs text-ink-muted" title={rule.source.text || undefined}>
          {sourceText(rule)}
        </span>
        {rule.source.read_by === 'ai' ? (
          <Badge tone="accent" className="ml-1">
            AI
          </Badge>
        ) : null}
        {rule.source.section_title ? (
          <span
            className="block truncate text-xs text-ink-subtle"
            title={rule.source.section_title}
          >
            {rule.source.section_title}
          </span>
        ) : null}
      </TD>
      <TD>
        <div className="flex items-center gap-1">
          <Switch
            size="sm"
            aria-label={`Use the ${name} rule`}
            checked={rule.enabled}
            disabled={readOnly || update.isPending}
            onCheckedChange={(on) =>
              save({ enabled: on }, on ? 'Rule turned on' : 'Rule turned off')
            }
          />
          {!readOnly && rule.edited ? (
            <IconButton
              size="sm"
              label={`Reset the ${name} rule to the specification`}
              icon={<RotateCcw />}
              disabled={update.isPending}
              onClick={() => save(null, 'Rule reset to the specification')}
            />
          ) : null}
        </div>
      </TD>
    </TR>
  );
}
