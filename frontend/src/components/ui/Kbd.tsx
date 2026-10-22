import { hotkeyParts } from '@/lib/useHotkeys';
import { cn } from '@/lib/cn';

export interface KbdProps {
  /** Literal key text, e.g. "V" or "Esc". */
  children?: string;
  /** Or a hotkey spec rendered for the platform, e.g. "mod+z" -> ⌘ Z / Ctrl Z. */
  combo?: string;
  className?: string;
  /**
   * Hidden from screen readers: for a hint inside a button, link or menu item, whose name
   * would otherwise end in "command K" or "down-left arrow". Put the key on the control as
   * `aria-keyshortcuts` instead. Leave it off where the key is the content (shortcut lists,
   * the palette footer, "press N to…" text).
   */
  decorative?: boolean;
}

/** Keyboard key cap(s) for shortcut hints. */
export function Kbd({ children, combo, className, decorative = false }: KbdProps) {
  const parts = combo ? hotkeyParts(combo) : children ? [children] : [];
  return (
    <span
      className={cn('inline-flex items-center gap-0.5', className)}
      aria-hidden={decorative || undefined}
    >
      {parts.map((part, i) => (
        <kbd
          key={`${part}-${i}`}
          className="inline-flex h-5 min-w-5 items-center justify-center rounded-sm border border-line-strong bg-surface px-1 font-sans text-2xs font-medium text-ink-muted shadow-[0_1px_0_0_rgb(var(--line-strong))]"
        >
          {part}
        </kbd>
      ))}
    </span>
  );
}
