/** User management API (`/api/users`, admins only) and its TanStack Query hooks. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { apiFetch } from '@/api/client';
import type { Role } from '@/features/auth/api';

export interface UserOut {
  id: string;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  must_change_password: boolean;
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

export const userKeys = {
  all: ['users'] as const,
};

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
