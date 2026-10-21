import { Spinner } from '@/components/ui/Spinner';

/** Centered spinner for the initial route load. */
export function FullPageSpinner({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="flex min-h-[50dvh] items-center justify-center text-ink-subtle">
      <Spinner size="md" label={label} />
    </div>
  );
}
