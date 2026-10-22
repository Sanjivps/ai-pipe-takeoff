import { cn } from '@/lib/cn';

/** "Avery Admin" → "AA"; one word → its first letter. */
function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? [parts[0], parts[parts.length - 1]] : parts.slice(0, 1);
  return letters.map((p) => p?.[0]?.toUpperCase() ?? '').join('') || '?';
}

/** Initials in a circle: the account menu and the Users table. Decorative (name is beside it). */
export function Avatar({
  name,
  size = 'sm',
  muted = false,
  className,
}: {
  name: string;
  size?: 'sm' | 'md' | 'lg';
  /** Deactivated accounts: grey instead of the accent wash. */
  muted?: boolean;
  className?: string;
}) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'num inline-flex shrink-0 select-none items-center justify-center rounded-full font-semibold',
        muted
          ? 'bg-muted text-ink-subtle'
          : 'bg-accent-subtle text-accent-fg ring-1 ring-inset ring-accent-muted/70',
        size === 'sm' && 'size-6 text-2xs',
        size === 'md' && 'size-8 text-xs',
        size === 'lg' && 'size-9 text-sm',
        className,
      )}
    >
      {initials(name)}
    </span>
  );
}
