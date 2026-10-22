/**
 * Viewer-specific data access built on the shared hooks in `@/api/hooks`.
 *
 * `useItemOps` adapts the per-kind mutation hooks (which carry optimistic cache updates and
 * the global error toasts) to the small `ItemOps` interface the undoable commands use. Calls
 * that target a different sheet (count-by-example across the project) go to the client
 * directly and refresh that sheet's cache.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef } from 'react';

import * as api from '@/api/client';
import {
  invalidateProjectDerived,
  queryKeys,
  useBulkItems,
  useCreateFitting,
  useCreateFixture,
  useCreatePipe,
  useDeleteFitting,
  useDeleteFixture,
  useDeletePipe,
  useRestoreItems,
  useUpdateFitting,
  useUpdateFixture,
  useUpdatePipe,
} from '@/api/hooks';
import type {
  BulkItems,
  FittingCreate,
  FittingUpdate,
  FixtureCreate,
  FixtureUpdate,
  ItemKind,
  ItemsRestore,
  PipeCreate,
  PipeUpdate,
} from '@/api/types';
import { errorMessage } from '@/api/queryClient';
import { toast } from '@/components/ui';

import type { CreateBodies, ItemOps, UpdateBodies } from './lib/commands';

/** Stable `ItemOps` for one sheet. */
export function useItemOps(sheetId: string, projectId: string): ItemOps {
  const qc = useQueryClient();
  const mutations = {
    createPipe: useCreatePipe(sheetId),
    updatePipe: useUpdatePipe(sheetId),
    deletePipe: useDeletePipe(sheetId),
    createFitting: useCreateFitting(sheetId),
    updateFitting: useUpdateFitting(sheetId),
    deleteFitting: useDeleteFitting(sheetId),
    createFixture: useCreateFixture(sheetId),
    updateFixture: useUpdateFixture(sheetId),
    deleteFixture: useDeleteFixture(sheetId),
    bulk: useBulkItems(sheetId),
    restore: useRestoreItems(sheetId),
  };
  // Mutation objects change identity every render; read the latest through a ref.
  const ref = useRef(mutations);
  useEffect(() => {
    ref.current = mutations;
  });

  return useMemo<ItemOps>(() => {
    /** Another sheet: call the API directly, then refresh what it affects. */
    const foreign = async <T>(otherSheetId: string, run: () => Promise<T>): Promise<T> => {
      try {
        return await run();
      } catch (error) {
        toast.error('Couldn’t update another sheet', errorMessage(error));
        throw error;
      } finally {
        void qc.invalidateQueries({ queryKey: queryKeys.sheetDetail(otherSheetId) });
        invalidateProjectDerived(qc, projectId);
      }
    };

    const create = async <K extends ItemKind>(
      kind: K,
      body: CreateBodies[K],
      target?: string,
    ): Promise<{ id: string }> => {
      if (target && target !== sheetId) {
        return foreign<{ id: string }>(target, () => {
          switch (kind) {
            case 'pipe':
              return api.createPipe(target, body as PipeCreate);
            case 'fitting':
              return api.createFitting(target, body as FittingCreate);
            default:
              return api.createFixture(target, body as FixtureCreate);
          }
        });
      }
      const m = ref.current;
      switch (kind) {
        case 'pipe':
          return m.createPipe.mutateAsync(body as PipeCreate);
        case 'fitting':
          return m.createFitting.mutateAsync(body as FittingCreate);
        default:
          return m.createFixture.mutateAsync(body as FixtureCreate);
      }
    };

    const update = async <K extends ItemKind>(
      kind: K,
      id: string,
      patch: UpdateBodies[K],
    ): Promise<void> => {
      const m = ref.current;
      switch (kind) {
        case 'pipe':
          await m.updatePipe.mutateAsync({ id, patch: patch as PipeUpdate });
          return;
        case 'fitting':
          await m.updateFitting.mutateAsync({ id, patch: patch as FittingUpdate });
          return;
        default:
          await m.updateFixture.mutateAsync({ id, patch: patch as FixtureUpdate });
      }
    };

    const remove = async (kind: ItemKind, id: string): Promise<void> => {
      const m = ref.current;
      switch (kind) {
        case 'pipe':
          return m.deletePipe.mutateAsync(id);
        case 'fitting':
          return m.deleteFitting.mutateAsync(id);
        default:
          return m.deleteFixture.mutateAsync(id);
      }
    };

    const bulk = async (body: BulkItems, target?: string): Promise<void> => {
      if (target && target !== sheetId) {
        await foreign(target, () => api.bulkItems(target, body));
        return;
      }
      await ref.current.bulk.mutateAsync(body);
    };

    /** Undo of a delete on this sheet: the ids that came back as they were. */
    const restore = async (body: ItemsRestore): Promise<Set<string>> => {
      const detail = await ref.current.restore.mutateAsync(body);
      return new Set(
        [...detail.pipes, ...detail.fittings, ...detail.fixtures].map((item) => item.id),
      );
    };

    return { create, update, remove, bulk, restore };
  }, [qc, sheetId, projectId]);
}
