import { Construction } from 'lucide-react';

import { EmptyState } from '@/components/ui/EmptyState';

/** Temporary body for routes whose feature is not built yet. */
export function ComingSoon({ title, description }: { title: string; description?: string }) {
  return (
    <EmptyState
      icon={<Construction />}
      title={title}
      description={description ?? 'Coming soon.'}
      className="rounded-md border border-dashed border-line-strong bg-surface"
    />
  );
}
