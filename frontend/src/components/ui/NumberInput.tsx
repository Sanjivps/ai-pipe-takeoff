import {
  forwardRef,
  useState,
  type FocusEvent,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

import { cn } from '@/lib/cn';
import { formatNumber, parseNumberInput } from '@/lib/format';

import { useFieldControl } from './field-context';
import { controlClasses, type ControlSize } from './input-styles';

export interface NumberInputProps
  extends Omit<
    InputHTMLAttributes<HTMLInputElement>,
    'value' | 'defaultValue' | 'onChange' | 'size' | 'type' | 'min' | 'max' | 'step'
  > {
  value: number | null;
  /** Called with the committed number (or `null` when cleared and `allowEmpty`). */
  onChange: (value: number | null) => void;
  min?: number;
  max?: number;
  /** Arrow-key step (Shift = ×10). Default 1. */
  step?: number;
  /** Max fraction digits when displaying. Default 4. */
  precision?: number;
  /** Unit shown inside the right edge, e.g. "ft" or "%". */
  suffix?: ReactNode;
  /** Allow clearing to `null` (default true); otherwise an empty entry reverts. */
  allowEmpty?: boolean;
  /** Commit on every valid keystroke instead of on blur / Enter. */
  commitOnChange?: boolean;
  size?: ControlSize;
  invalid?: boolean;
}

const roundNoise = (n: number) => Math.round(n * 1e6) / 1e6;

/**
 * Numeric text field. Accepts `1,234.5`, fractions (`1/2`) and mixed numbers (`1 1/2`).
 * Commits on blur or Enter, reverts on Escape, steps with ↑/↓. Values are clamped to
 * `min`/`max`. Shows tabular figures.
 */
export const NumberInput = forwardRef<HTMLInputElement, NumberInputProps>(function NumberInput(
  {
    value,
    onChange,
    min,
    max,
    step = 1,
    precision = 4,
    suffix,
    allowEmpty = true,
    commitOnChange = false,
    size = 'md',
    invalid,
    className,
    onBlur,
    onFocus,
    onKeyDown,
    ...rest
  },
  ref,
) {
  const field = useFieldControl({ ...rest, invalid });
  const [draft, setDraft] = useState<string | null>(null);

  const format = (n: number | null) =>
    n == null ? '' : formatNumber(n, { digits: precision }).replace(/^—$/, '');
  const clampValue = (n: number) =>
    roundNoise(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n)));

  /** Parse the draft; `undefined` = invalid (revert). */
  const parseDraft = (text: string): number | null | undefined => {
    if (!text.trim()) return allowEmpty ? null : undefined;
    const parsed = parseNumberInput(text);
    return parsed === null ? undefined : clampValue(parsed);
  };

  const commit = (text: string | null): number | null => {
    if (text === null) return value;
    const next = parseDraft(text);
    if (next === undefined) return value;
    if (next !== value) onChange(next);
    return next;
  };

  const stepBy = (direction: 1 | -1, multiplier: number) => {
    const base = (draft !== null ? parseNumberInput(draft) : null) ?? value ?? min ?? 0;
    const next = clampValue(base + direction * step * multiplier);
    if (next !== value) onChange(next);
    setDraft(format(next));
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    onKeyDown?.(event);
    if (event.defaultPrevented) return;
    if (event.key === 'Enter') {
      const next = commit(draft);
      setDraft(format(next));
    } else if (event.key === 'Escape') {
      if (draft !== null && draft !== format(value)) {
        event.preventDefault();
        event.stopPropagation();
      }
      setDraft(format(value));
    } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
      event.preventDefault();
      stepBy(event.key === 'ArrowUp' ? 1 : -1, event.shiftKey ? 10 : 1);
    }
  };

  const handleFocus = (event: FocusEvent<HTMLInputElement>) => {
    setDraft(format(value));
    onFocus?.(event);
  };

  const handleBlur = (event: FocusEvent<HTMLInputElement>) => {
    commit(draft);
    setDraft(null);
    onBlur?.(event);
  };

  const input = (
    <input
      ref={ref}
      type="text"
      inputMode="decimal"
      autoComplete="off"
      role="spinbutton"
      aria-valuenow={value ?? undefined}
      aria-valuemin={min}
      aria-valuemax={max}
      {...rest}
      id={field.id}
      aria-describedby={field['aria-describedby']}
      aria-invalid={field.invalid || undefined}
      disabled={field.disabled}
      required={field.required}
      value={draft ?? format(value)}
      onChange={(event) => {
        setDraft(event.target.value);
        if (commitOnChange) {
          const next = parseDraft(event.target.value);
          if (next !== undefined && next !== value) onChange(next);
        }
      }}
      onFocus={handleFocus}
      onBlur={handleBlur}
      onKeyDown={handleKeyDown}
      className={controlClasses({
        size,
        invalid: field.invalid,
        className: cn('num text-right', suffix ? 'pr-9' : undefined, className),
      })}
    />
  );

  if (!suffix) return input;
  return (
    <div className="relative flex items-center">
      {input}
      <span className="pointer-events-none absolute right-2.5 text-sm text-ink-subtle">
        {suffix}
      </span>
    </div>
  );
});
