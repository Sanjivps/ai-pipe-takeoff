import { useRef, type ReactNode } from 'react';
import { NavLink } from 'react-router-dom';

import {
  TabIndicator,
  tabListClasses,
  tabTriggerActiveClasses,
  tabTriggerClasses,
} from '@/components/ui/Tabs';
import { useIndicator } from '@/components/ui/use-indicator';
import { cn } from '@/lib/cn';

export interface NavTabItem {
  /** Relative or absolute route path. */
  to: string;
  label: ReactNode;
  icon?: ReactNode;
  /** Count shown after the label. */
  count?: number;
  /** Small status mark after the label (e.g. a dot or `CountBadge` for "needs review"). */
  badge?: ReactNode;
  /** Match the path exactly (default false: nested paths keep the tab active). */
  end?: boolean;
}

/**
 * Route-driven tabs (same look as `<Tabs>`), e.g. Sheets | Takeoff | Settings. Tabs are routes,
 * so they are bookmarkable and Back works. The underline slides to the active tab.
 */
export function NavTabs({
  items,
  className,
  'aria-label': ariaLabel = 'Sections',
}: {
  items: NavTabItem[];
  className?: string;
  'aria-label'?: string;
}) {
  const ref = useRef<HTMLElement>(null);
  const indicator = useIndicator(ref, '[aria-current=page]');
  return (
    <nav
      ref={ref}
      aria-label={ariaLabel}
      data-indicator={indicator.ready ? 'ready' : undefined}
      className={cn(tabListClasses, className)}
    >
      {items.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          className={({ isActive }) => cn(tabTriggerClasses, isActive && tabTriggerActiveClasses)}
        >
          {item.icon}
          {item.label}
          {item.count !== undefined ? (
            <span className="num text-xs font-normal text-ink-subtle">{item.count}</span>
          ) : null}
          {item.badge}
        </NavLink>
      ))}
      <TabIndicator style={indicator.style} />
    </nav>
  );
}
