import * as SelectPrimitive from '@radix-ui/react-select';
import { Check, ChevronDown } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { ColorDot } from './ColorDot';
import { floatingMotion } from './motion-classes';
import { useFieldControl } from './field-context';
import { controlClasses, type ControlSize } from './input-styles';

export interface SelectOption<V extends string = string> {
  value: V;
  label: ReactNode;
  /** Plain-text label for typeahead when `label` is not a string. */
  textValue?: string;
  /** Secondary text under the label in the menu. */
  description?: ReactNode;
  /** Swatch shown before the label (e.g. system color). */
  color?: string;
  icon?: ReactNode;
  disabled?: boolean;
}

export interface SelectOptionGroup<V extends string = string> {
  label: ReactNode;
  options: SelectOption<V>[];
}

export interface SelectProps<V extends string = string> {
  value: V | null | undefined;
  onValueChange: (value: V) => void;
  options: Array<SelectOption<V> | SelectOptionGroup<V>>;
  placeholder?: string;
  size?: ControlSize;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  /** Required when not inside a `<Field>`. */
  'aria-label'?: string;
  'aria-describedby'?: string;
  className?: string;
  contentClassName?: string;
  /** Menu alignment relative to the trigger. */
  align?: 'start' | 'center' | 'end';
}

const isGroup = <V extends string>(
  o: SelectOption<V> | SelectOptionGroup<V>,
): o is SelectOptionGroup<V> => 'options' in o;

/**
 * Dropdown select (Radix). Values must be non-empty strings; use `null` for "nothing
 * selected" and map special values (e.g. "none") yourself.
 */
export function Select<V extends string = string>({
  value,
  onValueChange,
  options,
  placeholder = 'Select…',
  size = 'md',
  disabled,
  invalid,
  id,
  className,
  contentClassName,
  align = 'start',
  ...aria
}: SelectProps<V>) {
  const field = useFieldControl({
    id,
    invalid,
    disabled,
    'aria-describedby': aria['aria-describedby'],
  });
  const flat = options.flatMap((o) => (isGroup(o) ? o.options : [o]));
  const selected = flat.find((o) => o.value === value);

  const renderItem = (option: SelectOption<V>) => (
    <SelectPrimitive.Item
      key={option.value}
      value={option.value}
      disabled={option.disabled}
      textValue={
        option.textValue ?? (typeof option.label === 'string' ? option.label : option.value)
      }
      className={cn(
        'relative flex cursor-default select-none items-start gap-2 rounded-sm py-1.5 pl-2 pr-8 text-sm text-ink outline-none',
        'data-[highlighted]:bg-muted data-[disabled]:pointer-events-none data-[disabled]:opacity-50',
      )}
    >
      {option.color ? <ColorDot color={option.color} className="mt-1.5" /> : null}
      {option.icon ? (
        <span className="mt-0.5 flex text-ink-subtle [&_svg]:size-4">{option.icon}</span>
      ) : null}
      <span className="flex min-w-0 flex-col">
        <SelectPrimitive.ItemText>{option.label}</SelectPrimitive.ItemText>
        {option.description ? (
          <span className="text-xs text-ink-subtle">{option.description}</span>
        ) : null}
      </span>
      <SelectPrimitive.ItemIndicator className="absolute right-2 top-2 flex text-accent">
        <Check className="size-4" aria-hidden="true" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );

  return (
    <SelectPrimitive.Root
      value={value ?? undefined}
      onValueChange={(v) => onValueChange(v as V)}
      disabled={field.disabled}
    >
      <SelectPrimitive.Trigger
        id={field.id}
        aria-label={aria['aria-label']}
        aria-describedby={field['aria-describedby']}
        aria-invalid={field.invalid || undefined}
        className={controlClasses({
          size,
          invalid: field.invalid,
          className: cn(
            'flex items-center justify-between gap-2 text-left data-[placeholder]:text-ink-faint',
            'data-[state=open]:border-accent data-[state=open]:ring-[3px] data-[state=open]:ring-accent/15',
            className,
          ),
        })}
      >
        <span className="flex min-w-0 items-center gap-2 truncate">
          {selected?.color ? <ColorDot color={selected.color} /> : null}
          <SelectPrimitive.Value placeholder={placeholder} />
        </span>
        <SelectPrimitive.Icon asChild>
          <ChevronDown
            className="size-4 shrink-0 text-ink-subtle transition-transform duration-fast motion-reduce:transition-none [[data-state=open]>&]:rotate-180"
            aria-hidden="true"
          />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectPrimitive.Portal>
        <SelectPrimitive.Content
          position="popper"
          sideOffset={4}
          align={align}
          collisionPadding={8}
          className={cn(
            'z-popover max-h-[min(360px,var(--radix-select-content-available-height))] min-w-[var(--radix-select-trigger-width)] overflow-hidden',
            'origin-[var(--radix-select-content-transform-origin)] rounded-md border border-line bg-surface shadow-popover',
            floatingMotion,
            contentClassName,
          )}
        >
          <SelectPrimitive.Viewport className="p-1">
            {options.map((o, i) =>
              isGroup(o) ? (
                <SelectPrimitive.Group key={i}>
                  {i > 0 ? <SelectPrimitive.Separator className="my-1 h-px bg-line" /> : null}
                  <SelectPrimitive.Label className="px-2 py-1 text-xs font-medium text-ink-subtle">
                    {o.label}
                  </SelectPrimitive.Label>
                  {o.options.map(renderItem)}
                </SelectPrimitive.Group>
              ) : (
                renderItem(o)
              ),
            )}
          </SelectPrimitive.Viewport>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  );
}
