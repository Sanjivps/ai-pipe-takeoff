/**
 * Command palette state and the registry of page commands.
 *
 * Pages add commands for their context while mounted, and the palette (⌘K / Ctrl+K) lists them
 * under "Actions" above the built-in navigation:
 *
 *   useRegisterCommands(
 *     [{ id: 'upload-drawings', label: 'Upload drawings', icon: <Upload />, run: openPicker }],
 *     [openPicker],
 *   );
 *
 * A registered command with the id of a built-in one (`upload-drawings`, `export-xlsx`,
 * `export-csv`, `export-pdf`, `review-queue`, `keyboard-shortcuts`, `new-project`) replaces
 * the built-in behaviour, so the page's own flow runs (its dialog, its options, its toasts).
 */
import { useEffect, useId, useSyncExternalStore, type ReactNode } from 'react';

export interface PaletteCommand {
  /** Stable id; reuse a built-in id to override it. */
  id: string;
  label: string;
  /** Group heading; defaults to "Actions". */
  group?: string;
  icon?: ReactNode;
  /** Hotkey spec shown on the right (`mod+e`, `?`). Display only. */
  shortcut?: string;
  /** Extra search words. */
  keywords?: string[];
  /** Short muted text after the label (a sheet title, a project's client). */
  hint?: string;
  disabled?: boolean;
  run: () => void;
}

type Listener = () => void;

// ------------------------------------------------------------------ open state

let open = false;
const openListeners = new Set<Listener>();

function emitOpen() {
  for (const l of openListeners) l();
}

export function setCommandPaletteOpen(next: boolean): void {
  if (open === next) return;
  open = next;
  emitOpen();
}

/** Open the command palette (e.g. from a "Search" button). */
export function openCommandPalette(): void {
  setCommandPaletteOpen(true);
}

export function useCommandPaletteOpen(): boolean {
  return useSyncExternalStore(
    (l) => {
      openListeners.add(l);
      return () => openListeners.delete(l);
    },
    () => open,
    () => false,
  );
}

// ------------------------------------------------------------------ registry

let registry: ReadonlyArray<readonly [string, PaletteCommand[]]> = [];
let flat: PaletteCommand[] = [];
const registryListeners = new Set<Listener>();

function emitRegistry() {
  flat = registry.flatMap(([, commands]) => commands);
  for (const l of registryListeners) l();
}

/** All registered page commands (re-renders on change). Later registrations win on id clashes. */
export function useRegisteredCommands(): PaletteCommand[] {
  return useSyncExternalStore(
    (l) => {
      registryListeners.add(l);
      return () => registryListeners.delete(l);
    },
    () => flat,
    () => flat,
  );
}

/**
 * Register commands for the palette while the calling component is mounted. `deps` work like
 * `useEffect` deps: re-register when they change (the commands' `run` closures).
 */
export function useRegisterCommands(commands: PaletteCommand[], deps: readonly unknown[]): void {
  const owner = useId();
  useEffect(() => {
    registry = [...registry.filter(([key]) => key !== owner), [owner, commands] as const];
    emitRegistry();
    return () => {
      registry = registry.filter(([key]) => key !== owner);
      emitRegistry();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the caller lists the deps.
  }, [owner, ...deps]);
}

/** Test helper: forget every registration and close the palette. */
export function resetCommandStore(): void {
  registry = [];
  emitRegistry();
  open = false;
  emitOpen();
}
