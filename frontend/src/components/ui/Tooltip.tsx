import * as TooltipPrimitive from '@radix-ui/react-tooltip';
import { useContext, useRef, useState, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { tooltipMotion } from './motion-classes';
import { TooltipProviderContext, takeTooltipHold } from './tooltip-context';

export interface TooltipProviderProps {
  children: ReactNode;
  /** Delay before the first tooltip opens (ms). */
  delayDuration?: number;
}

/** Mount once near the root so neighbouring tooltips open instantly after the first. */
export function TooltipProvider({ children, delayDuration = 400 }: TooltipProviderProps) {
  return (
    <TooltipPrimitive.Provider delayDuration={delayDuration} skipDelayDuration={300}>
      <TooltipProviderContext.Provider value>{children}</TooltipProviderContext.Provider>
    </TooltipPrimitive.Provider>
  );
}

export interface TooltipProps {
  /** Tooltip text. When empty, the child renders without a tooltip. */
  content: ReactNode;
  /** A single focusable element (button, link...). */
  children: ReactNode;
  side?: 'top' | 'right' | 'bottom' | 'left';
  align?: 'start' | 'center' | 'end';
  /** Keyboard shortcut shown after the text, e.g. `<Kbd>V</Kbd>`. */
  shortcut?: ReactNode;
  delayDuration?: number;
  className?: string;
}

/**
 * Short hint on hover/focus: one line, plus its shortcut (`shortcut={<Kbd>P</Kbd>}`). Never put
 * essential information only in a tooltip; longer content goes in a Popover.
 */
export function Tooltip(props: TooltipProps) {
  const hasProvider = useContext(TooltipProviderContext);
  const { content, children } = props;
  if (content == null || content === '' || content === false) return <>{children}</>;
  const tooltip = <TooltipRoot {...props} />;
  return hasProvider ? tooltip : <TooltipPrimitive.Provider>{tooltip}</TooltipPrimitive.Provider>;
}

function TooltipRoot({
  content,
  children,
  side = 'top',
  align = 'center',
  shortcut,
  delayDuration,
  className,
}: TooltipProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  // Set when focus came back from a closing menu (see `holdTooltips`): no tooltip until the
  // pointer leaves the trigger or focus moves away from it.
  const [held, setHeld] = useState(false);
  const release = () => setHeld(false);

  return (
    <TooltipPrimitive.Root
      delayDuration={delayDuration}
      open={open}
      onOpenChange={(next) => {
        if (next && (held || takeTooltipHold(triggerRef.current))) {
          setHeld(true);
          return;
        }
        setOpen(next);
      }}
    >
      <TooltipPrimitive.Trigger ref={triggerRef} asChild onBlur={release} onPointerLeave={release}>
        {children}
      </TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          align={align}
          sideOffset={6}
          collisionPadding={8}
          className={cn(
            'z-popover flex max-w-xs origin-[var(--radix-tooltip-content-transform-origin)] items-center gap-2 rounded bg-ink px-2 py-1 text-xs font-medium text-ink-inverse shadow-popover',
            tooltipMotion,
            className,
          )}
        >
          <span>{content}</span>
          {shortcut ? (
            <span className="flex text-ink-faint [&_kbd]:border-ink-muted [&_kbd]:bg-ink-muted/40 [&_kbd]:text-ink-inverse [&_kbd]:shadow-none">
              {shortcut}
            </span>
          ) : null}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
