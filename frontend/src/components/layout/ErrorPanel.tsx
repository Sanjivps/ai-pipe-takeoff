import { Check, Copy, RotateCw, TriangleAlert } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

import { isApiError, NETWORK_ERROR_DETAIL, SERVER_ERROR_DETAIL } from '@/api/client';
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
  /**
   * A second way out next to Try again, usually a secondary link-button back to where the
   * person came from ("Back to sheets"). Shown before "Go to projects" when both are on.
   */
  secondaryAction?: ReactNode;
  /**
   * Heading level of the title (default 2). Use 1 when the panel replaces the whole page
   * (route errors, a project or sheet that failed to load), so the page still has an h1.
   */
  headingLevel?: 1 | 2 | 3;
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

/**
 * A human cause for common failures (the same wording as toasts: `NETWORK_ERROR_DETAIL`,
 * `SERVER_ERROR_DETAIL`); otherwise the server's own message.
 */
function humanCause(error: unknown): string | null {
  if (isApiError(error)) {
    if (error.isNetworkError) return NETWORK_ERROR_DETAIL;
    if (error.status >= 500) return error.detail || SERVER_ERROR_DETAIL;
    if (error.status === 403) return 'Your account doesn’t have access to this.';
    return error.detail;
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
  secondaryAction,
  headingLevel = 2,
}: ErrorPanelProps) {
  const Heading = `h${headingLevel}` as const;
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
        <Heading className="text-lg font-semibold text-ink">{title}</Heading>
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
        {secondaryAction}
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
