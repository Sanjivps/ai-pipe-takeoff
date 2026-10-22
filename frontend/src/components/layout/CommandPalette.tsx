import * as DialogPrimitive from '@radix-ui/react-dialog';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';

import { overlayMotion } from '@/components/ui/motion-classes';
import { DelayedSpinner } from '@/components/ui/Skeleton';
import { useReturnFocus } from '@/components/ui/use-return-focus';
import { cn } from '@/lib/cn';

import { setCommandPaletteOpen, useCommandPaletteOpen } from './command-store';
import { announcementKey } from './route-context';

/**
 * ⌘K / Ctrl+K command palette shell (DESIGN_SYSTEM.md, Command palette). The searchable body
 * (cmdk and the data hooks) is a separate chunk, loaded the first time the palette opens.
 */
const PaletteBody = lazy(() =>
  import('./CommandPaletteBody').then((m) => ({ default: m.PaletteBody })),
);
const NewProjectDialog = lazy(() =>
  import('@/features/projects/NewProjectDialog').then((m) => ({ default: m.NewProjectDialog })),
);

export function CommandPalette() {
  const open = useCommandPaletteOpen();
  const [newProject, setNewProject] = useState(false);
  const returnFocus = useReturnFocus();
  const { pathname } = useLocation();
  const page = announcementKey(pathname);
  const openedOn = useRef(page);
  useEffect(() => {
    if (open) openedOn.current = page;
    // Only the page the palette opened on matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const onCloseAutoFocus = (event: Event) => {
    // A command opened another page: RouteAnnouncer focuses its heading, as a page load would.
    if (page !== openedOn.current && !document.querySelector('[role=dialog][data-state=open]')) {
      event.preventDefault();
      returnFocus.discard();
      return;
    }
    // The command put focus somewhere on the page itself (⌘K "Excel template" focuses that
    // section's title): leave it there.
    const active = document.activeElement;
    if (
      active instanceof HTMLElement &&
      active !== document.body &&
      active.isConnected &&
      !active.closest('[role=dialog], [role=alertdialog], [cmdk-root]')
    ) {
      event.preventDefault();
      returnFocus.discard();
      return;
    }
    returnFocus.restore(event);
  };
  return (
    <>
      <DialogPrimitive.Root open={open} onOpenChange={setCommandPaletteOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay
            className={cn('fixed inset-0 z-palette bg-scrim/20', overlayMotion)}
          />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            onOpenAutoFocus={returnFocus.capture}
            onCloseAutoFocus={onCloseAutoFocus}
            className={cn(
              'fixed inset-x-0 top-[max(16px,14vh)] z-palette mx-auto w-[calc(100vw-32px)] max-w-[640px] overflow-hidden',
              'rounded-lg border border-line bg-surface shadow-dialog focus:outline-none',
              'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-[0.98] data-[state=open]:duration-base data-[state=open]:ease-out',
              'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-[0.98] data-[state=closed]:duration-exit-base data-[state=closed]:ease-in',
            )}
          >
            <DialogPrimitive.Title className="sr-only">Command palette</DialogPrimitive.Title>
            {open ? (
              <Suspense
                fallback={
                  <div className="flex h-24 items-center justify-center">
                    <DelayedSpinner label="Loading" />
                  </div>
                }
              >
                <PaletteBody onNewProject={() => setNewProject(true)} />
              </Suspense>
            ) : null}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
      {newProject ? (
        <Suspense fallback={null}>
          <NewProjectDialog open={newProject} onOpenChange={setNewProject} />
        </Suspense>
      ) : null}
    </>
  );
}
