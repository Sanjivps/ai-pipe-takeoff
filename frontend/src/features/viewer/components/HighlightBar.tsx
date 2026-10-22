/**
 * "Showing 12 items from the takeoff" — shown above the canvas while items opened with
 * "Show on drawing" are traced. Zoom brings them back into view; the back link returns to
 * the tab they came from (takeoff, activity or comparison); the close button clears the
 * trace (and the `?highlight=` link).
 */
import { ArrowLeft, Locate, ScanEye, X } from 'lucide-react';
import { Link } from 'react-router-dom';

import { buttonClasses, Button, IconButton } from '@/components/ui';
import { bboxesUnion } from '@/lib/geometry';

import { BACK_LABELS, highlightBackHref, highlightMessage } from '../lib/highlight';
import { anyItemBBox, type AnyItem } from '../lib/items';
import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';

export function HighlightBar({ onDismiss }: { onDismiss?: () => void }) {
  const { store, controller, projectId } = useViewerServices();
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
      className="flex min-h-9 shrink-0 items-center gap-3 border-b border-info/20 bg-info-subtle py-1 pl-4 pr-2 text-sm text-ink duration-base animate-in fade-in-0 slide-in-from-top-1"
    >
      <ScanEye className="size-4 shrink-0 text-info" aria-hidden="true" />
      <p className="min-w-0 flex-1 truncate">
        <span className="font-medium">{highlightMessage(found, info.requested, info.source)}</span>
        {info.label ? (
          <span className="text-ink-muted" title={info.label}>
            {' '}
            · {info.label}
          </span>
        ) : null}
      </p>
      {found > 0 ? (
        <Button variant="ghost" size="sm" leftIcon={<Locate />} onClick={zoom}>
          Zoom to {found === 1 ? 'it' : 'them'}
        </Button>
      ) : null}
      <Link
        to={highlightBackHref(projectId, info.source, info.ref ?? null)}
        aria-label={BACK_LABELS[info.source]}
        className={buttonClasses({ variant: 'ghost', size: 'sm' })}
      >
        <ArrowLeft aria-hidden="true" />
        <span aria-hidden="true" className="max-sm:hidden">
          {BACK_LABELS[info.source]}
        </span>
      </Link>
      <IconButton label="Stop showing these items" icon={<X />} size="sm" onClick={dismiss} />
    </div>
  );
}
