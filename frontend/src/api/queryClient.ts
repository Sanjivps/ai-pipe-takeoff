/**
 * QueryClient factory with the app's defaults:
 * - no retries for 4xx (the request is wrong, retrying won't help), up to 2 for network/5xx;
 * - no refetch on window focus (sheet details can be large; we invalidate precisely instead);
 * - every failed mutation is reported through `onMutationError` (the app shows a toast)
 *   unless the mutation sets `meta: { silent: true }`. Hooks set `meta.errorMessage` as the
 *   toast title, e.g. "Couldn’t save the pipe". A 401 is not toasted: the app shows its
 *   "sign-in required" screen instead (see `./auth`), and with user accounts the change is
 *   remembered so the sign-in page and the first toast after signing in say it wasn't saved.
 */
import { MutationCache, QueryClient } from '@tanstack/react-query';

import { isAccountSignIn, reportLostChange } from './auth';
import { isApiError } from './client';

export interface AppMutationMeta extends Record<string, unknown> {
  /** Toast title shown when the mutation fails. */
  errorMessage?: string;
  /** Suppress the global error toast (the caller handles the error itself). */
  silent?: boolean;
}

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: AppMutationMeta;
  }
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

/** Retry policy: never for client errors or aborts, at most twice otherwise. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (isAbortError(error)) return false;
  if (isApiError(error) && error.isClientError) return false;
  return failureCount < 2;
}

/** Message for a failed request, suitable for UI text. */
export function errorMessage(error: unknown): string {
  if (isApiError(error)) return error.detail;
  if (error instanceof Error && error.message) return error.message;
  return 'Something went wrong. Try again.';
}

export interface CreateQueryClientOptions {
  onMutationError?: (title: string, detail: string) => void;
}

export function createQueryClient({ onMutationError }: CreateQueryClientOptions = {}): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        refetchOnWindowFocus: false,
        retry: shouldRetry,
        retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 8000),
      },
      mutations: { retry: false },
    },
    mutationCache: new MutationCache({
      onError: (error, _variables, _context, mutation) => {
        if (mutation.meta?.silent || isAbortError(error)) return;
        if (isApiError(error) && error.isUnauthorized) {
          // The session ended: the sign-in page replaces the app. Remember what was not
          // saved so the user is told to make it again (accounts; APP_PASSWORD reloads).
          if (isAccountSignIn()) reportLostChange(mutation.meta?.errorMessage);
          return;
        }
        if (!onMutationError) return;
        onMutationError(
          mutation.meta?.errorMessage ?? 'Couldn’t save changes',
          errorMessage(error),
        );
      },
    }),
  });
}
