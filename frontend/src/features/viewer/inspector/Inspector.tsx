/** Right-hand panel: the selected item(s), or the sheet when nothing is selected. */
import { useMemo } from 'react';

import type { AnyItem } from '../lib/items';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';
import { ItemInspector } from './ItemInspector';
import { MultiInspector } from './MultiInspector';
import { ReviewAnnouncer } from './ReviewAnnouncer';
import { SheetPanel } from './SheetPanel';

export function Inspector() {
  const { lookup } = useViewerModel();
  const selection = useViewer((s) => s.selection);
  const { keys, entries } = useMemo(() => {
    const present = [...selection].filter((k) => lookup.has(k));
    return {
      keys: present,
      entries: present.map((k) => lookup.get(k)).filter((e): e is AnyItem => Boolean(e)),
    };
  }, [selection, lookup]);

  return (
    <aside
      aria-label={entries.length === 0 ? 'Sheet details' : 'Selection'}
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
