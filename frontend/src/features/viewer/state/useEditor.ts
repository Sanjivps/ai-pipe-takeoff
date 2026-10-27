/**
 * Every item edit made in the viewer goes through the editor: it executes the change through
 * the API (optimistically, via the shared mutation hooks), records an undoable command and
 * keeps the selection in sync. Components never call the item mutations directly.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useMemo, useRef, useSyncExternalStore } from 'react';

import type { FindSimilarProgress } from '@/api/findSimilarJob';
import { queryKeys, useFindSimilar, useReanalyzeSheet, useSetSheetScale } from '@/api/hooks';
import type {
  BBox,
  BulkItems,
  FindSimilarRequest,
  FindSimilarResult,
  FittingCreate,
  FixtureCreate,
  ItemStatus,
  PipeCreate,
  Point,
  ScaleSet,
  SheetDetail,
  SheetOut,
} from '@/api/types';
import { toast } from '@/components/ui';
import { pluralize } from '@/lib/format';

import { useItemOps } from '../api';
import {
  bulkChangedCommand,
  bulkDeletedCommand,
  createdCommand,
  deletedCommand,
  describeEntries,
  foundSimilarCommand,
  inversePatch,
  updatedCommand,
  type CommandContext,
  type ItemsOf,
  type UpdateBodies,
} from '../lib/commands';
import {
  ItemLookup,
  itemKey,
  KIND_LABEL,
  splitKeys,
  type AnyItem,
  type ItemKey,
  type ItemKind,
} from '../lib/items';
import { awaitingVerification, blockedVerifyMessage, blockingReasons } from '../lib/review';
import { scaleRestoreRequest, scaleSnapshot } from '../lib/scaleUndo';
import { IdAliases, UndoStack, type Command, type UndoSnapshot } from '../lib/undo';
import type { ViewerStore } from './store';

export interface BulkFields {
  system?: string;
  size_in?: number;
  existing?: boolean;
  type?: string;
}

export interface Editor {
  readonly undoStack: UndoStack;
  /** Current items of the sheet, by key (from the query cache). */
  lookup(): ItemLookup;
  drawPipe(points: Point[]): Promise<void>;
  placeFixture(bbox: BBox, type: string, tag: string | null): Promise<void>;
  placeFitting(body: FittingCreate): Promise<void>;
  updateItem<K extends ItemKind>(
    kind: K,
    id: string,
    patch: UpdateBodies[K],
    label?: string,
  ): Promise<void>;
  /** Bulk edit of several items; a single item uses the single-item endpoint. */
  updateMany(keys: readonly ItemKey[], fields: BulkFields, label?: string): Promise<void>;
  verify(keys: readonly ItemKey[]): Promise<void>;
  remove(keys: readonly ItemKey[]): Promise<void>;
  findSimilar(request: FindSimilarRequest): Promise<FindSimilarResult | null>;
  /**
   * Set the sheet's (or one view's) scale, which rescales every pipe, as an undoable change,
   * and say so in a toast with Undo (`message`). Resolves false when it failed.
   */
  applyScale(
    sheet: SheetOut,
    req: ScaleSet,
    message: { title: string; description?: string },
  ): Promise<boolean>;
  /**
   * Read a line style as another system (or as not a pipe: `next` null). The sheet is
   * re-analyzed; undo re-analyzes it with the `previous` override ('' = no sheet override).
   */
  classifyStyle(
    style: string,
    next: string | null,
    previous: string | null,
    label: string,
  ): Promise<void>;
  undo(): Promise<void>;
  redo(): Promise<void>;
}

/** Sentinel so callers can ignore failures that were already reported by a toast. */
const swallow = () => undefined;

export function useEditor(sheetId: string, projectId: string, store: ViewerStore): Editor {
  const qc = useQueryClient();
  const ops = useItemOps(sheetId, projectId);
  const findSimilarMutation = useFindSimilar(sheetId, { onProgress: showFindSimilarProgress });
  const findSimilarRef = useRef(findSimilarMutation);
  findSimilarRef.current = findSimilarMutation;
  const setScaleMutation = useSetSheetScale(projectId);
  const setScaleRef = useRef(setScaleMutation);
  setScaleRef.current = setScaleMutation;
  const reanalyzeMutation = useReanalyzeSheet(projectId);
  const reanalyzeRef = useRef(reanalyzeMutation);
  reanalyzeRef.current = reanalyzeMutation;

  // Undo history is per sheet and lives as long as this viewer instance.
  const historyRef = useRef<{ sheetId: string; stack: UndoStack; aliases: IdAliases } | null>(null);
  if (!historyRef.current || historyRef.current.sheetId !== sheetId) {
    historyRef.current = { sheetId, stack: new UndoStack(), aliases: new IdAliases() };
  }
  const { stack, aliases } = historyRef.current;

  return useMemo<Editor>(() => {
    const ctx: CommandContext = { ops, aliases };
    let lookupCache: { detail: SheetDetail | undefined; lookup: ItemLookup } | null = null;

    const detail = () => qc.getQueryData<SheetDetail>(queryKeys.sheetDetail(sheetId));
    const lookup = () => {
      const d = detail();
      if (!lookupCache || lookupCache.detail !== d)
        lookupCache = { detail: d, lookup: new ItemLookup(d) };
      return lookupCache.lookup;
    };
    const entriesFor = (keys: readonly ItemKey[]): AnyItem[] => {
      const l = lookup();
      return keys.map((k) => l.get(k)).filter((e): e is AnyItem => Boolean(e));
    };

    const select = (keys: ItemKey[]) => store.set({ selection: new Set(keys) });
    const deselect = (keys: readonly ItemKey[]) =>
      store.set((s) => {
        const next = new Set(s.selection);
        for (const k of keys) next.delete(k);
        return {
          selection: next,
          hovered: s.hovered && keys.includes(s.hovered) ? null : s.hovered,
        };
      });

    const record = (command: Command) => stack.push(command);

    /**
     * After undo/redo: select the command's items that are on the sheet now ('present'), or
     * drop them from the selection when the operation removed them ('gone').
     */
    const selectAfter = (command: Command, state: 'present' | 'gone') => {
      const keys = (command.keys?.() ?? []) as ItemKey[];
      if (keys.length === 0) return;
      if (state === 'gone') {
        deselect(keys);
        return;
      }
      const l = lookup();
      const present = keys.filter((k) => l.get(k));
      if (present.length > 0) select(present);
    };

    const rememberPipeDefaults = (patch: {
      system?: string | null;
      size_in?: number | null;
      existing?: boolean | null;
    }) => {
      const current = store.get().pipeDefaults;
      const next = { ...current };
      if (patch.system) next.system = patch.system;
      if (patch.size_in !== undefined) next.size_in = patch.size_in;
      if (patch.existing != null) next.existing = patch.existing;
      store.set({ pipeDefaults: next });
    };

    /** "Pipe deleted" / "3 pipes deleted", with Undo; a later undo or redo replaces it. */
    const showDeleted = (entries: readonly AnyItem[]) => {
      const what =
        entries.length === 1 ? KIND_LABEL[entries[0]!.kind].one : describeEntries(entries);
      toast.undo(
        `${what.charAt(0).toUpperCase()}${what.slice(1)} deleted`,
        () => void editor.undo(),
        {
          id: UNDO_TOAST,
        },
      );
    };

    const editor: Editor = {
      undoStack: stack,
      lookup,

      async drawPipe(points) {
        if (points.length < 2) return;
        const d = store.get().pipeDefaults;
        const body: PipeCreate = {
          points: points.map(([x, y]) => [x, y]),
          system: d.system,
          size_in: d.size_in,
          existing: d.existing,
        };
        const created = await ops.create('pipe', body).catch(swallow);
        if (!created) return;
        record(createdCommand(ctx, 'pipe', created.id, body, 'Draw pipe'));
        select([itemKey('pipe', created.id)]);
      },

      async placeFixture(bbox, type, tag) {
        const body: FixtureCreate = { bbox, type, tag };
        const created = await ops.create('fixture', body).catch(swallow);
        if (!created) return;
        record(createdCommand(ctx, 'fixture', created.id, body, 'Count fixture'));
      },

      async placeFitting(body) {
        const created = await ops.create('fitting', body).catch(swallow);
        if (!created) return;
        record(createdCommand(ctx, 'fitting', created.id, body, 'Add fitting'));
      },

      async updateItem(kind, id, patch, label = 'Edit') {
        const entry = lookup().get(itemKey(kind, id));
        if (!entry) return;
        const before = inversePatch(entry.item as ItemsOf[typeof kind], patch);
        if (kind === 'pipe') rememberPipeDefaults(patch as UpdateBodies['pipe']);
        try {
          await ops.update(kind, id, patch);
        } catch {
          return;
        }
        record(updatedCommand(ctx, kind, id, before, patch, label));
      },

      async updateMany(keys, fields, label = 'Edit selection') {
        const entries = entriesFor(keys);
        if (entries.length === 0) return;
        if (entries.length === 1) {
          const only = entries[0]!;
          const patch: Record<string, unknown> = {};
          for (const [k, v] of Object.entries(fields)) if (v !== undefined) patch[k] = v;
          // Fixtures have no system/size: only forward what applies.
          if (only.kind === 'fixture') {
            if (fields.type === undefined) return;
            await editor.updateItem('fixture', only.item.id, { type: fields.type }, label);
            return;
          }
          await editor.updateItem(only.kind, only.item.id, patch, label);
          return;
        }
        const ids = splitKeys(keys);
        const body: BulkItems = {
          op: 'update',
          pipe_ids: ids.pipe,
          fitting_ids: ids.fitting,
          fixture_ids: ids.fixture,
          ...fields,
        };
        if (ids.pipe.length) rememberPipeDefaults(fields);
        try {
          await ops.bulk(body);
        } catch {
          return;
        }
        record(bulkChangedCommand(ctx, entries, body, label));
      },

      async verify(keys) {
        // Items added by hand count as reviewed already (unless one still needs a look).
        const awaiting = entriesFor(keys).filter(awaitingVerification);
        // "Verified" means complete: a pipe with no size, or anything with no system, waits
        // until it is set (the takeoff would still flag it).
        const blocked = awaiting.filter((e) => blockingReasons(e).length > 0);
        const entries = awaiting.filter((e) => blockingReasons(e).length === 0);
        if (blocked.length > 0)
          toast.warning(blockedVerifyMessage(blocked, entries.length), undefined, {
            id: VERIFY_BLOCKED_TOAST,
          });
        if (entries.length === 0) return;
        if (entries.length === 1) {
          const only = entries[0]!;
          const status: ItemStatus = 'verified';
          await editor.updateItem(only.kind, only.item.id, { status }, 'Mark verified');
          return;
        }
        const ids = splitKeys(entries.map((e) => itemKey(e.kind, e.item.id)));
        const body: BulkItems = {
          op: 'verify',
          pipe_ids: ids.pipe,
          fitting_ids: ids.fitting,
          fixture_ids: ids.fixture,
        };
        try {
          await ops.bulk(body);
        } catch {
          return;
        }
        record(bulkChangedCommand(ctx, entries, body, `Verify ${describeEntries(entries)}`));
      },

      async remove(keys) {
        const entries = entriesFor(keys);
        if (entries.length === 0) return;
        const label = `Delete ${describeEntries(entries)}`;
        const removedKeys = entries.map((e) => itemKey(e.kind, e.item.id));
        deselect(removedKeys);
        if (entries.length === 1) {
          const only = entries[0]!;
          try {
            await ops.remove(only.kind, only.item.id);
          } catch {
            return;
          }
          record(deletedCommand(ctx, only, label));
          showDeleted(entries);
          return;
        }
        const ids = splitKeys(removedKeys);
        try {
          await ops.bulk({
            op: 'delete',
            pipe_ids: ids.pipe,
            fitting_ids: ids.fitting,
            fixture_ids: ids.fixture,
          });
        } catch {
          return;
        }
        record(bulkDeletedCommand(ctx, entries, label));
        showDeleted(entries);
      },

      async findSimilar(request) {
        let result: FindSimilarResult;
        try {
          result = await findSimilarRef.current.mutateAsync(request);
        } catch {
          return null;
        } finally {
          toast.dismiss(FIND_SIMILAR_PROGRESS_TOAST);
        }
        if (result.created.length > 0) {
          const command = foundSimilarCommand(ctx, result.created, 'Count by example');
          record(command);
        }
        return result;
      },

      async applyScale(sheet, req, message) {
        // Undo puts this state back exactly (source, view scales, cleared warnings).
        const restore = scaleRestoreRequest(scaleSnapshot(sheet));
        const set = (scale: ScaleSet) =>
          setScaleRef.current.mutateAsync({ sheetId: sheet.id, scale });
        try {
          await set(req);
        } catch {
          return false; // the mutation's own error toast already said so
        }
        record({
          label: 'Set scale',
          undoneTitle: 'Scale change undone',
          redoneTitle: 'Scale set again',
          effect: 'change',
          undo: async () => {
            await setScaleRef.current.mutateAsync({ sheetId: sheet.id, restore });
          },
          redo: async () => {
            await set(req);
          },
        });
        toast.undo(message.title, () => void editor.undo(), {
          description: message.description,
          id: UNDO_TOAST,
        });
        return true;
      },

      async classifyStyle(style, next, previous, label) {
        const run = async (value: string | null) => {
          const job = await reanalyzeRef.current.mutateAsync({
            sheetId,
            request: { style_overrides: { [style]: value } },
          });
          // The viewer follows the job and says when the sheet shows the new reading.
          store.set({ jobId: job.id });
        };
        try {
          await run(next);
        } catch {
          return; // the mutation's own error toast already said so
        }
        record({
          label,
          undoneTitle: 'Line style change undone: re-analyzing the sheet',
          redoneTitle: 'Line style changed again: re-analyzing the sheet',
          effect: 'change',
          undo: () => run(previous),
          redo: () => run(next),
        });
      },

      async undo() {
        try {
          const command = await stack.undo();
          if (!command) return;
          toast.info(command.undoneTitle ?? 'Change undone', undefined, {
            duration: 2500,
            id: UNDO_TOAST,
          });
          // Show what came back (or drop what went away) in the inspector and on the drawing.
          selectAfter(command, command.effect === 'create' ? 'gone' : 'present');
        } catch {
          // The failed request already raised a toast; the command stays undoable.
        }
      },

      async redo() {
        try {
          const command = await stack.redo();
          if (!command) return;
          toast.info(command.redoneTitle ?? 'Change redone', undefined, {
            duration: 2500,
            id: UNDO_TOAST,
          });
          selectAfter(command, command.effect === 'delete' ? 'gone' : 'present');
        } catch {
          // Already reported.
        }
      },
    };
    return editor;
  }, [qc, ops, sheetId, store, stack, aliases]);
}

const FIND_SIMILAR_PROGRESS_TOAST = 'find-similar-progress';
/** One toast for delete / undo / redo: each replaces the last instead of stacking. */
const UNDO_TOAST = 'viewer-undo';
/** "Set a size before you verify this pipe." replaces itself on a repeated Enter. */
const VERIFY_BLOCKED_TOAST = 'viewer-verify-blocked';

/** Progress of a project-wide count-by-example (a server job): one toast, updated in place. */
function showFindSimilarProgress({ progress, message }: FindSimilarProgress): void {
  const pct = Math.round(Math.min(1, Math.max(0, progress)) * 100);
  toast.info('Counting by example…', `${pct}%${message ? ` · ${message}` : ''}`, {
    id: FIND_SIMILAR_PROGRESS_TOAST,
    duration: Infinity,
  });
}

export interface FindSimilarSummary {
  /** e.g. "Found 12 matches — 3 were already counted". */
  title: string;
  description?: string;
  /** Fixtures created (0 when every match was already counted). */
  added: number;
}

/**
 * Toast text for count-by-example. "Found" counts every match, new or not; matches an
 * existing fixture already stands for are not counted again, and the title says how many.
 *
 *   12 new                         -> "Found 12 matches"
 *   9 new, 3 already counted       -> "Found 12 matches — 3 were already counted"
 *   0 new, 3 already counted       -> "All 3 matches were already counted"
 *   new ones on other sheets too   -> "Found 30 matches on 4 sheets"
 */
export function describeFindSimilar(
  result: FindSimilarResult,
  sheetId: string,
): FindSimilarSummary {
  const added = result.created.length;
  // Older servers don't report it.
  const counted = (result.already_counted as number | undefined) ?? 0;
  const already = Number.isFinite(counted) ? Math.max(0, Math.round(counted)) : 0;
  const found = added + already;

  if (found === 0) {
    return {
      title: 'No matches found',
      description: 'Draw a tighter box around a single symbol and try again.',
      added,
    };
  }
  if (added === 0) {
    return {
      title:
        found === 1
          ? 'That symbol is already counted'
          : `All ${found} matches were already counted`,
      description: 'Nothing new was added. To count a different symbol, box just that one.',
      added,
    };
  }
  const elsewhere = result.created.some((f) => f.sheet_id !== sheetId);
  const where = elsewhere ? ` on ${pluralize(result.matched_sheets, 'sheet')}` : '';
  const title = `Found ${pluralize(found, 'match', 'matches')}${where}`;
  if (already === 0) return { title, added };
  return {
    title: `${title} — ${already} ${already === 1 ? 'was' : 'were'} already counted`,
    description: `${pluralize(added, 'new fixture')} added.`,
    added,
  };
}

/** Reactive undo/redo availability and labels. */
export function useUndoSnapshot(stack: UndoStack): UndoSnapshot {
  const subscribe = useCallback((listener: () => void) => stack.subscribe(listener), [stack]);
  return useSyncExternalStore(subscribe, stack.getSnapshot, stack.getSnapshot);
}
