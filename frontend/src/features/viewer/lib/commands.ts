/**
 * Undoable item commands. Each builder returns a `Command` for an operation that has ALREADY
 * been executed; `undo`/`redo` re-issue API calls through `ItemOps`. Ids are resolved through
 * `IdAliases` at call time: undoing a delete restores the item under its own id, but where the
 * server cannot restore it (an older server) it is recreated under a new id.
 */
import type {
  BulkItems,
  FittingCreate,
  FittingOut,
  FittingUpdate,
  FixtureCreate,
  FixtureOut,
  FixtureUpdate,
  ItemsRestore,
  ItemStatus,
  PipeCreate,
  PipeOut,
  PipeUpdate,
} from '@/api/types';

import { itemKey, KIND_LABEL, type AnyItem, type ItemKey, type ItemKind } from './items';
import { runLimited, type Command, type IdAliases } from './undo';

export interface CreateBodies {
  pipe: PipeCreate;
  fitting: FittingCreate;
  fixture: FixtureCreate;
}

export interface UpdateBodies {
  pipe: PipeUpdate;
  fitting: FittingUpdate;
  fixture: FixtureUpdate;
}

export interface ItemsOf {
  pipe: PipeOut;
  fitting: FittingOut;
  fixture: FixtureOut;
}

/** The API operations commands need. `sheetId` targets another sheet (project-wide edits). */
export interface ItemOps {
  create<K extends ItemKind>(
    kind: K,
    body: CreateBodies[K],
    sheetId?: string,
  ): Promise<{ id: string }>;
  update<K extends ItemKind>(kind: K, id: string, patch: UpdateBodies[K]): Promise<void>;
  remove(kind: ItemKind, id: string): Promise<void>;
  bulk(body: BulkItems, sheetId?: string): Promise<void>;
  /**
   * Undo of a delete: put the items back as they were (same id, source, confidence). Resolves
   * to the ids now on the sheet; an item missing from it was not restored.
   */
  restore?(body: ItemsRestore): Promise<Set<string>>;
}

export interface CommandContext {
  ops: ItemOps;
  aliases: IdAliases;
}

// ------------------------------------------------------------------ snapshots

/** Request body that recreates `entry` as faithfully as the create endpoints allow. */
export function createBodyFor(entry: AnyItem): CreateBodies[ItemKind] {
  switch (entry.kind) {
    case 'pipe': {
      const p = entry.item;
      return {
        points: p.points.map(([x, y]) => [x, y]),
        system: p.system,
        size_in: p.size_in,
        existing: p.existing,
        material: p.material,
        notes: p.notes,
      } satisfies PipeCreate;
    }
    case 'fitting': {
      const f = entry.item;
      return {
        x: f.x,
        y: f.y,
        type: f.type,
        system: f.system,
        size_in: f.size_in,
        size2_in: f.size2_in,
        existing: f.existing,
      } satisfies FittingCreate;
    }
    case 'fixture': {
      const f = entry.item;
      return {
        bbox: [f.bbox[0], f.bbox[1], f.bbox[2], f.bbox[3]],
        type: f.type,
        tag: f.tag,
      } satisfies FixtureCreate;
    }
  }
}

/**
 * The values `entry` had for every field present in `patch`, plus its status — the patch that
 * undoes `patch`.
 */
export function inversePatch<K extends ItemKind>(
  item: ItemsOf[K],
  patch: UpdateBodies[K],
): UpdateBodies[K] {
  const source = item as unknown as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(patch as Record<string, unknown>)) {
    if (value === undefined || key === 'status') continue;
    const prev = source[key];
    out[key] = Array.isArray(prev) ? structuredClone(prev) : prev;
  }
  out.status = item.status;
  return out as UpdateBodies[K];
}

/** Fields of a bulk update that apply to each kind (mirrors the server's bulk semantics). */
const BULK_FIELDS: Record<ItemKind, readonly ('system' | 'size_in' | 'existing' | 'type')[]> = {
  pipe: ['system', 'size_in', 'existing'],
  fitting: ['system', 'size_in', 'type', 'existing'],
  fixture: ['type'],
};

/** The per-item patch a bulk `update` applies to `kind` (only non-null fields count). */
export function bulkPatchFor<K extends ItemKind>(kind: K, body: BulkItems): UpdateBodies[K] {
  const out: Record<string, unknown> = {};
  for (const field of BULK_FIELDS[kind]) {
    const value = body[field];
    if (value !== undefined && value !== null) out[field] = value;
  }
  return out as UpdateBodies[K];
}

// ------------------------------------------------------------------ labels

export function countLabel(kind: ItemKind, n: number): string {
  return `${n} ${n === 1 ? KIND_LABEL[kind].one : KIND_LABEL[kind].many}`;
}

/** "3 pipes and 2 fittings" style summary of entries by kind. */
export function describeEntries(entries: readonly AnyItem[]): string {
  const counts: Record<ItemKind, number> = { pipe: 0, fitting: 0, fixture: 0 };
  for (const e of entries) counts[e.kind] += 1;
  const parts = (Object.keys(counts) as ItemKind[])
    .filter((k) => counts[k] > 0)
    .map((k) => countLabel(k, counts[k]));
  if (parts.length === 0) return 'nothing';
  if (parts.length === 1) return parts[0]!;
  return `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)!}`;
}

/** "3 pipes" → "3 pipes"; "pipe" → "Pipe": the start of a toast title. */
const cap = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}`;

/** "Pipe" for one item, "3 pipes and 2 fittings" for several. */
function whatOf(entries: readonly AnyItem[]): string {
  return cap(entries.length === 1 ? KIND_LABEL[entries[0]!.kind].one : describeEntries(entries));
}

const keysOf =
  (ctx: CommandContext, entries: readonly { kind: ItemKind; id: string }[]) => (): ItemKey[] =>
    entries.map((e) => itemKey(e.kind, ctx.aliases.resolve(e.id)));

/** Is this patch only "mark verified"? */
const isVerifyPatch = (patch: object) => {
  const keys = Object.keys(patch);
  return keys.length === 1 && (patch as { status?: unknown }).status === 'verified';
};

// ------------------------------------------------------------------ single item

/** An item was created (with `body`) and got `id`. */
export function createdCommand<K extends ItemKind>(
  { ops, aliases }: CommandContext,
  kind: K,
  id: string,
  body: CreateBodies[K],
  label: string,
  sheetId?: string,
): Command {
  const what = cap(KIND_LABEL[kind].one);
  return {
    label,
    undoneTitle: `${what} removed`,
    redoneTitle: `${what} added back`,
    effect: 'create',
    keys: keysOf({ ops, aliases }, [{ kind, id }]),
    undo: () => ops.remove(kind, aliases.resolve(id)),
    redo: async () => {
      const created = await ops.create(kind, body, sheetId);
      aliases.set(id, created.id);
    },
  };
}

/** `entry` was patched with `patch`; `before` is its inverse (see `inversePatch`). */
export function updatedCommand<K extends ItemKind>(
  { ops, aliases }: CommandContext,
  kind: K,
  id: string,
  before: UpdateBodies[K],
  after: UpdateBodies[K],
  label: string,
): Command {
  const verify = isVerifyPatch(after);
  return {
    label,
    undoneTitle: verify ? 'Verification undone' : 'Change reverted',
    redoneTitle: verify ? 'Verified again' : 'Change reapplied',
    effect: 'change',
    keys: keysOf({ ops, aliases }, [{ kind, id }]),
    undo: () => ops.update(kind, aliases.resolve(id), before),
    redo: () => ops.update(kind, aliases.resolve(id), after),
  };
}

async function recreate(ctx: CommandContext, entry: AnyItem): Promise<void> {
  const created = await ctx.ops.create(entry.kind, createBodyFor(entry));
  ctx.aliases.set(entry.item.id, created.id);
  // Restore the review state too: a verified item should come back verified.
  const status: ItemStatus = entry.item.status;
  if (status === 'verified') {
    await ctx.ops.update(entry.kind, created.id, { status } as UpdateBodies[ItemKind]);
  }
}

/**
 * Bring deleted `entries` back: restored as they were (same id, source, confidence, status)
 * where the server can; recreated as new items otherwise.
 */
async function restoreOrRecreate(ctx: CommandContext, entries: readonly AnyItem[]): Promise<void> {
  let back = new Set<string>();
  if (ctx.ops.restore) {
    const body: Required<ItemsRestore> = { pipes: [], fittings: [], fixtures: [] };
    for (const e of entries) {
      const item = { ...e.item, id: ctx.aliases.resolve(e.item.id) };
      if (e.kind === 'pipe') body.pipes.push(item as PipeOut);
      else if (e.kind === 'fitting') body.fittings.push(item as FittingOut);
      else body.fixtures.push(item as FixtureOut);
    }
    try {
      back = await ctx.ops.restore(body);
    } catch {
      back = new Set(); // e.g. a server without the restore endpoint: recreate below
    }
  }
  const rest = entries.filter((e) => !back.has(ctx.aliases.resolve(e.item.id)));
  await runLimited(rest.map((entry) => () => recreate(ctx, entry)));
}

/** `entry` was deleted. */
export function deletedCommand(ctx: CommandContext, entry: AnyItem, label: string): Command {
  const what = whatOf([entry]);
  return {
    label,
    undoneTitle: `${what} restored`,
    redoneTitle: `${what} deleted`,
    effect: 'delete',
    keys: keysOf(ctx, [{ kind: entry.kind, id: entry.item.id }]),
    undo: () => restoreOrRecreate(ctx, [entry]),
    redo: () => ctx.ops.remove(entry.kind, ctx.aliases.resolve(entry.item.id)),
  };
}

// ------------------------------------------------------------------ many items

function idsByKind(ctx: CommandContext, entries: readonly AnyItem[]) {
  const ids: Record<ItemKind, string[]> = { pipe: [], fitting: [], fixture: [] };
  for (const e of entries) ids[e.kind].push(ctx.aliases.resolve(e.item.id));
  return { pipe_ids: ids.pipe, fitting_ids: ids.fitting, fixture_ids: ids.fixture };
}

/** A bulk `update` or `verify` was applied to `entries` (their state BEFORE the change). */
export function bulkChangedCommand(
  ctx: CommandContext,
  entries: readonly AnyItem[],
  body: BulkItems,
  label: string,
): Command {
  const inverses = entries.map((entry) => {
    const patch =
      body.op === 'verify'
        ? ({ status: 'verified' } as UpdateBodies[ItemKind])
        : bulkPatchFor(entry.kind, body);
    return { entry, before: inversePatch(entry.item, patch) };
  });
  const verify = body.op === 'verify';
  return {
    label,
    undoneTitle: verify ? 'Verification undone' : 'Change reverted',
    redoneTitle: verify ? 'Verified again' : 'Change reapplied',
    effect: 'change',
    keys: keysOf(
      ctx,
      entries.map((e) => ({ kind: e.kind, id: e.item.id })),
    ),
    undo: async () => {
      await runLimited(
        inverses.map(
          ({ entry, before }) =>
            () =>
              ctx.ops.update(entry.kind, ctx.aliases.resolve(entry.item.id), before),
        ),
      );
    },
    redo: () => ctx.ops.bulk({ ...body, ...idsByKind(ctx, entries) }),
  };
}

/** `entries` were deleted in one bulk call. */
export function bulkDeletedCommand(
  ctx: CommandContext,
  entries: readonly AnyItem[],
  label: string,
): Command {
  const what = whatOf(entries);
  return {
    label,
    undoneTitle: `${what} restored`,
    redoneTitle: `${what} deleted`,
    effect: 'delete',
    keys: keysOf(
      ctx,
      entries.map((e) => ({ kind: e.kind, id: e.item.id })),
    ),
    undo: () => restoreOrRecreate(ctx, entries),
    redo: () => ctx.ops.bulk({ op: 'delete', ...idsByKind(ctx, entries) }),
  };
}

/** Fixtures created by count-by-example (possibly on several sheets). */
export function foundSimilarCommand(
  ctx: CommandContext,
  created: readonly FixtureOut[],
  label: string,
): Command {
  return {
    label,
    undoneTitle: 'Counted fixtures removed',
    redoneTitle: 'Fixtures counted again',
    effect: 'create',
    keys: keysOf(
      ctx,
      // Fixtures on other sheets are not in this viewer's lookup, so they are never selected.
      created.map((f) => ({ kind: 'fixture' as const, id: f.id })),
    ),
    // One bulk delete per sheet.
    undo: async () => {
      const bySheet = new Map<string, string[]>();
      for (const f of created) {
        const ids = bySheet.get(f.sheet_id) ?? [];
        ids.push(ctx.aliases.resolve(f.id));
        bySheet.set(f.sheet_id, ids);
      }
      for (const [sheetId, ids] of bySheet) {
        await ctx.ops.bulk({ op: 'delete', fixture_ids: ids }, sheetId);
      }
    },
    redo: async () => {
      await runLimited(
        created.map((f) => async () => {
          const body: FixtureCreate = { bbox: [...f.bbox], type: f.type, tag: f.tag };
          const again = await ctx.ops.create('fixture', body, f.sheet_id);
          ctx.aliases.set(f.id, again.id);
        }),
      );
    },
  };
}
