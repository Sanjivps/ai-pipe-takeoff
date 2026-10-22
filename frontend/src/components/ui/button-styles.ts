import { cn } from '@/lib/cn';

/**
 * Button hierarchy (DESIGN_SYSTEM.md, Buttons):
 * - `primary`: the one main action of a view (filled accent).
 * - `secondary`: every other action (bordered, the default).
 * - `ghost`: toolbars, row actions and low-emphasis actions (no border until hover).
 * - `danger`: the confirm button of a destructive dialog only.
 */
export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
/** Heights: sm 28, md 32 (default), lg 40 px. */
export type ButtonSize = 'sm' | 'md' | 'lg';

// Every variant has a 1px border (transparent where none shows), so Windows High Contrast
// (forced colors) draws a ButtonBorder around each button instead of leaving bare text.
const base =
  'focus-ring relative inline-flex shrink-0 select-none items-center justify-center gap-1.5 whitespace-nowrap rounded border font-medium ' +
  'transition-[color,background-color,border-color,box-shadow,opacity] duration-fast ease-standard ' +
  'disabled:pointer-events-none disabled:opacity-50 aria-busy:cursor-progress [&_svg]:shrink-0';

const variants: Record<ButtonVariant, string> = {
  primary:
    'border-transparent bg-accent text-ink-inverse shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_1px_2px_rgb(15_23_42/0.16)] ' +
    'hover:bg-accent-hover active:bg-accent-active',
  secondary:
    'border-line-strong bg-surface text-ink shadow-xs ' +
    'hover:border-line-hover hover:bg-subtle active:bg-muted data-[state=open]:bg-muted',
  ghost:
    'border-transparent text-ink-muted hover:bg-muted hover:text-ink active:bg-line/70 data-[state=open]:bg-muted data-[state=open]:text-ink',
  danger:
    'border-transparent bg-danger text-ink-inverse shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_1px_2px_rgb(15_23_42/0.16)] ' +
    'hover:bg-danger-hover active:bg-danger-hover',
};

const sizes: Record<ButtonSize, string> = {
  sm: 'h-7 px-2.5 text-sm [&_svg]:size-3.5',
  md: 'h-8 px-3 text-sm [&_svg]:size-4',
  lg: 'h-10 px-4 text-base [&_svg]:size-4',
};

const iconSizes: Record<ButtonSize, string> = {
  sm: 'size-7 [&_svg]:size-3.5',
  md: 'size-8 [&_svg]:size-4',
  lg: 'size-10 [&_svg]:size-5',
};

export interface ButtonStyleOptions {
  variant?: ButtonVariant;
  size?: ButtonSize;
  fullWidth?: boolean;
  /** Square, icon-only sizing. */
  iconOnly?: boolean;
  className?: string;
}

/**
 * Button classes, for elements that must look like a button but aren't one
 * (e.g. a router `<Link>` or an `<a download>`).
 */
export function buttonClasses({
  variant = 'secondary',
  size = 'md',
  fullWidth = false,
  iconOnly = false,
  className,
}: ButtonStyleOptions = {}): string {
  return cn(
    base,
    variants[variant],
    iconOnly ? cn(iconSizes[size], 'px-0') : sizes[size],
    fullWidth && 'w-full',
    className,
  );
}
