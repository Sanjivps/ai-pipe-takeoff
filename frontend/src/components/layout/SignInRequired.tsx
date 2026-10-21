import { LockKeyhole, RotateCw } from 'lucide-react';
import { useEffect } from 'react';

import { Button } from '@/components/ui/Button';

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
    <main className="flex min-h-dvh items-center justify-center bg-canvas px-4 py-16">
      <div
        role="alert"
        className="flex w-full max-w-md flex-col items-start gap-4 rounded-md border border-line bg-surface p-6"
      >
        <span className="flex size-10 items-center justify-center rounded-md border border-line bg-subtle text-ink-muted">
          <LockKeyhole className="size-5" aria-hidden="true" />
        </span>
        <div className="flex flex-col gap-1.5">
          <h1 className="text-xl font-semibold text-ink">Sign-in required</h1>
          <p className="text-sm text-ink-muted">
            This takeoff workspace is password protected and the server didn’t accept this browser’s
            sign-in. Reload the page and enter the team password when your browser asks for it. Any
            user name works.
          </p>
          <p className="text-sm text-ink-subtle">
            Work saved before this message is safe. If your last change doesn’t show after you sign
            in, make it again.
          </p>
        </div>
        <Button variant="primary" leftIcon={<RotateCw />} onClick={() => window.location.reload()}>
          Reload page
        </Button>
      </div>
    </main>
  );
}
