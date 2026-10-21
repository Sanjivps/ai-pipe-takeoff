/** Vocabulary lookups (system, fitting and fixture names) for `changeRows`. */
import { useMemo } from 'react';

import { useVocabulary } from '@/lib/systems';

import { fittingName, fixtureName } from '@/features/viewer/vocabulary';

import type { NameLookups } from './historyModel';

export function useNameLookups(): NameLookups {
  const vocab = useVocabulary();
  return useMemo(
    () => ({
      systemName: (code) => vocab.systemName(code),
      fittingName: (code) => fittingName(vocab, code) || '—',
      fixtureName: (code) => fixtureName(vocab, code) || '—',
    }),
    [vocab],
  );
}
