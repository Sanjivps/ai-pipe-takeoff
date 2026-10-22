/**
 * Screen-reader feedback for the review loop: when N / Shift+N, or Enter (verify and next),
 * moves to an item, a polite status says what it is, why it needs review and how many are
 * left ("Reducer, 4 inch, Sanitary / Waste. Needs review: unclear on the drawing. 37 left.").
 * Focus never moves, so the single-letter keys keep working.
 */
import { useEffect, useRef, useState } from 'react';

import { UNKNOWN_SYSTEM, useVocabulary, type Vocabulary } from '@/lib/systems';

import type { AnyItem } from '../lib/items';
import { needsReview, reviewReasonLabels } from '../lib/review';
import { useViewerModel } from '../state/context';
import { useViewer } from '../state/store';
import { fittingName, fixtureName } from '../vocabulary';

const ANNOUNCE_DELAY_MS = 250;

/** '1-1/2"' → '1-1/2 inch', so it is read as a size. */
const spokenSize = (vocab: Vocabulary, size: number | null): string | null =>
  size == null ? null : vocab.sizeLabel(size).replace(/"$/, ' inch');

const systemWords = (vocab: Vocabulary, code: string): string =>
  code.toUpperCase() === UNKNOWN_SYSTEM ? 'no system' : vocab.systemName(code);

function reviewAnnouncement(
  vocab: Vocabulary,
  entry: AnyItem,
  left: number,
  counts: boolean,
): string {
  let what: string[];
  switch (entry.kind) {
    case 'pipe':
      what = [
        'Pipe',
        spokenSize(vocab, entry.item.size_in) ?? 'no size',
        systemWords(vocab, entry.item.system),
      ];
      break;
    case 'fitting':
      what = [
        fittingName(vocab, entry.item.type),
        spokenSize(vocab, entry.item.size_in) ?? 'no size',
        systemWords(vocab, entry.item.system),
      ];
      break;
    case 'fixture':
      what = [fixtureName(vocab, entry.item.type), ...(entry.item.tag ? [entry.item.tag] : [])];
      break;
  }
  const reasons = reviewReasonLabels(entry);
  const why =
    counts && needsReview(entry)
      ? ` Needs review: ${reasons.map((r) => r.charAt(0).toLowerCase() + r.slice(1)).join('; ')}.`
      : '';
  return `${what.join(', ')}.${why} ${left} left.`;
}

export function ReviewAnnouncer() {
  const { lookup, reviewQueue, countsForReview } = useViewerModel();
  const vocab = useVocabulary();
  const reviewKey = useViewer((s) => s.reviewKey);
  const reviewIndex = useViewer((s) => s.reviewIndex);
  const [text, setText] = useState('');
  // The latest model, read when announcing: after Enter the verify lands a moment after the
  // step, and the count must not include the item just verified.
  const latest = useRef({ lookup, reviewQueue, vocab, countsForReview });
  latest.current = { lookup, reviewQueue, vocab, countsForReview };

  // Only on a step of the review loop (reviewKey / reviewIndex change), not on every edit.
  useEffect(() => {
    if (!reviewKey) return;
    const timer = window.setTimeout(() => {
      const { lookup: l, reviewQueue: q, vocab: v, countsForReview: c } = latest.current;
      const entry = l.get(reviewKey);
      if (entry) setText(reviewAnnouncement(v, entry, q.length, c(entry)));
    }, ANNOUNCE_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [reviewKey, reviewIndex]);

  return (
    <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
      {text}
    </div>
  );
}
