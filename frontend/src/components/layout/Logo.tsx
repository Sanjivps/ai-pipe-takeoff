import { cn } from '@/lib/cn';

/**
 * Product mark: a pipe elbow with its two fitting collars, white on the accent. Pair with
 * the wordmark in the top bar and on the sign-in screens (`<Logo withWordmark />`).
 */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={cn('size-6 shrink-0', className)}
      fill="none"
    >
      <rect width="32" height="32" rx="8" fill="rgb(var(--accent))" />
      <path
        d="M10.5 23.5V16a5.5 5.5 0 0 1 5.5-5.5h7.5"
        stroke="#fff"
        strokeWidth="3.25"
        strokeLinecap="round"
      />
      <path d="M23.5 7.25v6.5M7.25 23.5h6.5" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

export function Logo({
  withWordmark = true,
  size = 'md',
  className,
}: {
  withWordmark?: boolean;
  size?: 'md' | 'lg';
  className?: string;
}) {
  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      <LogoMark className={size === 'lg' ? 'size-8' : 'size-6'} />
      {withWordmark ? (
        <span
          className={cn(
            'font-semibold tracking-[-0.015em] text-ink',
            size === 'lg' ? 'text-xl' : 'text-[15px]',
          )}
        >
          Estimator
        </span>
      ) : null}
    </span>
  );
}
