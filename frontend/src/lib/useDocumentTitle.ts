import { useEffect } from 'react';

const APP = 'Estimator';

/** Sets the browser tab title to `<title> – Estimator` while mounted (just the app name for null). */
export function useDocumentTitle(title: string | null | undefined): void {
  useEffect(() => {
    const previous = document.title;
    document.title = title ? `${title} – ${APP}` : APP;
    return () => {
      document.title = previous;
    };
  }, [title]);
}
