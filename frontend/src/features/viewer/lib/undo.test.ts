import { describe, expect, it, vi } from 'vitest';

import type { BulkItems } from '@/api/types';
import { makeFitting, makeFixture, makePipe } from '@/test/fixtures';

import {
  bulkChangedCommand,
  bulkDeletedCommand,
  bulkPatchFor,
  createBodyFor,
  createdCommand,
  deletedCommand,
  describeEntries,
  foundSimilarCommand,
  inversePatch,
  updatedCommand,
  type CommandContext,
  type ItemOps,
} from './commands';
import { IdAliases, runLimited, UndoStack, type Command } from './undo';

function recorder() {
  const log: string[] = [];
  const cmd = (name: string): Command => ({
    label: name,
    undo: () => {
      log.push(`undo ${name}`);
      return Promise.resolve();
    },
    redo: () => {
      log.push(`redo ${name}`);
      return Promise.resolve();
    },
  });
  return { log, cmd };
}

describe('UndoStack', () => {
  it('undoes and redoes in LIFO order', async () => {
    const { log, cmd } = recorder();
    const stack = new UndoStack();
    stack.push(cmd('a'));
    stack.push(cmd('b'));
    expect(stack.getSnapshot()).toMatchObject({ canUndo: true, canRedo: false, undoLabel: 'b' });
    await stack.undo();
    await stack.undo();
    expect(await stack.undo()).toBeNull();
    await stack.redo();
    expect(log).toEqual(['undo b', 'undo a', 'redo a']);
    expect(stack.getSnapshot()).toMatchObject({ undoLabel: 'a', redoLabel: 'b' });
  });

  it('clears redo history on a new command', async () => {
    const { cmd } = recorder();
    const stack = new UndoStack();
    stack.push(cmd('a'));
    await stack.undo();
    expect(stack.canRedo).toBe(true);
    stack.push(cmd('b'));
    expect(stack.canRedo).toBe(false);
  });

  it('respects the history limit', async () => {
    const { log, cmd } = recorder();
    const stack = new UndoStack(2);
    stack.push(cmd('a'));
    stack.push(cmd('b'));
    stack.push(cmd('c'));
    await stack.undo();
    await stack.undo();
    expect(await stack.undo()).toBeNull();
    expect(log).toEqual(['undo c', 'undo b']);
  });

  it('runs operations one at a time', async () => {
    const order: string[] = [];
    let release!: () => void;
    const slow: Command = {
      label: 'slow',
      undo: () =>
        new Promise<void>((resolve) => {
          order.push('slow start');
          release = () => {
            order.push('slow end');
            resolve();
          };
        }),
      redo: () => Promise.resolve(),
    };
    const fast: Command = {
      label: 'fast',
      undo: () => {
        order.push('fast');
        return Promise.resolve();
      },
      redo: () => Promise.resolve(),
    };
    const stack = new UndoStack();
    stack.push(fast);
    stack.push(slow);
    const first = stack.undo();
    const second = stack.undo();
    await Promise.resolve();
    expect(stack.busy).toBe(true);
    release();
    await first;
    await second;
    expect(order).toEqual(['slow start', 'slow end', 'fast']);
    expect(stack.busy).toBe(false);
  });

  it('keeps a failed command on the stack and rethrows', async () => {
    const stack = new UndoStack();
    const failing: Command = {
      label: 'x',
      undo: () => Promise.reject(new Error('offline')),
      redo: () => Promise.resolve(),
    };
    stack.push(failing);
    await expect(stack.undo()).rejects.toThrow('offline');
    expect(stack.canUndo).toBe(true);
    expect(stack.canRedo).toBe(false);
    // The queue still works after a failure.
    failing.undo = () => Promise.resolve();
    await expect(stack.undo()).resolves.toBe(failing);
  });

  it('notifies subscribers and caches snapshots', () => {
    const stack = new UndoStack();
    const listener = vi.fn();
    const unsubscribe = stack.subscribe(listener);
    const s1 = stack.getSnapshot();
    expect(stack.getSnapshot()).toBe(s1);
    stack.push(recorder().cmd('a'));
    expect(listener).toHaveBeenCalled();
    expect(stack.getSnapshot()).not.toBe(s1);
    unsubscribe();
  });
});

describe('IdAliases', () => {
  it('resolves recreated ids, including intermediate ones', () => {
    const aliases = new IdAliases();
    expect(aliases.resolve('a')).toBe('a');
    aliases.set('a', 'b');
    expect(aliases.resolve('a')).toBe('b');
    aliases.set('a', 'c');
    expect(aliases.resolve('a')).toBe('c');
    expect(aliases.resolve('b')).toBe('c');
  });
});

describe('runLimited', () => {
  it('bounds concurrency and preserves order', async () => {
    let active = 0;
    let peak = 0;
    const tasks = Array.from({ length: 10 }, (_, i) => async () => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise((r) => setTimeout(r, 1));
      active -= 1;
      return i;
    });
    expect(await runLimited(tasks, 3)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(peak).toBeLessThanOrEqual(3);
  });

  it('rejects with the first error after all tasks settle', async () => {
    const done: number[] = [];
    const tasks = [
      () => Promise.reject(new Error('first')),
      () => {
        done.push(1);
        return Promise.resolve(1);
      },
    ];
    await expect(runLimited(tasks, 1)).rejects.toThrow('first');
    expect(done).toEqual([1]);
  });
});

// ------------------------------------------------------------------ commands

/** In-memory server used to check that commands invert each other. */
function fakeServer() {
  let counter = 0;
  const rows = new Map<string, Record<string, unknown>>();
  const calls: string[] = [];
  const ops: ItemOps = {
    create: (kind, body, sheetId) => {
      counter += 1;
      const id = `${kind}-new-${counter}`;
      rows.set(id, { ...(body as object), status: 'auto', sheet: sheetId ?? 'here' });
      calls.push(`create ${kind}${sheetId ? `@${sheetId}` : ''}`);
      return Promise.resolve({ id });
    },
    update: (kind, id, patch) => {
      const row = rows.get(id);
      if (!row) return Promise.reject(new Error(`missing ${id}`));
      const status = (patch as { status?: string }).status ?? 'edited';
      rows.set(id, { ...row, ...(patch as object), status });
      calls.push(`update ${kind} ${id}`);
      return Promise.resolve();
    },
    remove: (kind, id) => {
      if (!rows.delete(id)) return Promise.reject(new Error(`missing ${id}`));
      calls.push(`remove ${kind} ${id}`);
      return Promise.resolve();
    },
    bulk: (body: BulkItems, sheetId) => {
      calls.push(`bulk ${body.op}${sheetId ? `@${sheetId}` : ''}`);
      const ids = [
        ...(body.pipe_ids ?? []),
        ...(body.fitting_ids ?? []),
        ...(body.fixture_ids ?? []),
      ];
      for (const id of ids) {
        if (body.op === 'delete') rows.delete(id);
        else if (body.op === 'verify') rows.set(id, { ...rows.get(id), status: 'verified' });
        else {
          const patch = Object.fromEntries(
            Object.entries({
              system: body.system,
              size_in: body.size_in,
              existing: body.existing,
            }).filter(([, v]) => v != null),
          );
          rows.set(id, { ...rows.get(id), ...patch, status: 'edited' });
        }
      }
      return Promise.resolve();
    },
  };
  return { ops, rows, calls };
}

describe('item commands', () => {
  it('builds create bodies and inverse patches', () => {
    const pipe = makePipe({ id: 'p', system: 'SAN', size_in: 4, status: 'auto' });
    expect(createBodyFor({ kind: 'pipe', item: pipe })).toMatchObject({
      system: 'SAN',
      size_in: 4,
      points: pipe.points,
    });
    expect(inversePatch<'pipe'>(pipe, { system: 'VENT', size_in: undefined })).toEqual({
      system: 'SAN',
      status: 'auto',
    });
    const fixture = makeFixture({ bbox: [1, 2, 3, 4] });
    const inverse = inversePatch<'fixture'>(fixture, { bbox: [0, 0, 1, 1] });
    expect(inverse.bbox).toEqual([1, 2, 3, 4]);
    expect(inverse.bbox).not.toBe(fixture.bbox);
  });

  it('maps bulk fields per kind', () => {
    const body: BulkItems = { op: 'update', system: 'CW', size_in: 2, existing: null, type: 'tee' };
    expect(bulkPatchFor('pipe', body)).toEqual({ system: 'CW', size_in: 2 });
    expect(bulkPatchFor('fitting', body)).toEqual({ system: 'CW', size_in: 2, type: 'tee' });
    expect(bulkPatchFor('fixture', body)).toEqual({ type: 'tee' });
    // "Existing" applies to pipes and fittings, never fixtures.
    const existing: BulkItems = { op: 'update', existing: true };
    expect(bulkPatchFor('pipe', existing)).toEqual({ existing: true });
    expect(bulkPatchFor('fitting', existing)).toEqual({ existing: true });
    expect(bulkPatchFor('fixture', existing)).toEqual({});
  });

  it('recreates existing fittings as existing', () => {
    expect(createBodyFor({ kind: 'fitting', item: makeFitting({ existing: true }) })).toMatchObject(
      { existing: true },
    );
  });

  it('describes selections', () => {
    expect(
      describeEntries([
        { kind: 'pipe', item: makePipe() },
        { kind: 'pipe', item: makePipe() },
        { kind: 'fixture', item: makeFixture() },
      ]),
    ).toBe('2 pipes and 1 fixture');
    expect(describeEntries([])).toBe('nothing');
  });

  it('create -> undo deletes, redo recreates under a new id', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const { id } = await server.ops.create('pipe', {
      points: [
        [0, 0],
        [1, 1],
      ],
    });
    const cmd = createdCommand(
      ctx,
      'pipe',
      id,
      {
        points: [
          [0, 0],
          [1, 1],
        ],
      },
      'Draw pipe',
    );
    await cmd.undo();
    expect(server.rows.has(id)).toBe(false);
    await cmd.redo();
    const current = ctx.aliases.resolve(id);
    expect(current).not.toBe(id);
    expect(server.rows.has(current)).toBe(true);
    await cmd.undo();
    expect(server.rows.size).toBe(0);
  });

  it('update -> undo restores values and status', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    server.rows.set('p', { system: 'SAN', size_in: 4, status: 'auto' });
    const pipe = makePipe({ id: 'p', system: 'SAN', size_in: 4, status: 'auto' });
    const after = { system: 'VENT' };
    await server.ops.update('pipe', 'p', after);
    const cmd = updatedCommand(ctx, 'pipe', 'p', inversePatch<'pipe'>(pipe, after), after, 'x');
    await cmd.undo();
    expect(server.rows.get('p')).toMatchObject({ system: 'SAN', status: 'auto' });
    await cmd.redo();
    expect(server.rows.get('p')).toMatchObject({ system: 'VENT', status: 'edited' });
  });

  it('delete -> undo recreates (keeping verified), then later edits follow the new id', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const pipe = makePipe({ id: 'p', status: 'verified' });
    server.rows.set('p', { status: 'verified' });
    await server.ops.remove('pipe', 'p');
    const del = deletedCommand(ctx, { kind: 'pipe', item: pipe }, 'Delete pipe');
    await del.undo();
    const restored = ctx.aliases.resolve('p');
    expect(server.rows.get(restored)).toMatchObject({ status: 'verified' });
    // An update recorded against the original id still works.
    const upd = updatedCommand(ctx, 'pipe', 'p', { system: 'SAN' }, { system: 'CW' }, 'x');
    await upd.redo();
    expect(server.rows.get(restored)).toMatchObject({ system: 'CW' });
    await del.redo();
    expect(server.rows.size).toBe(0);
  });

  it('delete -> undo restores the original record where the server can, recreates the rest', async () => {
    const server = fakeServer();
    const restorable = new Set(['p1']);
    const ops: ItemOps = {
      ...server.ops,
      restore: (body) => {
        server.calls.push('restore');
        const back = new Set<string>();
        for (const item of [...(body.pipes ?? []), ...(body.fixtures ?? [])]) {
          if (!restorable.has(item.id)) continue;
          server.rows.set(item.id, { ...item });
          back.add(item.id);
        }
        return Promise.resolve(back);
      },
    };
    const ctx: CommandContext = { ops, aliases: new IdAliases() };
    const p1 = makePipe({ id: 'p1', source: 'auto', confidence: 0.9 });
    const f1 = makeFixture({ id: 'f1' });
    const cmd = bulkDeletedCommand(
      ctx,
      [
        { kind: 'pipe', item: p1 },
        { kind: 'fixture', item: f1 },
      ],
      'Delete',
    );
    await cmd.undo();
    expect(server.rows.get('p1')).toMatchObject({ id: 'p1', source: 'auto', confidence: 0.9 });
    expect(ctx.aliases.resolve('p1')).toBe('p1');
    // f1 was refused: recreated under a new id that later commands follow.
    expect(ctx.aliases.resolve('f1')).not.toBe('f1');
    expect(server.calls).toEqual(['restore', 'create fixture']);

    // A server without the endpoint (the call fails): everything is recreated.
    const old = fakeServer();
    const ctx2: CommandContext = {
      ops: { ...old.ops, restore: () => Promise.reject(new Error('404')) },
      aliases: new IdAliases(),
    };
    await deletedCommand(ctx2, { kind: 'pipe', item: p1 }, 'Delete').undo();
    expect(old.calls).toEqual(['create pipe']);
  });

  it('bulk change -> undo restores each item individually; redo re-applies in bulk', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const p1 = makePipe({ id: 'p1', system: 'SAN', size_in: 4 });
    const p2 = makePipe({ id: 'p2', system: 'VENT', size_in: null, status: 'edited' });
    server.rows.set('p1', { system: 'SAN', size_in: 4, status: 'auto' });
    server.rows.set('p2', { system: 'VENT', size_in: null, status: 'edited' });
    const body: BulkItems = { op: 'update', pipe_ids: ['p1', 'p2'], system: 'CW' };
    await server.ops.bulk(body);
    const entries = [
      { kind: 'pipe' as const, item: p1 },
      { kind: 'pipe' as const, item: p2 },
    ];
    const cmd = bulkChangedCommand(ctx, entries, body, 'Set system');
    await cmd.undo();
    expect(server.rows.get('p1')).toMatchObject({ system: 'SAN', status: 'auto' });
    expect(server.rows.get('p2')).toMatchObject({ system: 'VENT', status: 'edited' });
    await cmd.redo();
    expect(server.rows.get('p2')).toMatchObject({ system: 'CW' });
  });

  it('bulk verify -> undo restores previous status', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const p1 = makePipe({ id: 'p1', status: 'auto' });
    server.rows.set('p1', { status: 'auto' });
    const body: BulkItems = { op: 'verify', pipe_ids: ['p1'] };
    await server.ops.bulk(body);
    const cmd = bulkChangedCommand(ctx, [{ kind: 'pipe', item: p1 }], body, 'Verify');
    await cmd.undo();
    expect(server.rows.get('p1')).toMatchObject({ status: 'auto' });
  });

  it('bulk delete -> undo recreates all, redo deletes the recreated ids', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const p1 = makePipe({ id: 'p1' });
    const f1 = makeFixture({ id: 'f1' });
    const cmd = bulkDeletedCommand(
      ctx,
      [
        { kind: 'pipe', item: p1 },
        { kind: 'fixture', item: f1 },
      ],
      'Delete',
    );
    await cmd.undo();
    expect(server.rows.size).toBe(2);
    await cmd.redo();
    expect(server.rows.size).toBe(0);
  });

  it('count-by-example undo deletes per sheet; redo recreates on the right sheets', async () => {
    const server = fakeServer();
    const ctx: CommandContext = { ops: server.ops, aliases: new IdAliases() };
    const here = makeFixture({ id: 'h', sheet_id: 's1' });
    const there = makeFixture({ id: 't', sheet_id: 's2' });
    server.rows.set('h', {});
    server.rows.set('t', {});
    const cmd = foundSimilarCommand(ctx, [here, there], 'Count by example');
    await cmd.undo();
    expect(server.calls).toEqual(['bulk delete@s1', 'bulk delete@s2']);
    expect(server.rows.size).toBe(0);
    await cmd.redo();
    expect(server.calls.slice(2).sort()).toEqual(['create fixture@s1', 'create fixture@s2']);
    expect(server.rows.size).toBe(2);
  });
});
