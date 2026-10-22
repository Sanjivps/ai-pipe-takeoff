import { useRef, type KeyboardEvent, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { Tooltip } from './Tooltip';
import { useIndicator } from './use-indicator';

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
  const groupRef = useRef<HTMLDivElement>(null);
  const thumb = useIndicator(groupRef, '[role=radio][aria-checked=true]', 'both');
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
      ref={groupRef}
      role="radiogroup"
      aria-label={aria['aria-label']}
      data-indicator={thumb.ready ? 'ready' : undefined}
      className={cn(
        'group/seg relative isolate inline-flex items-center gap-0.5 rounded border border-line bg-muted p-0.5',
        fullWidth && 'flex w-full',
        className,
      )}
    >
      {thumb.style ? (
        // The selected "thumb" slides between options (180 ms); it sits under the labels.
        <span
          aria-hidden="true"
          className="pointer-events-none absolute left-0 top-0 -z-10 rounded-sm bg-surface shadow-sm ring-1 ring-ink/[0.04] duration-base ease-out"
          style={thumb.style}
        />
      ) : null}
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
              'focus-ring inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-sm font-medium transition-colors duration-fast ease-standard',
              'disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
              size === 'sm' ? 'h-6 px-2 text-xs' : 'h-7 px-2.5 text-sm',
              iconOnly && (size === 'sm' ? 'w-6 px-0' : 'w-7 px-0'),
              fullWidth && 'flex-1',
              selected
                ? 'bg-surface text-ink shadow-sm group-data-[indicator=ready]/seg:bg-transparent group-data-[indicator=ready]/seg:shadow-none'
                : 'text-ink-muted hover:text-ink',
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
