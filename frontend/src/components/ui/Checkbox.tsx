import { Check, Minus } from 'lucide-react';
import {
  forwardRef,
  useEffect,
  useId,
  useImperativeHandle,
  useRef,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react';

import { cn } from '@/lib/cn';

export interface CheckboxProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'onChange' | 'checked' | 'size'> {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  /** Mixed state (e.g. "select all" with a partial selection). */
  indeterminate?: boolean;
  label?: ReactNode;
  description?: ReactNode;
}

/** Native checkbox (keyboard + form friendly) with a custom box. */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  {
    checked,
    onCheckedChange,
    indeterminate = false,
    label,
    description,
    disabled,
    id,
    className,
    ...rest
  },
  ref,
) {
  const inner = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => inner.current!);
  useEffect(() => {
    if (inner.current) inner.current.indeterminate = indeterminate;
  }, [indeterminate]);

  const autoId = useId();
  const inputId = id ?? `checkbox-${autoId}`;
  const descriptionId = description ? `${inputId}-description` : undefined;
  const on = checked || indeterminate;

  const box = (
    <span className="relative inline-flex size-4 shrink-0">
      <input
        ref={inner}
        id={inputId}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        aria-describedby={descriptionId}
        aria-checked={indeterminate ? 'mixed' : checked}
        onChange={(event) => onCheckedChange(event.target.checked)}
        className="peer absolute inset-0 m-0 cursor-pointer appearance-none rounded-sm opacity-0 disabled:cursor-not-allowed"
        {...rest}
      />
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none flex size-4 items-center justify-center rounded-sm border shadow-xs',
          'transition-[background-color,border-color,box-shadow] duration-fast ease-standard',
          'peer-hover:border-line-hover peer-focus-visible:ring-2 peer-focus-visible:ring-ring/50 peer-focus-visible:ring-offset-2',
          'peer-disabled:opacity-50',
          on
            ? 'border-accent bg-accent text-ink-inverse peer-hover:border-accent-hover peer-hover:bg-accent-hover'
            : 'border-line-strong bg-surface',
        )}
      >
        {indeterminate ? (
          <Minus className="size-3 duration-fast animate-in zoom-in-50" strokeWidth={3} />
        ) : checked ? (
          <Check className="size-3 duration-fast animate-in zoom-in-50" strokeWidth={3} />
        ) : null}
      </span>
    </span>
  );

  if (!label) return <span className={cn('inline-flex align-middle', className)}>{box}</span>;
  return (
    <div className={cn('flex items-start gap-2', className)}>
      <span className="pt-0.5">{box}</span>
      <div className="flex min-w-0 flex-col">
        <label
          htmlFor={inputId}
          className={cn(
            'cursor-pointer text-sm text-ink',
            disabled && 'cursor-not-allowed text-ink-subtle',
          )}
        >
          {label}
        </label>
        {description ? (
          <p id={descriptionId} className="text-xs text-ink-muted">
            {description}
          </p>
        ) : null}
      </div>
    </div>
  );
});
