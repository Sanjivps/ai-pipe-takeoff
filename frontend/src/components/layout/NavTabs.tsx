import type { ReactNode } from 'react';
import { NavLink } from 'react-router-dom';

import { tabListClasses, tabTriggerActiveClasses, tabTriggerClasses } from '@/components/ui/Tabs';
import { cn } from '@/lib/cn';

export interface NavTabItem {
  /** Relative or absolute route path. */
  to: string;
  label: ReactNode;
  icon?: ReactNode;
  /** Count shown after the label. */
  count?: number;
  /** Match the path exactly (default false: nested paths keep the tab active). */
  end?: boolean;
}

/** Route-driven tabs (same look as `<Tabs>`), e.g. Sheets | Takeoff | Settings. */
export function NavTabs({
  items,
  className,
  'aria-label': ariaLabel = 'Sections',
}: {
  items: NavTabItem[];
  className?: string;
  'aria-label'?: string;
}) {
  return (
    <nav aria-label={ariaLabel} className={cn(tabListClasses, className)}>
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
        </NavLink>
      ))}
    </nav>
  );
}
