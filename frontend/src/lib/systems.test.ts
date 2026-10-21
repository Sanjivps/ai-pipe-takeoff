import { describe, expect, it } from 'vitest';

import { makeMeta } from '@/test/fixtures';

import {
  buildVocabulary,
  disciplineLabel,
  FALLBACK_SYSTEM_COLOR,
  readableTextColor,
  sheetKindText,
  sheetTypeLabel,
} from './systems';

describe('buildVocabulary', () => {
  it('uses fallbacks before meta loads', () => {
    const vocab = buildVocabulary(undefined);
    expect(vocab.loaded).toBe(false);
    expect(vocab.systemName('SAN')).toBe('Sanitary / Waste');
    expect(vocab.systemColor('CW')).toBe('#2563EB');
    expect(vocab.sizeLabel(1.5)).toBe('1-1/2"');
    expect(vocab.sizes.length).toBeGreaterThan(10);
  });

  it('reads meta and is case-insensitive for system codes', () => {
    const meta = makeMeta({ llm_available: true });
    meta.systems[0] = { ...meta.systems[0]!, color: '#123456' };
    const vocab = buildVocabulary(meta);
    expect(vocab.loaded).toBe(true);
    expect(vocab.llmAvailable).toBe(true);
    expect(vocab.systemColor('san')).toBe('#123456');
    expect(vocab.fixtureTypeName('water_closet')).toBe('Water Closet');
    expect(vocab.fittingTypeName('elbow_90')).toBe('90° Elbow');
  });

  it('never returns undefined for unknown codes', () => {
    const vocab = buildVocabulary(makeMeta());
    const unknown = vocab.system('XYZ');
    expect(unknown.name).toBe('XYZ');
    expect(unknown.color).toBe(FALLBACK_SYSTEM_COLOR);
    expect(vocab.systemName(null)).toBe('Unclassified Pipe');
    expect(vocab.fixtureTypeName('grease_trap')).toBe('Grease trap');
    expect(vocab.fittingTypeName(undefined)).toBe('—');
    expect(vocab.sizeLabel(3)).toBe('3"');
  });
});

describe('labels', () => {
  it('labels disciplines and sheet types', () => {
    expect(disciplineLabel('mep')).toBe('MEP');
    expect(disciplineLabel('unknown')).toBe('Unclassified');
    expect(disciplineLabel('landscape')).toBe('Landscape');
    expect(sheetTypeLabel('riser')).toBe('Riser diagram');
    expect(sheetTypeLabel('enlarged_plan')).toBe('Enlarged plan');
  });

  it('picks readable text colors', () => {
    expect(readableTextColor('#FFFFFF')).toBe('#0F172A');
    expect(readableTextColor('#1F4BB5')).toBe('#FFFFFF');
    expect(readableTextColor('#ff0')).toBe('#0F172A');
    expect(readableTextColor('not-a-color')).toBe('#0F172A');
  });

  it('describes a sheet kind in plain words', () => {
    expect(sheetKindText('plumbing', 'plan')).toBe('Plumbing plan');
    expect(sheetKindText('unknown', 'plan')).toBe('Plan');
    expect(sheetKindText('mechanical', 'other')).toBe('Mechanical');
    expect(sheetKindText('unknown', 'other')).toBeNull();
  });
});
