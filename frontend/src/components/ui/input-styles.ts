import { cn } from '@/lib/cn';

export type ControlSize = 'sm' | 'md' | 'lg';

/** Shared look for text-like controls (Input, NumberInput, Select trigger, Textarea). */
export function controlClasses({
  size = 'md',
  invalid = false,
  className,
}: { size?: ControlSize; invalid?: boolean; className?: string } = {}): string {
  return cn(
    'w-full rounded border bg-surface text-ink shadow-xs transition-colors duration-100',
    'placeholder:text-ink-faint',
    'focus-visible:outline-none focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/25',
    'disabled:cursor-not-allowed disabled:bg-subtle disabled:text-ink-subtle',
    invalid
      ? 'border-danger focus-visible:border-danger focus-visible:ring-danger/20'
      : 'border-line-strong hover:border-ink-faint',
    size === 'sm' && 'h-7 px-2 text-sm',
    size === 'md' && 'h-8 px-2.5 text-sm',
    size === 'lg' && 'h-10 px-3 text-base',
    className,
  );
}
