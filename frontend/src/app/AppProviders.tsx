import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import { createQueryClient } from '@/api/queryClient';
import { BreadcrumbsProvider } from '@/components/layout/BreadcrumbsProvider';
import { ToastProvider } from '@/components/ui/Toast';
import { toast } from '@/components/ui/toast-store';
import { TooltipProvider } from '@/components/ui/Tooltip';

export interface AppProvidersProps {
  children: ReactNode;
  /** Inject a client (tests); otherwise one is created with app defaults. */
  queryClient?: QueryClient;
}

/** Everything a page needs that isn't the router: data cache, tooltips, toasts, breadcrumbs. */
export function AppProviders({ children, queryClient }: AppProvidersProps) {
  const [client] = useState(
    () =>
      queryClient ??
      createQueryClient({ onMutationError: (title, detail) => toast.error(title, detail) }),
  );
  return (
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <BreadcrumbsProvider>
          <ToastProvider>{children}</ToastProvider>
        </BreadcrumbsProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
