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
import { BookText, RotateCcw, Sparkles, TriangleAlert } from 'lucide-react';
import { useEffect, useState } from 'react';

import type { SpecMaterialRuleOut } from '@/features/specs/types';
import { useMaterialRules, useUpdateMaterialRule } from '@/features/specs/api';
import { sizeRangeText, sourceText } from '@/features/specs/format';
import {
  Button,
  EmptyState,
  IconButton,
  Input,
  NumberInput,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Skeleton,
  Switch,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
  toast,
  Tooltip,
} from '@/components/ui';
import { cn } from '@/lib/cn';
import { pluralize } from '@/lib/format';
import { displayTitle } from '@/lib/sheetLabel';
import { useVocabulary } from '@/lib/systems';

import { CONTROL_INSET, SUFFIX_INSET_END } from './settingsModel';

/** Inputs look like text until the row is hovered or the input focused (as in Materials). */
const QUIET =
  'border-transparent bg-transparent shadow-none group-hover/row:border-line-strong group-hover/row:bg-surface';

const LOCATION_LABELS = { above_grade: 'Above grade', below_grade: 'Below grade' } as const;

/** The rules table (or why there are none), placed in the Settings section of that name. */
export function SpecMaterialsBody({
  projectId,
  readOnly,
}: {
  projectId: string;
  readOnly: boolean;
}) {
  const rules = useMaterialRules(projectId);
  const data = rules.data;
  return (
    <>
      {rules.isPending ? (
        <div className="flex flex-col gap-3 p-4" aria-busy="true" aria-label="Loading rules">
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-3/5" />
        </div>
      ) : !data ? (
        <div className="flex items-center justify-between gap-3 px-4 py-3 text-sm text-ink-muted">
          Couldn’t load the specification rules.
          <Button size="sm" onClick={() => void rules.refetch()}>
            Try again
          </Button>
        </div>
      ) : data.rules.length === 0 ? (
        <EmptyState
          variant="inline"
          icon={<BookText />}
          title="No specification rules"
          description={
            data.sections.length > 0
              ? `${pluralize(data.sections.length, 'specification section was', 'specification sections were')} read, but none sets a pipe material by system.`
              : 'When a set includes specification sheets (sections such as 22 13 16), their pipe materials appear here.'
          }
        />
      ) : (
        <div className="overflow-x-auto">
          <RulesTable projectId={projectId} rules={data.rules} readOnly={readOnly} />
        </div>
      )}
      {data && data.unstructured.length > 0 ? (
        <p className="flex items-start gap-2 border-t border-line px-4 py-3 text-xs text-warning-fg">
          <TriangleAlert className="mt-px size-3.5 shrink-0 text-warning" aria-hidden="true" />
          <span>
            Section{data.unstructured.length === 1 ? '' : 's'} {data.unstructured.join(', ')}{' '}
            {data.unstructured.length === 1 ? 'names' : 'name'} pipe materials that couldn’t be read
            as rules. Check {data.unstructured.length === 1 ? 'it' : 'them'} and set the materials
            under Materials.
          </span>
        </p>
      ) : null}
    </>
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
          <TH width={176} className="pl-4">
            System
          </TH>
          <TH width={128}>Sizes</TH>
          <TH className={readOnly ? undefined : CONTROL_INSET}>Material</TH>
          <TH numeric width={104} className={readOnly ? undefined : SUFFIX_INSET_END}>
            Stick length
          </TH>
          <TH width={160}>Source</TH>
          <TH width={readOnly ? 56 : 88} className="pr-4">
            Use
          </TH>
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
    <TR className={cn('align-top', !rule.enabled && '[&>td]:text-ink-subtle')}>
      <TD className="pl-4 pt-2">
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
      <TD className="num pt-2 text-sm">{sizeRangeText(rule.min_size_in, rule.max_size_in)}</TD>
      <TD>
        {readOnly ? (
          <span>{rule.material}</span>
        ) : (
          <Input
            size="sm"
            aria-label={`${name} material`}
            className={QUIET}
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
      <TD numeric={readOnly}>
        {readOnly ? (
          <span>{rule.stick_length_ft} ft</span>
        ) : (
          <NumberInput
            size="sm"
            aria-label={`${name} stick length in feet`}
            className={QUIET}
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
      <TD className="pt-2">
        <span className="flex items-center gap-1">
          <Popover>
            <PopoverTrigger asChild>
              <button
                type="button"
                aria-label={sourceLabel(name, rule)}
                className="focus-ring num rounded-sm text-left text-xs font-medium text-accent-fg underline-offset-2 hover:underline"
              >
                {sourceText(rule)}
              </button>
            </PopoverTrigger>
            <PopoverContent
              align="start"
              className="w-96"
              aria-label={`Where the ${name} rule comes from`}
            >
              <div className="flex flex-col gap-2 text-sm">
                <p className="font-medium text-ink" title={rule.source.section_title ?? undefined}>
                  {rule.source.section_title
                    ? displayTitle(rule.source.section_title)
                    : `Section ${rule.source.section}`}
                </p>
                <p className="num text-xs text-ink-subtle">{sourceText(rule)}</p>
                {rule.source.text ? (
                  <p className="rounded-md border border-line bg-subtle px-3 py-2 text-ink-muted">
                    {rule.source.text}
                  </p>
                ) : null}
              </div>
            </PopoverContent>
          </Popover>
          {rule.source.read_by === 'ai' ? (
            <Tooltip content="Read by AI assist">
              <span
                tabIndex={0}
                className="focus-ring rounded-sm text-ink-subtle"
                aria-label="Read by AI assist"
              >
                <Sparkles className="size-3.5" aria-hidden="true" />
              </span>
            </Tooltip>
          ) : null}
        </span>
        {rule.source.section_title ? (
          <span
            className="block truncate text-xs text-ink-subtle"
            title={rule.source.section_title}
          >
            {displayTitle(rule.source.section_title)}
          </span>
        ) : null}
      </TD>
      <TD className="pr-4 pt-1.5">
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

/**
 * The source button's accessible name: what the rule is and where it is written, in words
 * ("¶" and "·" read aloud as "pilcrow" and "dot"; several rules share a paragraph).
 */
function sourceLabel(name: string, rule: SpecMaterialRuleOut): string {
  const s = rule.source;
  const where = [
    s.sheet_number ? `sheet ${s.sheet_number}` : null,
    `section ${s.section}`,
    s.paragraph ? `paragraph ${s.paragraph}` : null,
  ].filter(Boolean);
  return `Source for the ${name} rule: ${where.join(', ')}`;
}
