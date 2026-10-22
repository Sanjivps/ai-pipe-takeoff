import { cn } from '@/lib/cn';

/** Control heights match buttons: sm 28, md 32 (default), lg 40 px. */
export type ControlSize = 'sm' | 'md' | 'lg';

/**
 * Shared look for text-like controls (Input, NumberInput, Select trigger, Textarea).
 * Border darkens on hover; focus is an accent border plus a soft 3px ring, so the 1px input
 * border (below 3:1 on its own) is never the only cue.
 */
export function controlClasses({
  size = 'md',
  invalid = false,
  className,
}: { size?: ControlSize; invalid?: boolean; className?: string } = {}): string {
  return cn(
    'w-full rounded border bg-surface text-ink shadow-xs',
    'transition-[border-color,box-shadow,background-color] duration-fast ease-standard',
    'placeholder:text-ink-faint',
    'focus-visible:outline-none focus-visible:ring-[3px]',
    'disabled:cursor-not-allowed disabled:bg-subtle disabled:text-ink-subtle disabled:shadow-none',
    invalid
      ? 'border-danger/70 hover:border-danger focus-visible:border-danger focus-visible:ring-danger/15'
      : 'border-line-strong hover:border-line-hover focus-visible:border-accent focus-visible:ring-accent/15 disabled:hover:border-line-strong',
    size === 'sm' && 'h-7 px-2 text-sm',
    size === 'md' && 'h-8 px-2.5 text-sm',
    size === 'lg' && 'h-10 px-3 text-base',
    className,
  );
}
