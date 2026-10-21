/**
 * "Showing 12 items from the takeoff" — shown above the canvas while items opened with
 * "Show on drawing" are traced. Zoom brings them back into view; the close button clears
 * the trace (and the `?highlight=` link).
 */
import { Locate, ScanEye, X } from 'lucide-react';

import { Button, IconButton } from '@/components/ui';
import { bboxesUnion } from '@/lib/geometry';

import { highlightMessage } from '../lib/highlight';
import { anyItemBBox, type AnyItem } from '../lib/items';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';

export function HighlightBar({ onDismiss }: { onDismiss?: () => void }) {
  const { store, controller } = useViewerServices();
  const { lookup } = useViewerModel();
  const highlight = useViewer((s) => s.highlight);
  const info = useViewer((s) => s.highlightInfo);
  if (!info) return null;

  const found = [...highlight].filter((k) => lookup.has(k)).length;
  const dismiss = () => {
    const selection = store.get().selection;
    const sameSelection =
      selection.size === highlight.size && [...selection].every((k) => highlight.has(k));
    store.set({
      highlight: new Set(),
      highlightInfo: null,
      ...(sameSelection ? { selection: new Set() } : {}),
    });
    onDismiss?.();
  };
  const zoom = () => {
    const box = bboxesUnion(
      [...highlight]
        .map((k) => lookup.get(k))
        .filter((e): e is AnyItem => Boolean(e))
        .map(anyItemBBox),
    );
    if (box) controller.frame(box);
    store.set({ selection: new Set(highlight) });
  };

  return (
    <div
      role="status"
      className="flex shrink-0 items-center gap-3 border-b border-warning/30 bg-warning-subtle px-4 py-1.5 text-sm text-ink"
    >
      <ScanEye className="size-4 shrink-0 text-warning" aria-hidden="true" />
      <p className="min-w-0 flex-1 truncate">
        <span className="font-medium">{highlightMessage(found, info.requested, info.source)}</span>
        {info.label ? <span className="text-ink-muted"> · {info.label}</span> : null}
      </p>
      {found > 0 ? (
        <Button variant="ghost" size="sm" leftIcon={<Locate />} onClick={zoom}>
          Zoom to {found === 1 ? 'it' : 'them'}
        </Button>
      ) : null}
      <IconButton label="Stop showing these items" icon={<X />} size="sm" onClick={dismiss} />
    </div>
  );
}
