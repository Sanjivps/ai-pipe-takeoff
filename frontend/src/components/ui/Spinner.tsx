import { cn } from '@/lib/cn';

export interface SpinnerProps {
  size?: 'xs' | 'sm' | 'md' | 'lg';
  /** Accessible label; when omitted the spinner is decorative (aria-hidden). */
  label?: string;
  className?: string;
}

const sizes = { xs: 'size-3', sm: 'size-4', md: 'size-5', lg: 'size-8' } as const;

/** Indeterminate activity indicator. Inherits `currentColor`. */
export function Spinner({ size = 'sm', label, className }: SpinnerProps) {
  const svg = (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      className={cn('animate-spin', sizes[size], className)}
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
  if (!label) return svg;
  return (
    <span role="status" className="inline-flex items-center">
      {svg}
      <span className="sr-only">{label}</span>
    </span>
  );
}
