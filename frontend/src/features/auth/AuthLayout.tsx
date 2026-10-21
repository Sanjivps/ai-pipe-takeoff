import { useEffect, type ReactNode } from 'react';

/** Centered card used by the sign-in, first-run setup and new-password screens. */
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
    <main className="flex min-h-dvh flex-col items-center justify-center bg-canvas px-4 py-12">
      <div className="mb-6 flex flex-col items-center gap-1 text-center">
        <span className="text-xl font-semibold tracking-[-0.01em] text-ink">Estimator</span>
        <span className="text-sm text-ink-subtle">Pipe takeoff for plumbing &amp; mechanical</span>
      </div>
      <section
        aria-labelledby="auth-title"
        className="w-full max-w-sm rounded-md border border-line bg-surface p-6 shadow-xs"
      >
        <h1 id="auth-title" className="text-lg font-semibold text-ink">
          {title}
        </h1>
        {description ? <div className="mt-1 text-sm text-ink-muted">{description}</div> : null}
        <div className="mt-5">{children}</div>
      </section>
      {footer ? (
        <div className="mt-4 max-w-sm text-center text-xs text-ink-subtle">{footer}</div>
      ) : null}
    </main>
  );
}

/** Error line under a form (role=alert so screen readers announce it). */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p
      role="alert"
      className="rounded border border-danger/25 bg-danger-subtle px-3 py-2 text-sm text-danger-fg"
    >
      {children}
    </p>
  );
}
