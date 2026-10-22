import * as Menu from '@radix-ui/react-dropdown-menu';
import { Check } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { floatingMotion } from './motion-classes';
import { holdTooltipFor, triggerOf } from './tooltip-context';

export const DropdownMenu = Menu.Root;
export const DropdownMenuTrigger = Menu.Trigger;
export const DropdownMenuGroup = Menu.Group;
export const DropdownMenuRadioGroup = Menu.RadioGroup;

const itemBase =
  'relative flex h-8 cursor-default select-none items-center gap-2 rounded-sm px-2 text-sm outline-none ' +
  'data-[highlighted]:bg-muted data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0';
// Highlight is instant (menus are used constantly); only the menu itself animates.

export interface DropdownMenuContentProps {
  children: ReactNode;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'right' | 'bottom' | 'left';
  className?: string;
}

export function DropdownMenuContent({
  children,
  align = 'end',
  side = 'bottom',
  className,
}: DropdownMenuContentProps) {
  return (
    <Menu.Portal>
      <Menu.Content
        align={align}
        side={side}
        sideOffset={4}
        collisionPadding={8}
        // Focus goes back to the trigger: don't let that bring up the trigger's tooltip.
        onCloseAutoFocus={(event) => holdTooltipFor(triggerOf(event.target))}
        className={cn(
          'z-popover min-w-44 origin-[var(--radix-dropdown-menu-content-transform-origin)] rounded-md border border-line bg-surface p-1 text-ink shadow-popover',
          floatingMotion,
          className,
        )}
      >
        {children}
      </Menu.Content>
    </Menu.Portal>
  );
}

export interface DropdownMenuItemProps {
  children: ReactNode;
  onSelect?: (event: Event) => void;
  icon?: ReactNode;
  /**
   * Shortcut hint, e.g. `<Kbd combo="mod+d" />`. Shown only: it is left out of the item's
   * accessible name; give the key to assistive tech with `keyshortcuts`.
   */
  shortcut?: ReactNode;
  /** `aria-keyshortcuts` for the item, e.g. "Shift+?" or "Meta+D". */
  keyshortcuts?: string;
  disabled?: boolean;
  /** Destructive action styling. */
  danger?: boolean;
  className?: string;
}

export function DropdownMenuItem({
  children,
  onSelect,
  icon,
  shortcut,
  keyshortcuts,
  disabled,
  danger,
  className,
}: DropdownMenuItemProps) {
  return (
    <Menu.Item
      onSelect={onSelect}
      disabled={disabled}
      aria-keyshortcuts={keyshortcuts}
      className={cn(
        itemBase,
        danger ? 'text-danger-fg data-[highlighted]:bg-danger-subtle' : 'text-ink',
        className,
      )}
    >
      {icon ? (
        <span className={cn('flex', danger ? 'text-danger' : 'text-ink-subtle')}>{icon}</span>
      ) : null}
      <span className="flex-1 truncate">{children}</span>
      {shortcut ? (
        <span className="ml-6 flex text-ink-subtle" aria-hidden="true">
          {shortcut}
        </span>
      ) : null}
    </Menu.Item>
  );
}

export interface DropdownMenuCheckboxItemProps {
  children: ReactNode;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
}

export function DropdownMenuCheckboxItem({
  children,
  checked,
  onCheckedChange,
  disabled,
}: DropdownMenuCheckboxItemProps) {
  return (
    <Menu.CheckboxItem
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      onSelect={(e) => e.preventDefault()}
      className={cn(itemBase, 'pl-8 text-ink')}
    >
      <Menu.ItemIndicator className="absolute left-2 flex text-accent">
        <Check aria-hidden="true" />
      </Menu.ItemIndicator>
      {children}
    </Menu.CheckboxItem>
  );
}

export function DropdownMenuRadioItem({
  children,
  value,
  disabled,
}: {
  children: ReactNode;
  value: string;
  disabled?: boolean;
}) {
  return (
    <Menu.RadioItem value={value} disabled={disabled} className={cn(itemBase, 'pl-8 text-ink')}>
      <Menu.ItemIndicator className="absolute left-2 flex text-accent">
        <Check aria-hidden="true" />
      </Menu.ItemIndicator>
      {children}
    </Menu.RadioItem>
  );
}

export function DropdownMenuLabel({ children }: { children: ReactNode }) {
  return (
    <Menu.Label className="px-2 pb-1 pt-1.5 text-xs font-medium text-ink-subtle">
      {children}
    </Menu.Label>
  );
}

export function DropdownMenuSeparator() {
  return <Menu.Separator className="-mx-1 my-1 h-px bg-line" />;
}
