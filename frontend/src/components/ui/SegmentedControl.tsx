import { useRef, type KeyboardEvent, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { Tooltip } from './Tooltip';

export interface SegmentedOption<V extends string> {
  value: V;
  label: ReactNode;
  icon?: ReactNode;
  /** Tooltip (recommended for icon-only options). */
  tooltip?: ReactNode;
  /** Accessible name when `label` is visually hidden or an icon. */
  ariaLabel?: string;
  disabled?: boolean;
}

export interface SegmentedControlProps<V extends string> {
  value: V;
  onValueChange: (value: V) => void;
  options: SegmentedOption<V>[];
  /** Accessible name for the group. */
  'aria-label': string;
  size?: 'sm' | 'md';
  /** Show only icons (labels become the accessible names). */
  iconOnly?: boolean;
  fullWidth?: boolean;
  className?: string;
}

/**
 * A small set of mutually exclusive options (e.g. ft-in | decimal, tool modes).
 * Radio-group semantics: Tab focuses the selected option, arrow keys move the selection.
 */
export function SegmentedControl<V extends string>({
  value,
  onValueChange,
  options,
  size = 'md',
  iconOnly = false,
  fullWidth = false,
  className,
  ...aria
}: SegmentedControlProps<V>) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const enabled = options.filter((o) => !o.disabled);

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, current: V) => {
    const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End'];
    if (!keys.includes(event.key) || enabled.length === 0) return;
    event.preventDefault();
    const idx = enabled.findIndex((o) => o.value === current);
    let nextIdx = idx;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown')
      nextIdx = (idx + 1) % enabled.length;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowUp')
      nextIdx = (idx - 1 + enabled.length) % enabled.length;
    if (event.key === 'Home') nextIdx = 0;
    if (event.key === 'End') nextIdx = enabled.length - 1;
    const next = enabled[nextIdx];
    if (!next) return;
    onValueChange(next.value);
    refs.current[options.indexOf(next)]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label={aria['aria-label']}
      className={cn(
        'inline-flex items-center gap-0.5 rounded border border-line bg-muted p-0.5',
        fullWidth && 'flex w-full',
        className,
      )}
    >
      {options.map((option, i) => {
        const selected = option.value === value;
        const button = (
          <button
            key={option.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={
              option.ariaLabel ??
              (iconOnly && typeof option.label === 'string' ? option.label : undefined)
            }
            tabIndex={selected ? 0 : -1}
            disabled={option.disabled}
            onClick={() => onValueChange(option.value)}
            onKeyDown={(e) => onKeyDown(e, value)}
            className={cn(
              'focus-ring inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-sm font-medium transition-colors duration-100',
              'disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
              size === 'sm' ? 'h-6 px-2 text-xs' : 'h-7 px-2.5 text-sm',
              iconOnly && (size === 'sm' ? 'w-6 px-0' : 'w-7 px-0'),
              fullWidth && 'flex-1',
              selected ? 'bg-surface text-ink shadow-sm' : 'text-ink-muted hover:text-ink',
            )}
          >
            {option.icon}
            {iconOnly ? null : option.label}
          </button>
        );
        const tip = option.tooltip ?? (iconOnly ? option.label : null);
        return tip ? (
          <Tooltip key={option.value} content={tip}>
            {button}
          </Tooltip>
        ) : (
          button
        );
      })}
    </div>
  );
}
