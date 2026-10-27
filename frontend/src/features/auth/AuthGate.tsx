import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { setAccountSignIn, useSignInRequired } from '@/api/auth';
import { isApiError } from '@/api/client';
import { FullPageSpinner } from '@/components/layout/FullPageSpinner';
import { markAuthTransition } from '@/components/layout/route-context';
import { SignInRequired } from '@/components/layout/SignInRequired';

import { temporaryPasswordFor, useAuthStatus, useLogout, type AuthStatus } from './api';
import { AuthContext, type AuthContextValue } from './auth-context';
import { AuthLayout } from './AuthLayout';
import { ChangePasswordForm } from './ChangePasswordForm';
import { LoginPage } from './LoginPage';
import { MIN_PASSWORD_LENGTH } from './passwordRules';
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
  // An auth screen was shown: when the app replaces it at the same URL, the route announcer
  // reads the page and focuses its heading (set during render, before the app's effects run).
  const shownAuthScreen = useRef(false);

  if (status.isPending) return <FullPageSpinner label="Loading" />;
  if (status.isError) {
    // Behind the legacy shared password the browser asks for it on reload.
    if (isApiError(status.error) && status.error.isUnauthorized) return <SignInRequired />;
    return <>{children}</>;
  }
  if (!data || !value) return <>{children}</>;

  if (data.mode === 'setup') {
    shownAuthScreen.current = true;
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
    shownAuthScreen.current = true;
    return <LoginPage expired={sessionEnded} email={sessionEnded ? data.user?.email : undefined} />;
  }
  if (data.user?.must_change_password && !sessionEnded) {
    shownAuthScreen.current = true;
    return (
      <ChooseOwnPassword
        userId={data.user.id}
        policy={data.user.password_change_reason === 'policy'}
        minLength={data.password_min_length}
      />
    );
  }
  if (shownAuthScreen.current) {
    shownAuthScreen.current = false;
    markAuthTransition();
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/**
 * After signing in with a temporary password (new account or admin reset), or with one that no
 * longer meets the install's password rules (`policy`: too short, or a common password).
 * Straight after sign-in the password is still at hand, so only the new one is asked for; after
 * a reload it is asked for again.
 */
function ChooseOwnPassword({
  userId,
  policy,
  minLength,
}: {
  userId: string;
  policy: boolean;
  minLength?: number;
}) {
  const logout = useLogout();
  // Read once: the form keeps it while the page is open.
  const [known] = useState(() => temporaryPasswordFor(userId));
  const rules = `at least ${minLength ?? MIN_PASSWORD_LENGTH} characters, and not a common or leaked password`;
  return (
    <AuthLayout
      title="Choose a new password"
      description={
        policy
          ? `Your password no longer meets this workspace’s password rules (${rules}). Choose a new one to continue.`
          : 'You signed in with a temporary password. Choose your own to continue.'
      }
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
      <ChangePasswordForm
        knownCurrent={known}
        currentLabel={policy ? 'Current password' : 'Temporary password'}
        submitLabel="Save and continue"
      />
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
    canDeleteProjects: user ? user.role === 'admin' : true,
  };
}
