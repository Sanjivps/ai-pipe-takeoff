/**
 * Sign-in API (`/api/auth/*`, docs/API.md > Accounts) and its TanStack Query hooks.
 *
 * These calls don't go through `apiFetch`: a 401 from `/auth/login` means "wrong password",
 * not "session ended", so it must not flip the app into its signed-out state.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { resetSignInRequired, takeLostChange } from '@/api/auth';
import { ApiError, apiUrl, errorDetailFromBody, NETWORK_ERROR_DETAIL } from '@/api/client';
import { toast } from '@/components/ui';

export type Role = 'admin' | 'estimator' | 'viewer';
export type AuthMode = 'open' | 'password' | 'setup' | 'accounts';

export interface AuthUser {
  id: string;
  email: string;
  name: string;
  role: Role;
  must_change_password: boolean;
  /**
   * Why the password must change: `temporary` (an admin set it) or `policy` (it no longer meets
   * the install's password rules). Absent from older servers: treated as `temporary`.
   */
  password_change_reason?: PasswordChangeReason | null;
}

export type PasswordChangeReason = 'temporary' | 'policy';

export interface AuthStatus {
  /**
   * `accounts`: user accounts exist. `setup`: sign-in required but no account yet (first-run
   * setup). `password`: legacy shared APP_PASSWORD. `open`: no sign-in (local install).
   */
  mode: AuthMode;
  auth_required: boolean;
  setup_required: boolean;
  user: AuthUser | null;
  /** Shortest password the server accepts (`PASSWORD_MIN_LENGTH`; absent from older servers). */
  password_min_length?: number;
}

export interface LoginBody {
  email: string;
  password: string;
}

export interface SetupBody {
  email: string;
  name: string;
  password: string;
}

export interface PasswordChangeBody {
  current_password: string;
  new_password: string;
}

export const ROLE_LABELS: Record<Role, string> = {
  admin: 'Admin',
  estimator: 'Estimator',
  viewer: 'View only',
};

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  admin: 'Everything, plus managing users.',
  estimator: 'Add drawings, review and edit takeoffs, approve, export.',
  viewer: 'Read and export only. Can’t make changes.',
};

async function authRequest<T>(path: string, method: 'GET' | 'POST', body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(apiUrl(path), {
      method,
      credentials: 'same-origin',
      headers: {
        Accept: 'application/json',
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    throw new ApiError(0, NETWORK_ERROR_DETAIL, error);
  }
  const text = response.status === 204 ? '' : await response.text();
  let parsed: unknown = undefined;
  if (text) {
    try {
      parsed = JSON.parse(text) as unknown;
    } catch {
      parsed = text;
    }
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      errorDetailFromBody(response.status, parsed, response.statusText),
      parsed,
    );
  }
  return parsed as T;
}

export const getAuthStatus = () => authRequest<AuthStatus>('/auth/status', 'GET');
export const login = (body: LoginBody) => authRequest<AuthUser>('/auth/login', 'POST', body);
export const logout = () => authRequest<void>('/auth/logout', 'POST');
export const setupFirstAdmin = (body: SetupBody) =>
  authRequest<AuthUser>('/auth/setup', 'POST', body);
export const changePassword = (body: PasswordChangeBody) =>
  authRequest<void>('/auth/password', 'POST', body);

export const authKeys = {
  status: ['auth', 'status'] as const,
};

/** How this install signs in, and who is signed in. Fetched once; refreshed after sign-in changes. */
export function useAuthStatus() {
  return useQuery({
    queryKey: authKeys.status,
    queryFn: getAuthStatus,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

/** Signed in (login or first-run setup): store the user, forget the "session ended" state and
 * refetch everything the previous session may have left stale. */
function useSignedIn() {
  const queryClient = useQueryClient();
  return async (user: AuthUser) => {
    const previous = queryClient.getQueryData<AuthStatus>(authKeys.status);
    // Show the app right away; the status refetch below confirms the server's view (e.g. that
    // sign-in is now required after first-run setup on an open install).
    queryClient.setQueryData<AuthStatus>(authKeys.status, {
      mode: 'accounts',
      auth_required: previous?.mode === 'accounts' ? previous.auth_required : true,
      setup_required: false,
      user,
      password_min_length: previous?.password_min_length,
    });
    resetSignInRequired();
    const lost = takeLostChange();
    if (lost) {
      toast.warning(
        'Your last change wasn’t saved',
        `Your session ended before it reached the server (${lost}). Make it again.`,
        { duration: 12_000 },
      );
    }
    await queryClient.invalidateQueries();
  };
}

/**
 * The temporary password just used to sign in, kept in memory only (never stored) so the
 * "Choose a new password" page that follows doesn't ask for it again. For that user, for a
 * few minutes, and forgotten once used, on sign-out or on reload.
 */
let temporary: { userId: string; password: string; at: number } | null = null;
const TEMPORARY_KEPT_MS = 10 * 60_000;

/** The temporary password this user just signed in with, if it is still at hand. */
export function temporaryPasswordFor(userId: string | undefined): string | null {
  if (!temporary || !userId || temporary.userId !== userId) return null;
  if (Date.now() - temporary.at > TEMPORARY_KEPT_MS) {
    temporary = null;
    return null;
  }
  return temporary.password;
}

export function forgetTemporaryPassword() {
  temporary = null;
}

export function useLogin() {
  const signedIn = useSignedIn();
  return useMutation({
    mutationFn: login,
    meta: { silent: true },
    onSuccess: (user: AuthUser, body: LoginBody) => {
      temporary = user.must_change_password
        ? { userId: user.id, password: body.password, at: Date.now() }
        : null;
      return signedIn(user);
    },
  });
}

export function useSetupFirstAdmin() {
  const signedIn = useSignedIn();
  return useMutation({
    mutationFn: setupFirstAdmin,
    meta: { silent: true },
    onSuccess: signedIn,
  });
}

/**
 * Sign out. `onSignedOut` runs before the sign-in page replaces the app (the caller may be
 * unmounted by then, so it is not a `mutate` callback): the top-bar menu uses it to go back to
 * Projects, so the next person to sign in doesn't land on the page the last one left open.
 */
export function useLogout({ onSignedOut }: { onSignedOut?: () => void } = {}) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: logout,
    meta: { errorMessage: 'Couldn’t sign out' },
    onSuccess: () => {
      forgetTemporaryPassword();
      onSignedOut?.();
      const previous = queryClient.getQueryData<AuthStatus>(authKeys.status);
      // Drop everything the signed-in user could see before showing the sign-in page (the
      // status query stays: the gate is subscribed to it).
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== authKeys.status[0],
      });
      queryClient.getMutationCache().clear();
      queryClient.setQueryData<AuthStatus>(authKeys.status, {
        mode: previous?.mode ?? 'accounts',
        auth_required: previous?.auth_required ?? true,
        setup_required: previous?.setup_required ?? false,
        user: null,
      });
      return queryClient.invalidateQueries({ queryKey: authKeys.status });
    },
  });
}

export function useChangePassword() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: changePassword,
    meta: { silent: true },
    onSuccess: () => {
      forgetTemporaryPassword();
      queryClient.setQueryData<AuthStatus>(authKeys.status, (status) =>
        status?.user
          ? {
              ...status,
              user: { ...status.user, must_change_password: false, password_change_reason: null },
            }
          : status,
      );
    },
  });
}
