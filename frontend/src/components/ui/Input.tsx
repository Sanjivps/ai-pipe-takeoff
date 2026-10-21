import { forwardRef, type InputHTMLAttributes, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { useFieldControl } from './field-context';
import { controlClasses, type ControlSize } from './input-styles';

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  size?: ControlSize;
  invalid?: boolean;
  /** Icon inside the left edge (decorative). */
  leftIcon?: ReactNode;
  /** Content inside the right edge, e.g. a unit or a clear button. */
  rightSlot?: ReactNode;
  /** Classes for the wrapper when an icon/slot is used. */
  wrapperClassName?: string;
}

/** Single-line text input. Inside a `<Field>`, label/id/aria wiring is automatic. */
export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { size = 'md', invalid, leftIcon, rightSlot, className, wrapperClassName, ...rest },
  ref,
) {
  const field = useFieldControl({ ...rest, invalid });
  const input = (
    <input
      ref={ref}
      {...rest}
      id={field.id}
      aria-describedby={field['aria-describedby']}
      aria-invalid={field.invalid || undefined}
      disabled={field.disabled}
      required={field.required}
      className={controlClasses({
        size,
        invalid: field.invalid,
        className: cn(leftIcon && 'pl-8', rightSlot && 'pr-9', className),
      })}
    />
  );
  if (!leftIcon && !rightSlot) return input;
  return (
    <div className={cn('relative flex items-center', wrapperClassName)}>
      {leftIcon ? (
        <span className="pointer-events-none absolute left-2.5 flex text-ink-subtle [&_svg]:size-4">
          {leftIcon}
        </span>
      ) : null}
      {input}
      {rightSlot ? (
        <span className="absolute right-1.5 flex items-center text-sm text-ink-subtle">
          {rightSlot}
        </span>
      ) : null}
    </div>
  );
});
