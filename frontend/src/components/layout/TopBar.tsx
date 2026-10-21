import { Link, useNavigation } from 'react-router-dom';

import { UserMenu } from '@/features/auth/UserMenu';

import { Breadcrumbs } from './Breadcrumbs';
import { HealthIndicator } from './HealthIndicator';

/** App header: wordmark, breadcrumb trail, server status. 48px tall. */
export function TopBar() {
  const navigation = useNavigation();
  const loading = navigation.state === 'loading';

  return (
    <header className="sticky top-0 z-30 h-topbar shrink-0 border-b border-line bg-surface">
      <div className="flex h-full items-center gap-3 px-4 sm:px-6">
        <Link
          to="/"
          className="focus-ring shrink-0 rounded text-[15px] font-semibold tracking-[-0.01em] text-ink"
        >
          Estimator
        </Link>
        <span aria-hidden="true" className="h-5 w-px shrink-0 bg-line" />
        <Breadcrumbs className="flex-1" />
        <HealthIndicator className="ml-auto shrink-0" />
        <UserMenu className="shrink-0" />
      </div>
      {loading ? (
        <div
          className="absolute inset-x-0 bottom-0 h-0.5 overflow-hidden"
          role="progressbar"
          aria-label="Loading page"
        >
          <div className="h-full w-2/5 animate-indeterminate bg-accent" />
        </div>
      ) : null}
    </header>
  );
}
