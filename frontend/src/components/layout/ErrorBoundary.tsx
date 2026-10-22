import { Component, type ErrorInfo, type ReactNode } from 'react';

import { ErrorPanel } from './ErrorPanel';

export interface ErrorBoundaryProps {
  children: ReactNode;
  /** When this value changes, a caught error is cleared (e.g. the route path). */
  resetKey?: unknown;
  /** Heading level of the default fallback's title: 1 when the boundary wraps a whole page. */
  headingLevel?: 1 | 2 | 3;
  /** Custom fallback; receives the error and a reset callback. */
  fallback?: (error: Error, reset: () => void) => ReactNode;
}

interface State {
  error: Error | null;
}

/** Catches render errors below it so one broken panel doesn't blank the whole app. */
export class ErrorBoundary extends Component<ErrorBoundaryProps, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error: error instanceof Error ? error : new Error(String(error)) };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('Unhandled UI error', error, info.componentStack);
  }

  override componentDidUpdate(prev: ErrorBoundaryProps): void {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.reset();
  }

  reset = (): void => this.setState({ error: null });

  override render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.fallback) return this.props.fallback(error, this.reset);
    return <ErrorPanel error={error} onRetry={this.reset} headingLevel={this.props.headingLevel} />;
  }
}
