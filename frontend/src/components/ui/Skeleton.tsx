import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';
import { useDelayedFlag } from '@/lib/motion';

import { Spinner } from './Spinner';

/**
 * Loading placeholder block shaped like the content it stands for. Size it with classes
 * (`h-4 w-32`). A slow, low-contrast shimmer; a static block under reduced motion.
 */
export function Skeleton({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div aria-hidden="true" className={cn('shimmer rounded', className)} {...rest} />;
}

/** A few lines of skeleton text. */
export function SkeletonText({ lines = 3, className }: { lines?: number; className?: string }) {
  return (
    <div aria-hidden="true" className={cn('flex flex-col gap-2', className)}>
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className={cn('h-3.5', i === lines - 1 ? 'w-2/3' : 'w-full')} />
      ))}
    </div>
  );
}

/**
 * Swap a skeleton for its content with a 120 ms fade, so loaded data doesn't pop in.
 * `loading` shows `skeleton`; afterwards `children` fades in once.
 */
export function Loaded({
  loading,
  skeleton,
  children,
  className,
}: {
  loading: boolean;
  skeleton: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  if (loading) return <div aria-busy="true">{skeleton}</div>;
  return <div className={cn('duration-fast animate-in fade-in-0', className)}>{children}</div>;
}

/**
 * Spinner for work of unknown shape, shown only after 250 ms so fast responses never flash.
 * Use a `Skeleton` instead when the shape of the result is known.
 */
export function DelayedSpinner({
  label = 'Loading',
  delay = 250,
  size = 'sm',
  className,
}: {
  label?: string;
  delay?: number;
  size?: 'xs' | 'sm' | 'md' | 'lg';
  className?: string;
}) {
  const shown = useDelayedFlag(true, delay);
  if (!shown) return <span role="status" aria-label={label} className="sr-only" />;
  return (
    <span
      className={cn('inline-flex text-ink-subtle duration-fast animate-in fade-in-0', className)}
    >
      <Spinner size={size} label={label} />
    </span>
  );
}
