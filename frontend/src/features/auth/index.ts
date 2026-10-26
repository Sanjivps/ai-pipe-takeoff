/** Sign-in, first-run setup, the account menu and the current user (`useAuth`, `useCanEdit`). */
export { AuthGate } from './AuthGate';
export {
  useAuth,
  useCanDeleteProjects,
  useCanEdit,
  useCurrentUser,
  type AuthContextValue,
} from './auth-context';
export { ROLE_DESCRIPTIONS, ROLE_LABELS, type AuthStatus, type AuthUser, type Role } from './api';
export { UserMenu } from './UserMenu';
