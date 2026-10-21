import { cn } from '@/lib/cn';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
export type ButtonSize = 'sm' | 'md' | 'lg';

const base =
  'focus-ring relative inline-flex shrink-0 select-none items-center justify-center gap-1.5 whitespace-nowrap rounded font-medium ' +
  'transition-colors duration-100 disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0';

const variants: Record<ButtonVariant, string> = {
  primary: 'bg-accent text-ink-inverse shadow-xs hover:bg-accent-hover active:bg-accent-active',
  secondary:
    'border border-line-strong bg-surface text-ink shadow-xs hover:bg-subtle hover:border-ink-faint active:bg-muted',
  ghost: 'text-ink-muted hover:bg-muted hover:text-ink active:bg-line',
  danger: 'bg-danger text-ink-inverse shadow-xs hover:bg-danger-hover active:bg-danger-hover',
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
