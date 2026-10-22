import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { ItemKey } from '../lib/items';
import type { ViewerModel } from './context';
import { createStore, initialViewerState } from './store';
import type { Editor } from './useEditor';
import { useViewerActions } from './useViewerActions';
import type { ViewportController } from './viewportController';

function setup(reviewQueue: ItemKey[], state: Parameters<typeof initialViewerState>[0]) {
  const store = createStore(initialViewerState(state));
  const controller = {
    frame: vi.fn(),
    fitRect: vi.fn(),
    fit: vi.fn(),
  } as unknown as ViewportController;
  const verify = vi.fn(async () => {});
  const editor = { verify } as unknown as Editor;
  const model = {
    reviewQueue,
    lookup: { get: () => undefined },
  } as unknown as ViewerModel;
  const { result } = renderHook(() => useViewerActions(store, controller, editor, model));
  return { store, actions: result.current, verify };
}

describe('verifySelection', () => {
  it('moves on from the item the review loop is on after an edit took it out of the queue', () => {
    // b was at index 1; fixing its size removed it, so c slid into its place.
    const { store, actions, verify } = setup(['pipe:a', 'pipe:c', 'pipe:d'], {
      selection: new Set<ItemKey>(['pipe:b']),
      reviewKey: 'pipe:b',
      reviewIndex: 1,
    });
    actions.verifySelection();
    expect(verify).toHaveBeenCalledWith(['pipe:b']);
    expect([...store.get().selection]).toEqual(['pipe:c']);
    expect(store.get().reviewKey).toBe('pipe:c');
    expect(store.get().reviewIndex).toBe(1);
  });

  it('continues from a flagged item still in the queue', () => {
    const { store, actions } = setup(['pipe:a', 'pipe:b', 'pipe:c'], {
      selection: new Set<ItemKey>(['pipe:b']),
    });
    actions.verifySelection();
    expect([...store.get().selection]).toEqual(['pipe:c']);
  });

  it('only verifies an item outside the review loop', () => {
    const { store, actions, verify } = setup(['pipe:a'], {
      selection: new Set<ItemKey>(['pipe:z']),
      reviewKey: 'pipe:a',
      reviewIndex: 0,
    });
    actions.verifySelection();
    expect(verify).toHaveBeenCalledWith(['pipe:z']);
    expect([...store.get().selection]).toEqual(['pipe:z']);
  });

  it('stepReview remembers the item it went to', () => {
    const { store, actions } = setup(['pipe:a', 'pipe:b'], {});
    actions.stepReview(1);
    expect(store.get().reviewKey).toBe('pipe:a');
    expect(store.get().reviewIndex).toBe(0);
  });
});
