import { useSyncExternalStore } from 'react';

let open = false;
const listeners = new Set<() => void>();

export function setShortcutsDialogOpen(next: boolean): void {
  if (open === next) return;
  open = next;
  for (const l of listeners) l();
}

/** Open the app-wide keyboard shortcuts sheet (the viewer has its own, also on "?"). */
export function openShortcutsDialog(): void {
  setShortcutsDialogOpen(true);
}

export function useShortcutsDialogOpen(): boolean {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => open,
    () => false,
  );
}
