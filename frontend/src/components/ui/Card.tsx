import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  /** Hover lift for clickable cards (border darkens, faint shadow, 120 ms). */
  interactive?: boolean;
}

/**
 * Bordered surface, 8px radius, no shadow. Use for grouped content; avoid nesting cards
 * (inside a card, separate groups with a hairline or spacing instead).
 */
export function Card({ className, interactive = false, ...rest }: CardProps) {
  return (
    <div
      className={cn(
        'rounded-md border border-line bg-surface',
        interactive &&
          'transition-[border-color,box-shadow] duration-fast ease-standard hover:border-line-strong hover:shadow-sm',
        className,
      )}
      {...rest}
    />
  );
}

export interface CardHeaderProps extends Omit<HTMLAttributes<HTMLDivElement>, 'title'> {
  title: ReactNode;
  description?: ReactNode;
  /** Right-aligned actions (buttons, menus). */
  actions?: ReactNode;
  /** Heading level for the title (default h3). */
  as?: 'h2' | 'h3' | 'h4';
}

export function CardHeader({
  title,
  description,
  actions,
  as: Heading = 'h3',
  className,
  ...rest
}: CardHeaderProps) {
  return (
    <div
      className={cn(
        'flex items-start justify-between gap-4 border-b border-line px-4 py-3',
        className,
      )}
      {...rest}
    >
      <div className="min-w-0">
        <Heading className="truncate text-base font-semibold text-ink">{title}</Heading>
        {description ? <p className="mt-0.5 text-sm text-ink-muted">{description}</p> : null}
      </div>
      {actions ? <div className="-my-0.5 flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function CardBody({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('p-4', className)} {...rest} />;
}

export function CardFooter({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        'flex items-center justify-end gap-2 rounded-b-md border-t border-line bg-subtle px-4 py-3',
        className,
      )}
      {...rest}
    />
  );
}
