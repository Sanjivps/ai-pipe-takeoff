/**
 * Keyboard shortcuts of the sheet viewer (see `tools.ts` for the documented list) plus
 * hold-Space-to-pan.
 */
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

import { useSheets } from '@/api/hooks';
import { isEditableTarget, useHotkeys } from '@/lib/useHotkeys';

import { ZOOM_STEP } from '../lib/viewport';
import { TOOLS } from '../tools';
import type { ViewerServices } from './context';
import { useViewer } from './store';

export interface HotkeyNav {
  sheetHref: (sheetId: string) => string;
}

export function useViewerHotkeys(services: ViewerServices, nav: HotkeyNav): void {
  const { store, controller, actions, editor, projectId, sheetId } = services;
  const navigate = useNavigate();
  const { data: sheets } = useSheets(projectId);
  const modal = useViewer((s) => Boolean(s.calibration || s.exampleBox || s.helpOpen));

  const goSheet = (offset: number) => {
    if (!sheets) return;
    const i = sheets.findIndex((s) => s.id === sheetId);
    const target = i >= 0 ? sheets[i + offset] : undefined;
    if (target) navigate(nav.sheetHref(target.id));
  };

  const toolKeys = Object.fromEntries(TOOLS.map((t) => [t.key, () => actions.setTool(t.id)]));

  useHotkeys(
    {
      ...toolKeys,
      n: () => actions.stepReview(1),
      'shift+n': () => actions.stepReview(-1),
      enter: () => {
        if (!actions.finishDraft()) actions.verifySelection();
      },
      escape: () => actions.cancel(),
      'delete, backspace': () => {
        if (!actions.removeLastPoint()) actions.deleteSelection();
      },
      'mod+z': () => void editor.undo(),
      'shift+mod+z, mod+y': () => void editor.redo(),
      'mod+a': () => actions.selectAll(),
      '0, shift+1': () => controller.fit(),
      'plus, =': () => controller.zoomBy(ZOOM_STEP),
      minus: () => controller.zoomBy(1 / ZOOM_STEP),
      z: () => actions.zoomToSelection(),
      t: () => store.set((s) => ({ tableOpen: !s.tableOpen })),
      '[': () => goSheet(-1),
      ']': () => goSheet(1),
      '?': () => store.set({ helpOpen: true }),
    },
    { enabled: !modal, repeat: false },
  );

  // Hold Space to pan with any tool.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.code !== 'Space' && e.key !== ' ') return;
      if (isEditableTarget(e.target)) return;
      // A keyboard-focused control keeps Space for activation; after a mouse click it pans.
      const el = e.target instanceof HTMLElement ? e.target : null;
      if (
        el?.closest('button,[role=button],[role=radio],[role=tab],a') &&
        safeMatches(el, ':focus-visible')
      )
        return;
      e.preventDefault();
      if (!e.repeat && !store.get().tempPan) store.set({ tempPan: true });
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === 'Space' || e.key === ' ') store.set({ tempPan: false });
    };
    const blur = () => store.set({ tempPan: false });
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', blur);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('blur', blur);
    };
  }, [store]);
}

function safeMatches(el: Element, selector: string): boolean {
  try {
    return el.matches(selector);
  } catch {
    return false;
  }
}
