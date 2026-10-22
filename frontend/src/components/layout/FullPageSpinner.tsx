import { DelayedSpinner } from '@/components/ui/Skeleton';

/** Centered spinner for the initial route load, shown only after 250 ms. */
export function FullPageSpinner({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="flex min-h-[50dvh] items-center justify-center">
      <DelayedSpinner size="md" label={label} />
    </div>
  );
}
