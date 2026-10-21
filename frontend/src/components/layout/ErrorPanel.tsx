import { AlertTriangle, RotateCw } from 'lucide-react';
import { Link } from 'react-router-dom';

import { Button } from '@/components/ui/Button';
import { buttonClasses } from '@/components/ui/button-styles';

export interface ErrorPanelProps {
  title?: string;
  error?: unknown;
  /** Re-render the failed area; when omitted, offers a full page reload. */
  onRetry?: () => void;
  /** Show a link back to the projects list. */
  showHomeLink?: boolean;
}

function describe(error: unknown): string | null {
  if (!error) return null;
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  try {
    return JSON.stringify(error);
  } catch {
    return 'Unknown error';
  }
}

/** Inline "this part failed" state with recovery actions. */
export function ErrorPanel({
  title = 'This page couldn’t be displayed',
  error,
  onRetry,
  showHomeLink = true,
}: ErrorPanelProps) {
  const message = describe(error);
  return (
    <div
      role="alert"
      className="mx-auto flex max-w-lg flex-col items-center gap-3 px-6 py-16 text-center"
    >
      <span className="flex size-11 items-center justify-center rounded-md border border-line bg-surface text-warning">
        <AlertTriangle className="size-5" aria-hidden="true" />
      </span>
      <h2 className="text-lg font-semibold text-ink">{title}</h2>
      {message ? (
        <p className="max-w-full break-words rounded bg-muted px-3 py-2 text-left text-sm text-ink-muted">
          {message}
        </p>
      ) : null}
      <div className="mt-1 flex items-center gap-2">
        <Button
          variant="primary"
          leftIcon={<RotateCw />}
          onClick={() => (onRetry ? onRetry() : window.location.reload())}
        >
          {onRetry ? 'Try again' : 'Reload page'}
        </Button>
        {showHomeLink ? (
          <Link to="/" className={buttonClasses({ variant: 'secondary' })}>
            Go to projects
          </Link>
        ) : null}
      </div>
    </div>
  );
}
