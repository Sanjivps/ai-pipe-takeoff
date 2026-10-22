import { Check, Copy, RotateCw, TriangleAlert } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { isApiError } from '@/api/client';
import { Button } from '@/components/ui/Button';
import { buttonClasses } from '@/components/ui/button-styles';

export interface ErrorPanelProps {
  /** "Couldn’t load {thing}". */
  title?: string;
  error?: unknown;
  /** Re-render or refetch the failed area; when omitted, offers a full page reload. */
  onRetry?: () => void;
  /** Show a link back to the projects list. */
  showHomeLink?: boolean;
}

function rawMessage(error: unknown): string | null {
  if (!error) return null;
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  try {
    return JSON.stringify(error);
  } catch {
    return 'Unknown error';
  }
}

/** A human cause for common failures; otherwise the server's own message. */
function humanCause(error: unknown): string | null {
  if (isApiError(error)) {
    if (error.isNetworkError)
      return 'The server didn’t respond. Check the connection and try again.';
    if (error.status >= 500 && /internal server error/i.test(error.detail)) {
      return 'Something went wrong on the server. Try again; if it keeps happening, copy the details for support.';
    }
    if (error.status === 403) return 'Your account doesn’t have access to this.';
  }
  return rawMessage(error);
}

/**
 * "This part failed" state (DESIGN_SYSTEM.md, Errors): what happened, the cause in plain
 * words, Try again, and Copy details for support. Scope it to the section that failed.
 */
export function ErrorPanel({
  title = 'This page couldn’t be displayed',
  error,
  onRetry,
  showHomeLink = true,
}: ErrorPanelProps) {
  const cause = humanCause(error);
  const raw = rawMessage(error);
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    const details = [
      title,
      raw,
      isApiError(error) ? `HTTP ${error.status}` : null,
      `Page: ${window.location.href}`,
      `Time: ${new Date().toISOString()}`,
    ]
      .filter(Boolean)
      .join('\n');
    try {
      await navigator.clipboard.writeText(details);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked: nothing else to do.
    }
  };

  return (
    <div
      role="alert"
      className="mx-auto flex max-w-lg flex-col items-center gap-3 px-6 py-16 text-center duration-base animate-in fade-in-0"
    >
      <span className="flex size-10 items-center justify-center rounded-md border border-line bg-surface text-warning shadow-xs">
        <TriangleAlert className="size-5" aria-hidden="true" />
      </span>
      <div className="flex flex-col gap-1">
        <h2 className="text-lg font-semibold text-ink">{title}</h2>
        {cause ? <p className="max-w-full break-words text-sm text-ink-muted">{cause}</p> : null}
      </div>
      <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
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
      {raw ? (
        <button
          type="button"
          onClick={() => void copy()}
          className="focus-ring inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-xs text-ink-subtle hover:text-ink"
        >
          {copied ? (
            <Check className="size-3.5" aria-hidden="true" />
          ) : (
            <Copy className="size-3.5" aria-hidden="true" />
          )}
          {copied ? 'Copied' : 'Copy error details'}
        </button>
      ) : null}
    </div>
  );
}
