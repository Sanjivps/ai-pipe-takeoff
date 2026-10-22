import { CircleAlert } from 'lucide-react';
import { useId, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { FieldContext } from './field-context';
import { appearMotion } from './motion-classes';

export interface FieldProps {
  label: ReactNode;
  children: ReactNode;
  /** Helper text under the control. */
  hint?: ReactNode;
  /** Error text; also marks the control invalid. */
  error?: ReactNode;
  required?: boolean;
  disabled?: boolean;
  /** Explicit control id (generated otherwise). */
  id?: string;
  /** Visually hide the label (still announced). */
  hideLabel?: boolean;
  /** Content aligned right of the label, e.g. a unit toggle. */
  labelAside?: ReactNode;
  className?: string;
}

/**
 * Label above, control, then help text or the error in its place (DESIGN_SYSTEM.md, Forms).
 * Errors say how to fix the value ("Enter a waste factor from 0 to 50%").
 *
 * Label + control + hint/error. Controls from this kit (`Input`, `NumberInput`, `Textarea`,
 * `Select`) pick up the id, aria-describedby and invalid state automatically.
 */
export function Field({
  label,
  children,
  hint,
  error,
  required = false,
  disabled = false,
  id,
  hideLabel = false,
  labelAside,
  className,
}: FieldProps) {
  const autoId = useId();
  const controlId = id ?? `field-${autoId}`;
  const hintId = hint ? `${controlId}-hint` : undefined;
  const errorId = error ? `${controlId}-error` : undefined;
  const describedBy = [errorId, hintId].filter(Boolean).join(' ') || undefined;

  return (
    <FieldContext.Provider
      value={{ id: controlId, describedBy, invalid: Boolean(error), required, disabled }}
    >
      <div className={cn('flex flex-col gap-1.5', className)}>
        <div className={cn('flex items-baseline justify-between gap-2', hideLabel && 'sr-only')}>
          <label
            htmlFor={controlId}
            className={cn('text-sm font-medium text-ink', disabled && 'text-ink-subtle')}
          >
            {label}
            {required ? (
              <span className="ml-0.5 text-danger" aria-hidden="true">
                *
              </span>
            ) : null}
          </label>
          {labelAside}
        </div>
        {children}
        {error ? (
          <p
            id={errorId}
            className={cn('flex items-start gap-1 text-xs text-danger-fg', appearMotion)}
          >
            <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </p>
        ) : hint ? (
          <p id={hintId} className="text-xs text-ink-muted">
            {hint}
          </p>
        ) : null}
      </div>
    </FieldContext.Provider>
  );
}
