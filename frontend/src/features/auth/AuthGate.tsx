import { useEffect, useMemo, type ReactNode } from 'react';

import { setAccountSignIn, useSignInRequired } from '@/api/auth';
import { isApiError } from '@/api/client';
import { FullPageSpinner } from '@/components/layout/FullPageSpinner';
import { SignInRequired } from '@/components/layout/SignInRequired';

import { useAuthStatus, useLogout, type AuthStatus } from './api';
import { AuthContext, type AuthContextValue } from './auth-context';
import { AuthLayout } from './AuthLayout';
import { ChangePasswordForm } from './ChangePasswordForm';
import { LoginPage } from './LoginPage';
import { SetupForm } from './SetupForm';

/**
 * Decides what the app shows before any page: the first-run setup page, the sign-in page, the
 * "choose a new password" page, or the app itself (with `useAuth()` available to every page).
 *
 * Pages stay at their URL: when a session ends mid-work (any API call answers 401) the gate
 * swaps the pages for the sign-in form and, once signed in, shows the same page again with
 * fresh data. Unmounting the pages also stops their polling while signed out.
 *
 * The server enforces every rule; if the status can't be read (an older server, offline) the
 * app is shown as before and the server's answers decide.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const status = useAuthStatus();
  const sessionEnded = useSignInRequired();
  const data = status.data;
  const usesAccounts = data?.mode === 'accounts' || data?.mode === 'setup';

  useEffect(() => {
    setAccountSignIn(usesAccounts);
  }, [usesAccounts]);
  useEffect(() => () => setAccountSignIn(false), []);

  const value = useMemo<AuthContextValue | null>(() => (data ? contextFor(data) : null), [data]);

  if (status.isPending) return <FullPageSpinner label="Loading" />;
  if (status.isError) {
    // Behind the legacy shared password the browser asks for it on reload.
    if (isApiError(status.error) && status.error.isUnauthorized) return <SignInRequired />;
    return <>{children}</>;
  }
  if (!data || !value) return <>{children}</>;

  if (data.mode === 'setup') {
    return (
      <AuthLayout
        title="Set up Estimator"
        documentTitle="Set up"
        description="Create the first admin account. You’ll add your team after you sign in."
      >
        <SetupForm />
      </AuthLayout>
    );
  }
  if (data.mode === 'accounts' && data.auth_required && (!data.user || sessionEnded)) {
    return <LoginPage expired={sessionEnded} email={sessionEnded ? data.user?.email : undefined} />;
  }
  if (data.user?.must_change_password && !sessionEnded) {
    return <ChooseOwnPassword />;
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** After signing in with a temporary password (new account or admin reset). */
function ChooseOwnPassword() {
  const logout = useLogout();
  return (
    <AuthLayout
      title="Choose a new password"
      description="You signed in with a temporary password. Choose your own to continue."
      footer={
        <>
          Not you?{' '}
          <button
            type="button"
            className="focus-ring rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline"
            onClick={() => logout.mutate()}
          >
            Sign out
          </button>
        </>
      }
    >
      <ChangePasswordForm currentLabel="Temporary password" submitLabel="Save and continue" />
    </AuthLayout>
  );
}

function contextFor(status: AuthStatus): AuthContextValue {
  const user = status.user;
  return {
    status,
    user,
    isAdmin: user?.role === 'admin',
    canEdit: user ? user.role !== 'viewer' : true,
  };
}
