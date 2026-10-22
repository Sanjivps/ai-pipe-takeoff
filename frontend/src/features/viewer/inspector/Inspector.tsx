/** Right-hand panel: the selected item(s), or the sheet when nothing is selected. */
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react';

import type { AnyItem } from '../lib/items';
import { focusDrawing, focusLost } from '../lib/focus';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';
import { ItemInspector } from './ItemInspector';
import { MultiInspector } from './MultiInspector';
import { ReviewAnnouncer } from './ReviewAnnouncer';
import { SheetPanel } from './SheetPanel';

/**
 * Keeps keyboard focus in the panel when the control that had it goes away: Mark verified
 * moves on to the next item (a new inspector), Delete swaps in the sheet panel, and a
 * verified item's button turns into the word "Verified". Only when focus was in the panel:
 * someone working from the drawing keeps focus on the drawing.
 */
function useKeepFocus(asideRef: React.RefObject<HTMLElement | null>) {
  const wasInside = useRef(false);

  useEffect(() => {
    const aside = asideRef.current;
    if (!aside) return;
    // Focus that lands anywhere decides: in the panel or not. A removed element fires no
    // focusin elsewhere, so `wasInside` still holds after its inspector unmounts.
    const onFocusIn = (e: FocusEvent) => {
      wasInside.current = e.target instanceof Node && aside.contains(e.target);
    };
    // Focus dropped to nowhere (a click on a blank part of the page) while the element is
    // still there: the person left the panel. A removal leaves it disconnected instead.
    const onFocusOut = (e: FocusEvent) => {
      if (e.relatedTarget || !aside.contains(e.target as Node)) return;
      const from = e.target as Node;
      queueMicrotask(() => {
        if (from.isConnected && focusLost()) wasInside.current = false;
      });
    };
    document.addEventListener('focusin', onFocusIn, true);
    aside.addEventListener('focusout', onFocusOut, true);
    return () => {
      document.removeEventListener('focusin', onFocusIn, true);
      aside.removeEventListener('focusout', onFocusOut, true);
    };
  }, [asideRef]);

  // After every render: the inspector re-renders with each change to the selection or to the
  // item (verified, edited, deleted).
  useLayoutEffect(() => {
    const aside = asideRef.current;
    if (!aside || !wasInside.current || !focusLost()) return;
    // The item's primary action (Mark verified, Accept suggestion, Verify 3), else its heading.
    const target =
      aside.querySelector<HTMLElement>('[data-inspector-primary]') ??
      aside.querySelector<HTMLElement>('[data-inspector-heading]');
    if (target) {
      target.focus({ preventScroll: true });
      return;
    }
    // Nothing selected any more (deleted): back to the drawing, where Enter, N and Del keep
    // working; the sheet panel's heading if there is no drawing.
    if (!focusDrawing())
      aside.querySelector<HTMLElement>('[data-sheet-heading]')?.focus({ preventScroll: true });
  });
}

export function Inspector() {
  const { lookup } = useViewerModel();
  const selection = useViewer((s) => s.selection);
  const asideRef = useRef<HTMLElement>(null);
  const { keys, entries } = useMemo(() => {
    const present = [...selection].filter((k) => lookup.has(k));
    return {
      keys: present,
      entries: present.map((k) => lookup.get(k)).filter((e): e is AnyItem => Boolean(e)),
    };
  }, [selection, lookup]);
  useKeepFocus(asideRef);

  return (
    <aside
      ref={asideRef}
      aria-label={entries.length === 0 ? 'Sheet details' : 'Selection'}
      data-viewer-inspector=""
      className="flex w-[320px] shrink-0 flex-col border-l border-line bg-surface max-lg:w-[280px]"
    >
      {entries.length === 0 ? (
        <SheetPanel />
      ) : entries.length === 1 ? (
        <ItemInspector key={keys[0]} entry={entries[0]!} />
      ) : (
        <MultiInspector entries={entries} keys={keys} />
      )}
      <ReviewAnnouncer />
    </aside>
  );
}
