/**
 * Where a pipe's material comes from, in words, for the inspector: the server resolves the
 * material the takeoff orders (`material`) and says on what basis (`material_source`):
 * "Estimator", 'Label "4"S PVC"', 'Label "4"S PVC" + Spec 22 13 16 2.2 (P3.0)',
 * "Spec 22 13 16 2.2 (P3.0), assumed above grade" or "Default catalog".
 */
import type { PipeOut } from '@/api/types';
import { UNKNOWN_SYSTEM, type Vocabulary } from '@/lib/systems';

const LABEL = /^Label "(.*)"(?:\s*\+\s*(.+))?$/;

/** "Spec 22 13 16 2.2 (P3.0)" → "the specification, 22 13 16 2.2 (P3.0)". */
function specWords(text: string): string {
  const t = text.trim();
  if (/^default catalog$/i.test(t)) return 'the project default';
  const m = /^Spec\s+(.+)$/i.exec(t);
  return m ? `the specification, ${m[1]}` : t;
}

export function materialBasis(
  pipe: Pick<PipeOut, 'material_source' | 'system' | 'size_in'>,
  vocab: Pick<Vocabulary, 'systemName' | 'sizeLabel'>,
): string | null {
  const source = pipe.material_source?.trim();
  if (!source) return null;
  if (source === 'Estimator') return 'Set by an estimator';
  if (source === 'Default catalog') {
    const system =
      pipe.system.toUpperCase() === UNKNOWN_SYSTEM ? null : vocab.systemName(pipe.system);
    const size = pipe.size_in != null ? vocab.sizeLabel(pipe.size_in) : null;
    const what = [system, size].filter(Boolean).join(' ');
    return what ? `Project default for ${what}` : 'Project default';
  }
  if (source === 'Pipe label') return 'From the pipe’s label on the drawing';
  const label = LABEL.exec(source);
  if (label) {
    const from = `From the drawing’s label (${label[1]})`;
    return label[2] ? `${from} and ${specWords(label[2])}` : from;
  }
  if (/^Spec\s/i.test(source)) {
    const words = specWords(source);
    return `From ${words}`;
  }
  return source;
}
