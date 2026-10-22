import { cn } from '@/lib/cn';

export interface ColorDotProps {
  color: string;
  size?: 'xs' | 'sm' | 'md';
  /** Accessible name; omit when adjacent text already names the color (decorative). */
  label?: string;
  /** Square swatch (e.g. for line-style legends) instead of a circle. */
  square?: boolean;
  className?: string;
}

const sizes = { xs: 'size-1.5', sm: 'size-2', md: 'size-2.5' } as const;

/** Small color swatch for systems/statuses. Always pair with text. */
export function ColorDot({ color, size = 'sm', label, square = false, className }: ColorDotProps) {
  return (
    <span
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn(
        // Keeps its color under forced colors: the swatch is the information (systems' colors
        // meet 3:1), and a forced background would erase it.
        'inline-block shrink-0 ring-1 ring-inset ring-black/10 forced-color-adjust-none',
        square ? 'rounded-sm' : 'rounded-full',
        sizes[size],
        className,
      )}
      style={{ backgroundColor: color }}
    />
  );
}
