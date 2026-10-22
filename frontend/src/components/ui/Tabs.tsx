import * as TabsPrimitive from '@radix-ui/react-tabs';
import { useRef, type CSSProperties, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { useIndicator } from './use-indicator';

export const Tabs = TabsPrimitive.Root;

/** Classes shared with router-driven tabs (`NavTabs`) so both look identical. */
export const tabListClasses = 'group/tabs relative flex items-center gap-5 border-b border-line';
export const tabTriggerClasses =
  'focus-ring relative -mb-px inline-flex h-10 items-center gap-1.5 whitespace-nowrap rounded-t-sm border-b-2 border-transparent px-0.5 text-sm font-medium ' +
  'text-ink-muted transition-colors duration-fast ease-standard hover:text-ink [&_svg]:size-4 ' +
  // Once the sliding indicator is measured it replaces the active tab's own underline.
  'group-data-[indicator=ready]/tabs:border-transparent';
export const tabTriggerActiveClasses = 'border-accent text-ink';

/**
 * The sliding underline under the active tab (180 ms, ease-out). Render it inside the list
 * and pass the list's `data-indicator` from `ready`.
 */
export function TabIndicator({ style }: { style: CSSProperties | null }) {
  if (!style) return null;
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute -bottom-px left-0 h-0.5 rounded-full bg-accent duration-base ease-out"
      style={style}
    />
  );
}

export function TabsList({
  children,
  className,
  'aria-label': ariaLabel,
}: {
  children: ReactNode;
  className?: string;
  'aria-label'?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const indicator = useIndicator(ref, '[role=tab][data-state=active]');
  return (
    <TabsPrimitive.List
      ref={ref}
      aria-label={ariaLabel}
      data-indicator={indicator.ready ? 'ready' : undefined}
      className={cn(tabListClasses, className)}
    >
      {children}
      <TabIndicator style={indicator.style} />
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
    <TabsPrimitive.Content
      value={value}
      className={cn(
        'focus-visible:outline-none data-[state=active]:duration-fast data-[state=active]:animate-in data-[state=active]:fade-in-0',
        className,
      )}
    >
      {children}
    </TabsPrimitive.Content>
  );
}
