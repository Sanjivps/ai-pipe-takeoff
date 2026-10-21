import { forwardRef, type TextareaHTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

import { useFieldControl } from './field-context';
import { controlClasses } from './input-styles';

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  invalid?: boolean;
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { invalid, className, rows = 3, ...rest },
  ref,
) {
  const field = useFieldControl({ ...rest, invalid });
  return (
    <textarea
      ref={ref}
      rows={rows}
      {...rest}
      id={field.id}
      aria-describedby={field['aria-describedby']}
      aria-invalid={field.invalid || undefined}
      disabled={field.disabled}
      required={field.required}
      className={controlClasses({
        invalid: field.invalid,
        className: cn('h-auto min-h-16 resize-y py-1.5 leading-5', className),
      })}
    />
  );
});
