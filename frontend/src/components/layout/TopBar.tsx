import { Search } from 'lucide-react';
import { Link, useNavigation } from 'react-router-dom';

import { Kbd } from '@/components/ui/Kbd';
import { UserMenu } from '@/features/auth/UserMenu';
import { useDelayedFlag } from '@/lib/motion';

import { Breadcrumbs } from './Breadcrumbs';
import { openCommandPalette } from './command-store';
import { HealthIndicator } from './HealthIndicator';
import { Logo } from './Logo';

/** Opens the ⌘K palette; reads as a search field so it's found without knowing the shortcut. */
function SearchButton() {
  return (
    <button
      type="button"
      onClick={openCommandPalette}
      aria-keyshortcuts="Meta+K Control+K"
      className="focus-ring group inline-flex h-8 shrink-0 items-center gap-2 rounded border border-line bg-subtle pl-2.5 pr-1.5 text-sm text-ink-subtle transition-colors duration-fast hover:border-line-strong hover:bg-surface hover:text-ink-muted md:w-60"
    >
      <Search className="size-4 shrink-0" aria-hidden="true" />
      <span className="hidden md:inline">Search or jump to…</span>
      <Kbd combo="mod+k" decorative className="ml-auto hidden md:inline-flex" />
    </button>
  );
}

/**
 * App header (52px): logo, breadcrumb trail, search / command palette, server status and the
 * account menu. A thin progress line runs along the bottom while a page's code loads.
 */
export function TopBar() {
  const navigation = useNavigation();
  const loading = useDelayedFlag(navigation.state === 'loading', 150);

  return (
    <header className="sticky top-0 z-header h-topbar shrink-0 border-b border-line bg-surface">
      {/* Same gutters as PageContainer, so the logo lines up with the content below it. */}
      <div className="flex h-full items-center gap-3 px-4 sm:px-6 xl:px-8">
        <Link to="/" className="focus-ring -mx-1 shrink-0 rounded px-1 py-0.5">
          <Logo />
        </Link>
        <span aria-hidden="true" className="h-5 w-px shrink-0 bg-line" />
        <Breadcrumbs className="min-w-0 flex-1" />
        <SearchButton />
        <HealthIndicator className="shrink-0" />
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
