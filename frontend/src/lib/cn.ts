import { clsx, type ClassValue } from 'clsx';
import { extendTailwindMerge } from 'tailwind-merge';

/** tailwind-merge taught about our custom theme keys (see tailwind.config.ts). */
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      shadow: [{ shadow: ['popover', 'dialog', 'toast'] }],
      'font-size': [{ text: ['2xs'] }],
      h: [{ h: ['topbar'] }],
      duration: [
        { duration: ['instant', 'fast', 'base', 'slow', 'exit-fast', 'exit-base', 'exit-slow'] },
      ],
      ease: [{ ease: ['standard'] }],
      z: [{ z: ['header', 'overlay', 'modal', 'popover', 'toast', 'palette'] }],
    },
  },
});

/**
 * Compose class names: conditional parts via `clsx`, then Tailwind conflict resolution via
 * `tailwind-merge` so a later `px-4` overrides an earlier `px-3`.
 *
 *   cn('h-8 px-3', isLarge && 'h-10 px-4', className)
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
