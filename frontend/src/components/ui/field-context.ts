import { createContext, useContext } from 'react';

export interface FieldContextValue {
  /** id for the control (the `<label htmlFor>` points at it). */
  id: string;
  /** ids of hint/error text for aria-describedby. */
  describedBy?: string;
  invalid: boolean;
  required: boolean;
  disabled: boolean;
}

export const FieldContext = createContext<FieldContextValue | null>(null);

/** Read the enclosing `<Field>` (if any) so controls can wire up labels automatically. */
export function useFieldControl(props: {
  id?: string;
  'aria-describedby'?: string;
  invalid?: boolean;
  disabled?: boolean;
  required?: boolean;
}) {
  const field = useContext(FieldContext);
  const describedBy = [field?.describedBy, props['aria-describedby']].filter(Boolean).join(' ');
  return {
    id: props.id ?? field?.id,
    'aria-describedby': describedBy || undefined,
    invalid: props.invalid ?? field?.invalid ?? false,
    disabled: props.disabled ?? field?.disabled,
    required: props.required ?? field?.required,
  };
}
