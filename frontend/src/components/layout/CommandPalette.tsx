import * as DialogPrimitive from '@radix-ui/react-dialog';
import { lazy, Suspense, useState } from 'react';

import { overlayMotion } from '@/components/ui/motion-classes';
import { DelayedSpinner } from '@/components/ui/Skeleton';
import { useReturnFocus } from '@/components/ui/use-return-focus';
import { cn } from '@/lib/cn';

import { setCommandPaletteOpen, useCommandPaletteOpen } from './command-store';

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
            onCloseAutoFocus={returnFocus.restore}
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
