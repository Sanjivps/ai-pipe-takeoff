import { useEffect, useState, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

/**
 * Height-animated disclosure body (180 ms, ease-out; a plain fade under reduced motion).
 * The content mounts on first open and stays mounted, hidden from assistive technology and
 * the tab order while closed, so closing can animate.
 */
export function Collapse({
  open,
  id,
  children,
  className,
}: {
  open: boolean;
  id?: string;
  children: ReactNode;
  className?: string;
}) {
  const [mounted, setMounted] = useState(open);
  useEffect(() => {
    if (open) setMounted(true);
  }, [open]);
  return (
    <div
      id={id}
      aria-hidden={!open || undefined}
      {...(!open ? { inert: '' } : {})}
      className={cn(
        'grid transition-[grid-template-rows,opacity] duration-base ease-out motion-reduce:transition-opacity',
        open ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0',
      )}
    >
      <div className={cn('min-h-0 overflow-hidden', className)}>
        {mounted || open ? children : null}
      </div>
    </div>
  );
}
