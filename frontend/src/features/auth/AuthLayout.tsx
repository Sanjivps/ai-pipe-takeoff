import { CircleAlert } from 'lucide-react';
import { useEffect, type ReactNode } from 'react';

import { Logo } from '@/components/layout/Logo';

/**
 * Sign-in, first-run setup and choose-password screens: the product lockup and one card,
 * anchored near the top so validation messages push content down instead of re-centering it.
 */
export function AuthLayout({
  title,
  description,
  documentTitle,
  children,
  footer,
}: {
  title: string;
  description?: ReactNode;
  /** Browser tab title (defaults to `title`). */
  documentTitle?: string;
  children: ReactNode;
  /** Small line under the card ("Forgot your password? …"). */
  footer?: ReactNode;
}) {
  useEffect(() => {
    const previous = document.title;
    document.title = `${documentTitle ?? title} – Estimator`;
    return () => {
      document.title = previous;
    };
  }, [documentTitle, title]);

  return (
    <main className="flex min-h-dvh flex-col items-center bg-canvas px-4 pb-8 pt-[max(40px,11vh)]">
      <div className="flex w-full max-w-[400px] flex-1 flex-col duration-slow ease-out animate-in fade-in-0 slide-in-from-bottom-1">
        <div className="mb-8 flex justify-center">
          <Logo size="lg" />
        </div>
        <section
          aria-labelledby="auth-title"
          className="rounded-lg border border-line bg-surface px-6 py-7 shadow-sm sm:px-8"
        >
          <h1 id="auth-title" className="text-3xl font-semibold text-ink">
            {title}
          </h1>
          {description ? (
            <div className="mt-1.5 text-sm leading-5 text-ink-muted">{description}</div>
          ) : null}
          <div className="mt-6">{children}</div>
        </section>
        {footer ? <div className="mt-5 text-center text-sm text-ink-muted">{footer}</div> : null}
      </div>
      <p className="mt-10 text-xs text-ink-subtle">
        Pipe takeoff for plumbing and mechanical drawings
      </p>
    </main>
  );
}

/** Form-level error (a wrong password, a server refusal), announced to screen readers. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p
      role="alert"
      className="flex items-start gap-2 rounded border border-danger/25 bg-danger-subtle px-3 py-2 text-sm text-danger-fg duration-fast animate-in fade-in-0 slide-in-from-top-0.5"
    >
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}
