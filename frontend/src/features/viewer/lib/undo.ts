/**
 * Session undo/redo for item edits.
 *
 * Every edit the estimator makes in the viewer is executed against the API and recorded as a
 * `Command` with async `undo`/`redo` that call the API again (the server is the source of
 * truth; nothing is replayed locally). Operations run strictly one at a time, so hammering
 * Cmd+Z can't interleave requests.
 *
 * Deleted-then-restored items come back with a new server id. `IdAliases` maps an item's
 * original id to its current one so older commands still address the right row.
 */

export interface Command {
  /** What the command did, for the toolbar's "Undo: Delete 3 pipes" tooltip. */
  label: string;
  /** Toast once undone, in the past tense: "Pipe restored", "Verification undone". */
  undoneTitle?: string;
  /** Toast once redone: "Pipe deleted", "Change reapplied". */
  redoneTitle?: string;
  /**
   * What the command did to the items `keys` returns, so undo/redo can select what is on
   * the sheet afterwards: a delete's items come back on undo, a create's go away.
   */
  effect?: 'create' | 'delete' | 'change';
  /** The affected items' current keys (ids resolved through `IdAliases` at call time). */
  keys?: () => string[];
  undo(): Promise<void>;
  redo(): Promise<void>;
}

export type UndoListener = () => void;

export interface UndoSnapshot {
  canUndo: boolean;
  canRedo: boolean;
  undoLabel: string | null;
  redoLabel: string | null;
  busy: boolean;
}

export class UndoStack {
  private done: Command[] = [];
  private undone: Command[] = [];
  private queue: Promise<unknown> = Promise.resolve();
  private pending = 0;
  private readonly listeners = new Set<UndoListener>();
  private snapshotCache: UndoSnapshot | null = null;

  constructor(private readonly limit = 200) {}

  /** Record a command that has already been executed. Clears the redo history. */
  push(command: Command): void {
    this.done.push(command);
    if (this.done.length > this.limit) this.done.splice(0, this.done.length - this.limit);
    this.undone = [];
    this.emit();
  }

  get canUndo(): boolean {
    return this.done.length > 0;
  }

  get canRedo(): boolean {
    return this.undone.length > 0;
  }

  get busy(): boolean {
    return this.pending > 0;
  }

  /**
   * Undo the latest command. Resolves with it, or null when there is nothing to undo.
   * On failure the command stays where it was (so the user can retry) and the error rethrows.
   */
  undo(): Promise<Command | null> {
    return this.enqueue(async () => {
      const command = this.done.at(-1);
      if (!command) return null;
      await command.undo();
      this.done.pop();
      this.undone.push(command);
      return command;
    });
  }

  redo(): Promise<Command | null> {
    return this.enqueue(async () => {
      const command = this.undone.at(-1);
      if (!command) return null;
      await command.redo();
      this.undone.pop();
      this.done.push(command);
      return command;
    });
  }

  clear(): void {
    this.done = [];
    this.undone = [];
    this.emit();
  }

  subscribe(listener: UndoListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  /** Stable snapshot for `useSyncExternalStore`. */
  getSnapshot = (): UndoSnapshot => {
    if (!this.snapshotCache) {
      this.snapshotCache = {
        canUndo: this.canUndo,
        canRedo: this.canRedo,
        undoLabel: this.done.at(-1)?.label ?? null,
        redoLabel: this.undone.at(-1)?.label ?? null,
        busy: this.busy,
      };
    }
    return this.snapshotCache;
  };

  private enqueue<T>(task: () => Promise<T>): Promise<T> {
    this.pending += 1;
    this.emit();
    const run = this.queue.then(task, task);
    this.queue = run.catch(() => undefined);
    return run.finally(() => {
      this.pending -= 1;
      this.emit();
    });
  }

  private emit(): void {
    this.snapshotCache = null;
    for (const listener of this.listeners) listener();
  }
}

/** Original id -> current id, for items recreated by undo/redo. */
export class IdAliases {
  private readonly map = new Map<string, string>();

  /**
   * Record that the item originally known as `original` now has id `current`. The id it had
   * just before is redirected too, so commands recorded against that intermediate id (an edit
   * made after a restore) keep working.
   */
  set(original: string, current: string): void {
    const previous = this.resolve(original);
    if (original === current) this.map.delete(original);
    else this.map.set(original, current);
    if (previous !== original && previous !== current) this.map.set(previous, current);
  }

  /** Current id for an id seen at any point in the session (identity when never recreated). */
  resolve(id: string): string {
    let current = id;
    for (let i = 0; i < 64; i += 1) {
      const next = this.map.get(current);
      if (!next || next === current) break;
      current = next;
    }
    return current;
  }
}

/** Combine commands into one undo step (undone in reverse order). */
export function batchCommand(label: string, commands: readonly Command[]): Command {
  return {
    label,
    async undo() {
      for (const c of [...commands].reverse()) await c.undo();
    },
    async redo() {
      for (const c of commands) await c.redo();
    },
  };
}

/** Run async tasks with bounded concurrency; rejects with the first error after all settle. */
export async function runLimited<T>(
  tasks: readonly (() => Promise<T>)[],
  concurrency = 6,
): Promise<T[]> {
  const results: T[] = new Array<T>(tasks.length);
  let next = 0;
  let firstError: unknown = null;
  const worker = async () => {
    while (next < tasks.length) {
      const i = next;
      next += 1;
      try {
        results[i] = await tasks[i]!();
      } catch (error) {
        firstError ??= error;
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, tasks.length) }, worker));
  if (firstError !== null) {
    throw firstError instanceof Error ? firstError : new Error('A queued task failed');
  }
  return results;
}
