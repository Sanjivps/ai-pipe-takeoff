import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { LucideProvider } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { useAccountSignIn, useSignInRequired } from '@/api/auth';
import { createQueryClient } from '@/api/queryClient';
import { BreadcrumbsProvider } from '@/components/layout/BreadcrumbsProvider';
import { SignInRequired } from '@/components/layout/SignInRequired';
import { ToastProvider } from '@/components/ui/Toast';
import { toast } from '@/components/ui/toast-store';
import { TooltipProvider } from '@/components/ui/Tooltip';

export interface AppProvidersProps {
  children: ReactNode;
  /** Inject a client (tests); otherwise one is created with app defaults. */
  queryClient?: QueryClient;
}

/**
 * Everything a page needs that isn't the router: data cache, icon defaults, tooltips, toasts,
 * breadcrumbs.
 *
 * Once the server refuses a request for a missing password (401), the pages are replaced by
 * the "sign-in required" screen. Unmounting them stops every poll, so the browser doesn't
 * keep re-opening its password prompt.
 */
export function AppProviders({ children, queryClient }: AppProvidersProps) {
  const [client] = useState(
    () =>
      queryClient ??
      createQueryClient({ onMutationError: (title, detail) => toast.error(title, detail) }),
  );
  const signInRequired = useSignInRequired();
  // With user accounts the sign-in page (features/auth/AuthGate, inside `children`) handles a 401.
  const accountSignIn = useAccountSignIn();
  return (
    <QueryClientProvider client={client}>
      {/* Icons: 1.75 stroke sits closer to Inter's stems than lucide's default 2. */}
      <LucideProvider strokeWidth={1.75}>
        <TooltipProvider>
          <BreadcrumbsProvider>
            <ToastProvider>
              {signInRequired && !accountSignIn ? <SignInRequired /> : children}
            </ToastProvider>
          </BreadcrumbsProvider>
        </TooltipProvider>
      </LucideProvider>
    </QueryClientProvider>
  );
}
