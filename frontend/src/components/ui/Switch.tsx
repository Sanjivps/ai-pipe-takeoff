import * as SwitchPrimitive from '@radix-ui/react-switch';
import { useId, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  /** Visible label (clickable). If omitted, pass `aria-label`. */
  label?: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  size?: 'sm' | 'md';
  id?: string;
  /** -1 keeps the switch out of the Tab order when the same setting is reachable elsewhere. */
  tabIndex?: number;
  'aria-label'?: string;
  className?: string;
}

/** On/off setting that applies immediately. Use a Checkbox inside forms that are submitted. */
export function Switch({
  checked,
  onCheckedChange,
  label,
  description,
  disabled,
  size = 'md',
  id,
  tabIndex,
  className,
  ...aria
}: SwitchProps) {
  const autoId = useId();
  const switchId = id ?? `switch-${autoId}`;
  const descriptionId = description ? `${switchId}-description` : undefined;

  const control = (
    <SwitchPrimitive.Root
      id={switchId}
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      tabIndex={tabIndex}
      aria-label={aria['aria-label']}
      aria-describedby={descriptionId}
      className={cn(
        'focus-ring peer relative inline-flex shrink-0 cursor-pointer items-center rounded-full',
        'shadow-[inset_0_1px_2px_rgb(15_23_42/0.12)] transition-colors duration-fast ease-standard',
        'bg-line-control hover:bg-ink-subtle data-[state=checked]:bg-accent data-[state=checked]:hover:bg-accent-hover',
        'disabled:cursor-not-allowed disabled:opacity-50',
        size === 'sm' ? 'h-4 w-7' : 'h-5 w-9',
      )}
    >
      <SwitchPrimitive.Thumb
        className={cn(
          'pointer-events-none block rounded-full bg-surface shadow-sm transition-transform duration-fast ease-out motion-reduce:transition-none',
          size === 'sm'
            ? 'size-3 translate-x-0.5 data-[state=checked]:translate-x-3.5'
            : 'size-4 translate-x-0.5 data-[state=checked]:translate-x-[18px]',
        )}
      />
    </SwitchPrimitive.Root>
  );

  if (!label) return <span className={className}>{control}</span>;
  return (
    <div className={cn('flex items-start gap-3', className)}>
      <span className={size === 'sm' ? 'pt-0.5' : 'pt-px'}>{control}</span>
      <div className="flex min-w-0 flex-col">
        <label
          htmlFor={switchId}
          className={cn(
            'cursor-pointer text-sm font-medium text-ink',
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
}
