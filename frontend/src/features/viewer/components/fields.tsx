/**
 * Compact editors used by the inspector: a system chip grid (one click to reclassify), a
 * nominal size select, and type selects for fittings and fixtures.
 */
import { cn } from '@/lib/cn';
import { Select, Tooltip } from '@/components/ui';
import { UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';

import { FittingGlyph } from '../canvas/symbols';
import { fittingTypesOf, fixtureTypesOf } from '../vocabulary';

const NONE = '__none';

/** Short chip label for a system code. */
const chipLabel = (code: string) => (code === UNKNOWN_SYSTEM ? 'No system' : code);

export function SystemChips({
  value,
  onChange,
  mixed = false,
  label = 'System',
  disabled = false,
}: {
  /** Current system code; null when the selection has several. */
  value: string | null;
  onChange: (code: string) => void;
  mixed?: boolean;
  label?: string;
  /** View-only: the current system is shown, the chips can't be clicked. */
  disabled?: boolean;
}) {
  const vocab = useVocabulary();
  const current = value ? vocab.system(value) : null;
  return (
    <div role="radiogroup" aria-label={label} className="flex flex-col gap-2">
      <div className="grid grid-cols-3 gap-1">
        {vocab.systems.map((s) => {
          const selected = !mixed && value?.toUpperCase() === s.code;
          const unknown = s.code === UNKNOWN_SYSTEM;
          return (
            <Tooltip key={s.code} content={unknown ? 'No system' : s.name} delayDuration={600}>
              <button
                type="button"
                role="radio"
                aria-checked={selected}
                aria-label={unknown ? 'No system' : s.name}
                disabled={disabled}
                onClick={() => onChange(s.code)}
                className={cn(
                  'focus-ring flex h-7 min-w-0 items-center gap-1.5 rounded border px-2 text-xs font-medium transition-colors duration-fast disabled:cursor-not-allowed',
                  selected
                    ? 'border-accent bg-accent-subtle text-accent-fg'
                    : 'border-line bg-surface text-ink-muted enabled:hover:border-line-strong enabled:hover:text-ink disabled:opacity-60',
                )}
              >
                <span
                  aria-hidden="true"
                  className="size-2 shrink-0 rounded-full ring-1 ring-inset ring-black/10"
                  style={{ backgroundColor: s.color }}
                />
                <span className="whitespace-nowrap">{chipLabel(s.code)}</span>
              </button>
            </Tooltip>
          );
        })}
      </div>
      <p className="text-xs text-ink-subtle" aria-live="polite">
        {mixed
          ? 'Several systems selected'
          : current && current.code !== UNKNOWN_SYSTEM
            ? current.name
            : 'No system yet. Pick one above.'}
      </p>
    </div>
  );
}

export function SizeSelect({
  value,
  onChange,
  mixed = false,
  id,
  allowNone = true,
}: {
  value: number | null;
  onChange: (size: number | null) => void;
  mixed?: boolean;
  id?: string;
  allowNone?: boolean;
}) {
  const vocab = useVocabulary();
  const options = [
    ...(allowNone ? [{ value: NONE, label: 'Not set' }] : []),
    ...vocab.sizes.map((s) => ({ value: String(s.value), label: s.label })),
  ];
  const known = value != null && vocab.sizes.some((s) => s.value === value);
  if (value != null && !known)
    options.push({ value: String(value), label: vocab.sizeLabel(value) });
  return (
    <Select
      id={id}
      size="sm"
      value={mixed ? null : value == null ? (allowNone ? NONE : null) : String(value)}
      placeholder={mixed ? 'Mixed' : 'Choose a size'}
      options={options}
      onValueChange={(v) => onChange(v === NONE ? null : Number(v))}
      contentClassName="max-h-[min(320px,var(--radix-select-content-available-height))]"
    />
  );
}

export function FittingTypeSelect({
  value,
  onChange,
  id,
  mixed = false,
}: {
  value: string | null;
  onChange: (code: string) => void;
  id?: string;
  mixed?: boolean;
}) {
  const vocab = useVocabulary();
  return (
    <Select
      id={id}
      size="sm"
      value={mixed ? null : value}
      placeholder={mixed ? 'Mixed' : 'Choose a type'}
      onValueChange={onChange}
      options={fittingTypesOf(vocab).map((f) => ({
        value: f.code,
        label: f.name,
        icon: <FittingGlyph type={f.code} />,
      }))}
    />
  );
}

export function FixtureTypeSelect({
  value,
  onChange,
  id,
  mixed = false,
}: {
  value: string | null;
  onChange: (code: string) => void;
  id?: string;
  mixed?: boolean;
}) {
  const vocab = useVocabulary();
  return (
    <Select
      id={id}
      size="sm"
      value={mixed ? null : value}
      placeholder={mixed ? 'Mixed' : 'Choose a type'}
      onValueChange={onChange}
      options={fixtureTypesOf(vocab).map((f) => ({
        value: f.code,
        label: f.name,
        textValue: f.name,
        description: f.tags.length ? f.tags.slice(0, 3).join(', ') : undefined,
      }))}
    />
  );
}
