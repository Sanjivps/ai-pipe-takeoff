import { LockKeyhole, RotateCw } from 'lucide-react';
import { useEffect } from 'react';

import { Button } from '@/components/ui/Button';

import { Logo } from './Logo';

/**
 * Shown in place of every page once the server answers 401 (an install protected with
 * `APP_PASSWORD` and a browser that isn't signed in). Rendered outside the router, so it has
 * no links; reloading the page makes the browser ask for the password again.
 */
export function SignInRequired() {
  useEffect(() => {
    const previous = document.title;
    document.title = 'Sign-in required – Estimator';
    return () => {
      document.title = previous;
    };
  }, []);

  return (
    <main className="flex min-h-dvh flex-col items-center bg-canvas px-4 pb-8 pt-[max(40px,11vh)]">
      <div className="mb-8 flex justify-center">
        <Logo size="lg" />
      </div>
      <div
        role="alert"
        className="flex w-full max-w-[400px] flex-col gap-4 rounded-lg border border-line bg-surface px-6 py-7 shadow-sm duration-slow animate-in fade-in-0 sm:px-8"
      >
        <span className="flex size-9 items-center justify-center rounded-md border border-line bg-subtle text-ink-muted">
          <LockKeyhole className="size-4" aria-hidden="true" />
        </span>
        <div className="flex flex-col gap-1.5">
          <h1 className="text-xl font-semibold text-ink">Sign-in required</h1>
          <p className="text-sm text-ink-muted">
            This workspace is password protected. Reload the page and enter the team password when
            your browser asks. Any user name works.
          </p>
          <p className="text-sm text-ink-muted">
            Your saved work is safe. If your last change is missing after you sign in, make it
            again.
          </p>
        </div>
        <Button
          variant="primary"
          size="lg"
          leftIcon={<RotateCw />}
          onClick={() => window.location.reload()}
        >
          Reload page
        </Button>
      </div>
    </main>
  );
}
