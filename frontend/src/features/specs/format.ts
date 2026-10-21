/** Text for specification material rules (Settings, tests). */
import { formatSize } from '@/lib/format';

import type { SpecMaterialRuleOut } from './types';

export function sizeRangeText(min: number, max: number): string {
  if (min <= 0 && max >= 99) return 'All sizes';
  if (min <= 0) return `${formatSize(max)} and smaller`;
  if (max >= 99) return `${formatSize(min)} and larger`;
  return `${formatSize(min)} to ${formatSize(max)}`;
}

/** "P3.0 · 22 13 16 ¶2.1" */
export function sourceText(rule: SpecMaterialRuleOut): string {
  const s = rule.source;
  const para = s.paragraph ? ` ¶${s.paragraph}` : '';
  return `${s.sheet_number ? `${s.sheet_number} · ` : ''}${s.section}${para}`;
}
