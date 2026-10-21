import * as TabsPrimitive from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export const Tabs = TabsPrimitive.Root;

/** Classes shared with router-driven tabs (`NavTabs`) so both look identical. */
export const tabListClasses = 'flex items-center gap-4 border-b border-line';
export const tabTriggerClasses =
  'focus-ring relative -mb-px inline-flex h-10 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-0.5 text-sm font-medium ' +
  'text-ink-muted transition-colors duration-100 hover:text-ink [&_svg]:size-4';
export const tabTriggerActiveClasses = 'border-accent text-ink';

export function TabsList({
  children,
  className,
  'aria-label': ariaLabel,
}: {
  children: ReactNode;
  className?: string;
  'aria-label'?: string;
}) {
  return (
    <TabsPrimitive.List aria-label={ariaLabel} className={cn(tabListClasses, className)}>
      {children}
    </TabsPrimitive.List>
  );
}

export interface TabsTriggerProps {
  value: string;
  children: ReactNode;
  /** Count shown after the label, e.g. number of items. */
  count?: number;
  disabled?: boolean;
  className?: string;
}

export function TabsTrigger({ value, children, count, disabled, className }: TabsTriggerProps) {
  return (
    <TabsPrimitive.Trigger
      value={value}
      disabled={disabled}
      className={cn(
        tabTriggerClasses,
        'data-[state=active]:border-accent data-[state=active]:text-ink disabled:pointer-events-none disabled:opacity-50',
        className,
      )}
    >
      {children}
      {count !== undefined ? (
        <span className="num text-xs font-normal text-ink-subtle">{count}</span>
      ) : null}
    </TabsPrimitive.Trigger>
  );
}

export function TabsContent({
  value,
  children,
  className,
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <TabsPrimitive.Content value={value} className={cn('focus-visible:outline-none', className)}>
      {children}
    </TabsPrimitive.Content>
  );
}
