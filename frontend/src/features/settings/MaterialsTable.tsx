/**
 * Editable material rules: system + size range -> material, stick length and price.
 * Rules are matched top to bottom (first match wins), so rows can be reordered.
 */
import { ArrowDown, ArrowUp, Copy, MoreHorizontal, Trash2 } from 'lucide-react';

import type { MaterialRule } from '@/api/types';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  IconButton,
  Input,
  NumberInput,
  RowActions,
  Select,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
} from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import {
  CONTROL_INSET,
  CONTROL_INSET_END,
  sizeOptions,
  SUFFIX_INSET_END,
  type MaterialRuleErrors,
} from './settingsModel';

/**
 * Read-mode look for a table of inputs: no border or fill until the row is hovered or the
 * control is focused, so 15 rows of rules read as a table rather than a wall of fields.
 */
const QUIET =
  'border-transparent bg-transparent shadow-none group-hover/row:border-line-strong group-hover/row:bg-surface';
const quiet = (invalid: boolean, readOnly: boolean) => (invalid || readOnly ? undefined : QUIET);

export interface MaterialsTableProps {
  rules: MaterialRule[];
  errors: (MaterialRuleErrors | null)[];
  showErrors: boolean;
  /** Show the $ per ft column (pricing is optional and off by default). */
  showPricing?: boolean;
  onChange: (index: number, patch: Partial<MaterialRule>) => void;
  onMove: (index: number, to: number) => void;
  onDuplicate: (index: number) => void;
  onRemove: (index: number) => void;
  /** View-only accounts: every field disabled, no row actions. */
  readOnly?: boolean;
}

export function MaterialsTable({
  rules,
  errors,
  showErrors,
  showPricing = true,
  onChange,
  onMove,
  onDuplicate,
  onRemove,
  readOnly = false,
}: MaterialsTableProps) {
  const vocab = useVocabulary();
  const systemOptions = vocab.systems.map((s) => ({
    value: s.code,
    label: s.name,
    color: s.color,
  }));
  const inUse = rules.flatMap((r) => [r.min_size_in, r.max_size_in]);
  const minOptions = sizeOptions('min', vocab.sizes, inUse);
  const maxOptions = sizeOptions('max', vocab.sizes, inUse);

  return (
    <Table dense>
      <THead sticky={false}>
        <TR>
          <TH width={200} className={CONTROL_INSET}>
            System
          </TH>
          <TH width={112} className={CONTROL_INSET}>
            From size
          </TH>
          <TH width={112} className={CONTROL_INSET}>
            To size
          </TH>
          <TH className={CONTROL_INSET}>Material</TH>
          <TH numeric width={104} className={SUFFIX_INSET_END}>
            Stick length
          </TH>
          {showPricing ? (
            <TH numeric width={104} className={CONTROL_INSET_END}>
              $ per ft
            </TH>
          ) : null}
          {readOnly ? null : (
            <TH width={44}>
              <span className="sr-only">Row actions</span>
            </TH>
          )}
        </TR>
      </THead>
      <TBody>
        {rules.map((rule, index) => {
          const err = showErrors ? errors[index] : null;
          const row = `Row ${index + 1}`;
          return (
            <TR key={index} className="align-top [&:hover>td]:bg-subtle">
              <TD>
                <Select
                  size="sm"
                  className={quiet(false, readOnly)}
                  aria-label={`${row} system`}
                  value={rule.system}
                  disabled={readOnly}
                  onValueChange={(system) => onChange(index, { system })}
                  options={
                    systemOptions.some((o) => o.value === rule.system)
                      ? systemOptions
                      : [
                          ...systemOptions,
                          {
                            value: rule.system,
                            label: rule.system,
                            color: vocab.systemColor(rule.system),
                          },
                        ]
                  }
                />
              </TD>
              <TD>
                <Select
                  size="sm"
                  aria-label={`${row} smallest size`}
                  className={quiet(Boolean(err?.size), readOnly)}
                  invalid={Boolean(err?.size)}
                  value={String(rule.min_size_in)}
                  disabled={readOnly}
                  onValueChange={(v) => onChange(index, { min_size_in: Number(v) })}
                  options={minOptions}
                />
              </TD>
              <TD>
                <Select
                  size="sm"
                  aria-label={`${row} largest size`}
                  className={quiet(Boolean(err?.size), readOnly)}
                  invalid={Boolean(err?.size)}
                  value={String(rule.max_size_in)}
                  disabled={readOnly}
                  onValueChange={(v) => onChange(index, { max_size_in: Number(v) })}
                  options={maxOptions}
                />
              </TD>
              <TD>
                <Input
                  size="sm"
                  aria-label={`${row} material`}
                  className={quiet(Boolean(err?.material), readOnly)}
                  invalid={Boolean(err?.material)}
                  value={rule.material}
                  disabled={readOnly}
                  placeholder="e.g. Cast Iron No-Hub"
                  maxLength={120}
                  onChange={(e) => onChange(index, { material: e.target.value })}
                />
                {err ? (
                  <p className="mt-1 px-2 text-xs text-danger-fg duration-fast animate-in fade-in-0">
                    {[err.material, err.size, err.stick, showPricing ? err.cost : null]
                      .filter(Boolean)
                      .join(' ')}
                  </p>
                ) : null}
              </TD>
              <TD>
                <NumberInput
                  size="sm"
                  aria-label={`${row} stick length in feet`}
                  className={quiet(Boolean(err?.stick), readOnly)}
                  invalid={Boolean(err?.stick)}
                  value={rule.stick_length_ft}
                  disabled={readOnly}
                  onChange={(v) => onChange(index, { stick_length_ft: v ?? 0 })}
                  min={0}
                  max={100}
                  precision={2}
                  suffix="ft"
                  allowEmpty={false}
                />
              </TD>
              {showPricing ? (
                <TD>
                  <NumberInput
                    size="sm"
                    aria-label={`${row} price per foot in dollars`}
                    className={quiet(Boolean(err?.cost), readOnly)}
                    invalid={Boolean(err?.cost)}
                    value={rule.unit_cost_per_ft > 0 ? rule.unit_cost_per_ft : null}
                    disabled={readOnly}
                    placeholder="—"
                    onChange={(v) => onChange(index, { unit_cost_per_ft: v ?? 0 })}
                    min={0}
                    step={0.25}
                    precision={2}
                  />
                </TD>
              ) : null}
              {readOnly ? null : (
                <TD className="px-1">
                  <RowActions>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <IconButton
                          size="sm"
                          label={`${row} actions`}
                          tooltip={false}
                          icon={<MoreHorizontal />}
                        />
                      </DropdownMenuTrigger>
                      <DropdownMenuContent>
                        <DropdownMenuItem
                          icon={<ArrowUp />}
                          disabled={index === 0}
                          onSelect={() => onMove(index, index - 1)}
                        >
                          Move up
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          icon={<ArrowDown />}
                          disabled={index === rules.length - 1}
                          onSelect={() => onMove(index, index + 1)}
                        >
                          Move down
                        </DropdownMenuItem>
                        <DropdownMenuItem icon={<Copy />} onSelect={() => onDuplicate(index)}>
                          Duplicate
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem icon={<Trash2 />} danger onSelect={() => onRemove(index)}>
                          Remove
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </RowActions>
                </TD>
              )}
            </TR>
          );
        })}
      </TBody>
    </Table>
  );
}
