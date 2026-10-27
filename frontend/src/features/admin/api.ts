/** User management API (`/api/users`, admins only) and its TanStack Query hooks. */
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query';

import { apiFetch } from '@/api/client';
import type { PasswordChangeReason, Role } from '@/features/auth/api';
import type { AuditEventOut } from '@/features/history/types';

export interface UserOut {
  id: string;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  must_change_password: boolean;
  /** `temporary` (set by an admin) or `policy` (no longer meets the password rules). */
  password_change_reason?: PasswordChangeReason | null;
  /** Locked after repeated failed sign-ins until this time; a password reset unlocks it. */
  locked_until: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface UserCreate {
  email: string;
  name: string;
  role: Role;
  /** Omit to have the server generate a temporary password. */
  password?: string;
}

export interface UserUpdate {
  name?: string;
  role?: Role;
  active?: boolean;
  reset_password?: boolean;
  password?: string;
}

export interface UserResult {
  user: UserOut;
  /** Shown once after a create or reset; give it to the user. */
  temporary_password: string | null;
}

const enc = encodeURIComponent;

export const listUsers = (signal?: AbortSignal) => apiFetch<UserOut[]>('/users', { signal });
export const createUser = (body: UserCreate) =>
  apiFetch<UserResult>('/users', { method: 'POST', body });
export const updateUser = (userId: string, body: UserUpdate) =>
  apiFetch<UserResult>(`/users/${enc(userId)}`, { method: 'PATCH', body });
export const deactivateUser = (userId: string) =>
  apiFetch<void>(`/users/${enc(userId)}`, { method: 'DELETE' });

/** What the install-wide activity shows: everything, or one kind. */
export type ActivityKind = 'all' | 'accounts' | 'sign_ins' | 'projects';

/**
 * Install-wide activity, newest first: account changes (added, role, password reset,
 * deactivated…), sign-ins (signed in / out, failed, locked) and deleted projects.
 */
export const listAccountHistory = (
  page: { limit?: number; before?: number | null; kind?: ActivityKind } = {},
  signal?: AbortSignal,
) =>
  apiFetch<AuditEventOut[]>('/users/history', {
    query: {
      limit: page.limit ?? ACCOUNT_HISTORY_PAGE,
      before: page.before ?? undefined,
      kind: page.kind && page.kind !== 'all' ? page.kind : undefined,
    },
    signal,
  });

export const ACCOUNT_HISTORY_PAGE = 20;

/** Every key starts with `users`, so a change to any account refreshes the history too. */
export const userKeys = {
  all: ['users'] as const,
  history: ['users', 'history'] as const,
};

export function useAccountHistory(enabled = true, kind: ActivityKind = 'all') {
  return useInfiniteQuery<
    AuditEventOut[],
    Error,
    InfiniteData<AuditEventOut[], number | null>,
    readonly unknown[],
    number | null
  >({
    queryKey: [...userKeys.history, kind],
    queryFn: ({ pageParam, signal }) => listAccountHistory({ before: pageParam, kind }, signal),
    initialPageParam: null,
    getNextPageParam: (last) =>
      last.length < ACCOUNT_HISTORY_PAGE ? undefined : (last[last.length - 1]?.id ?? undefined),
    enabled,
  });
}

export function useUsers(enabled = true) {
  return useQuery({
    queryKey: userKeys.all,
    queryFn: ({ signal }) => listUsers(signal),
    enabled,
  });
}

export function useCreateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: createUser,
    meta: { silent: true },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: userKeys.all }),
  });
}

export function useUpdateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: UserUpdate & { id: string }) => updateUser(id, body),
    meta: { errorMessage: 'Couldn’t update the user' },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: userKeys.all }),
  });
}

export function useDeactivateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: deactivateUser,
    meta: { errorMessage: 'Couldn’t deactivate the user' },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: userKeys.all }),
  });
}
