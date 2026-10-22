import * as PopoverPrimitive from '@radix-ui/react-popover';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { floatingMotion } from './motion-classes';
import { holdTooltipFor, triggerOf } from './tooltip-context';

export const Popover = PopoverPrimitive.Root;
export const PopoverTrigger = PopoverPrimitive.Trigger;
export const PopoverAnchor = PopoverPrimitive.Anchor;
export const PopoverClose = PopoverPrimitive.Close;

export interface PopoverContentProps {
  children: ReactNode;
  side?: 'top' | 'right' | 'bottom' | 'left';
  align?: 'start' | 'center' | 'end';
  sideOffset?: number;
  className?: string;
  /** Accessible name when the content has no heading. */
  'aria-label'?: string;
  onOpenAutoFocus?: (event: Event) => void;
}

/**
 * Floating panel anchored to its trigger (non-modal): a small amount of related controls.
 * One at a time, never a warning, and changes save when it closes.
 */
export function PopoverContent({
  children,
  side = 'bottom',
  align = 'start',
  sideOffset = 6,
  className,
  onOpenAutoFocus,
  ...aria
}: PopoverContentProps) {
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content
        side={side}
        align={align}
        sideOffset={sideOffset}
        collisionPadding={8}
        onOpenAutoFocus={onOpenAutoFocus}
        // Focus goes back to the trigger: don't let that bring up the trigger's tooltip.
        onCloseAutoFocus={(event) => holdTooltipFor(triggerOf(event.target))}
        aria-label={aria['aria-label']}
        className={cn(
          'z-popover w-72 origin-[var(--radix-popover-content-transform-origin)] rounded-md border border-line bg-surface p-3 text-ink shadow-popover focus:outline-none',
          floatingMotion,
          className,
        )}
      >
        {children}
      </PopoverPrimitive.Content>
    </PopoverPrimitive.Portal>
  );
}
