import { ChevronDown } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { matchPath, useLocation } from 'react-router-dom';

import { Dialog, DialogContent } from '@/components/ui/Dialog';
import { Kbd } from '@/components/ui/Kbd';
import { cn } from '@/lib/cn';
import { SHORTCUT_GROUPS, TOOLS } from '@/features/viewer/tools';

import { setShortcutsDialogOpen, useShortcutsDialogOpen } from './shortcuts-store';

interface Shortcut {
  combo: string;
  label: string;
}

const EVERYWHERE: readonly Shortcut[] = [
  { combo: 'mod+k', label: 'Search or jump to anything' },
  { combo: '?', label: 'Show keyboard shortcuts' },
  { combo: 'escape', label: 'Close a dialog or menu' },
  { combo: 'f8', label: 'Go to the latest notification (Undo)' },
];

/**
 * Keys that only work on the page the sheet was opened from (none on most pages). "/" is listed
 * only while the page actually shows its search field (Compare has none before an upload).
 */
function pageShortcuts(pathname: string, hasPageSearch: boolean): readonly Shortcut[] {
  if (pathname === '/') return hasPageSearch ? [{ combo: '/', label: 'Search projects' }] : [];
  if (matchPath('/projects/:projectId/compare', pathname)) {
    return hasPageSearch ? [{ combo: '/', label: 'Search the comparison' }] : [];
  }
  if (matchPath('/projects/:projectId/settings', pathname)) {
    return [{ combo: 'mod+s', label: 'Save settings' }];
  }
  return [];
}

const VIEWER_GROUPS: readonly { title: string; items: readonly Shortcut[] }[] = [
  { title: 'Tools', items: TOOLS.map((tool) => ({ combo: tool.key, label: tool.name })) },
  ...SHORTCUT_GROUPS,
];

function ShortcutList({ title, items }: { title: string; items: readonly Shortcut[] }) {
  return (
    <section className="mb-6 break-inside-avoid">
      <h3 className="mb-1 text-xs font-medium text-ink-subtle">{title}</h3>
      <dl>
        {items.map((item) => (
          <div
            key={`${item.combo}-${item.label}`}
            className="flex items-center justify-between gap-4 border-b border-line py-1.5 last:border-b-0"
          >
            <dt className="text-sm text-ink">{item.label}</dt>
            <dd className="flex shrink-0 items-center gap-1">
              {item.combo.split(' / ').map((combo) => (
                <Kbd key={combo} combo={combo} />
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/**
 * Fades the bottom edge of the dialog body while there is more to scroll, so a long list never
 * looks cut off. Renders nothing visible once the end is reached.
 */
function ScrollFade() {
  const ref = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  useEffect(() => {
    const scroller = ref.current?.closest<HTMLElement>('[data-dialog-body]');
    if (!scroller) return;
    const update = () =>
      setMore(scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight > 4);
    update();
    scroller.addEventListener('scroll', update, { passive: true });
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(scroller);
    if (scroller.firstElementChild) observer?.observe(scroller.firstElementChild);
    return () => {
      scroller.removeEventListener('scroll', update);
      observer?.disconnect();
    };
  }, []);
  return (
    <div
      ref={ref}
      aria-hidden="true"
      className={cn(
        'pointer-events-none sticky -bottom-4 -mx-6 -mt-12 h-12 rounded-b-lg bg-gradient-to-t from-surface from-20% to-transparent transition-opacity duration-fast',
        more ? 'opacity-100' : 'opacity-0',
      )}
    />
  );
}

/**
 * App-wide shortcut sheet ("?" outside the viewer, "Keyboard shortcuts" in ⌘K and the account
 * menu): the keys that work everywhere and on this page, with the sheet viewer's keys one
 * click away. The viewer has its own sheet on "?". Loaded on first open (see RootLayout).
 */
export function ShortcutsDialog() {
  const open = useShortcutsDialogOpen();
  const { pathname } = useLocation();
  const [showViewer, setShowViewer] = useState(false);
  const viewerId = useId();
  const page = pageShortcuts(
    pathname,
    open && document.querySelector('[data-page-search]') !== null,
  );

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setShortcutsDialogOpen(next);
        if (!next) setShowViewer(false);
      }}
    >
      <DialogContent
        title="Keyboard shortcuts"
        description="Shortcuts don’t fire while you’re typing in a field."
        size="lg"
      >
        <div className="gap-x-8 sm:columns-2">
          <ShortcutList title="Everywhere" items={EVERYWHERE} />
          {page.length > 0 ? <ShortcutList title="On this page" items={page} /> : null}
        </div>
        <div className="border-t border-line pt-3">
          <button
            type="button"
            aria-expanded={showViewer}
            aria-controls={viewerId}
            onClick={() => setShowViewer((v) => !v)}
            className="focus-ring -mx-2 inline-flex h-8 items-center gap-1.5 rounded px-2 text-sm font-medium text-ink transition-colors duration-fast hover:bg-muted"
          >
            Sheet viewer shortcuts
            <ChevronDown
              aria-hidden="true"
              className={cn(
                'size-4 text-ink-subtle transition-transform duration-fast ease-standard motion-reduce:transition-none',
                showViewer && 'rotate-180',
              )}
            />
          </button>
        </div>
        <div
          id={viewerId}
          hidden={!showViewer}
          className="mt-3 gap-x-8 duration-base animate-in fade-in-0 sm:columns-2"
        >
          {showViewer
            ? VIEWER_GROUPS.map((group) => (
                <ShortcutList key={group.title} title={group.title} items={group.items} />
              ))
            : null}
        </div>
        <ScrollFade />
      </DialogContent>
    </Dialog>
  );
}
