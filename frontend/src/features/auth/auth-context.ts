import { createContext, useContext } from 'react';

import type { AuthStatus, AuthUser } from './api';

export interface AuthContextValue {
  status: AuthStatus;
  /** Signed-in user; null on an install without accounts (or with sign-in optional). */
  user: AuthUser | null;
  isAdmin: boolean;
  /** False for view-only accounts (the server refuses their changes anyway). */
  canEdit: boolean;
  /** Deleting a project is for admins (anyone on an install without accounts). */
  canDeleteProjects: boolean;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

/** Sign-in state from `AuthGate`; null outside it (tests that render pages directly). */
export function useAuth(): AuthContextValue | null {
  return useContext(AuthContext);
}

export function useCurrentUser(): AuthUser | null {
  return useContext(AuthContext)?.user ?? null;
}

/**
 * Whether the person using the app may change things. Use it to hide or disable edit
 * controls for view-only accounts; true when there is no sign-in at all.
 */
export function useCanEdit(): boolean {
  return useContext(AuthContext)?.canEdit ?? true;
}

/** Whether the person may delete projects (admins; true when there is no sign-in at all). */
export function useCanDeleteProjects(): boolean {
  return useContext(AuthContext)?.canDeleteProjects ?? true;
}
