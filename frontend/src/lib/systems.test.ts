import { describe, expect, it } from 'vitest';

import { makeMeta } from '@/test/fixtures';

import {
  buildVocabulary,
  disciplineLabel,
  FALLBACK_SYSTEM_COLOR,
  FALLBACK_SYSTEMS,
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
    expect(vocab.systemName(null)).toBe('No system');
    expect(vocab.fixtureTypeName('grease_trap')).toBe('Grease trap');
    expect(vocab.fittingTypeName(undefined)).toBe('—');
    expect(vocab.sizeLabel(3)).toBe('3"');
  });
});

/** WCAG contrast of `hex` against white. */
function contrastOnWhite(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05);
}

/** CIELAB (D65) of `hex`. */
function lab(hex: string): [number, number, number] {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  const xyz = [
    (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047,
    0.2126 * r + 0.7152 * g + 0.0722 * b,
    (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883,
  ].map((t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116)) as [number, number, number];
  return [116 * xyz[1] - 16, 500 * (xyz[0] - xyz[1]), 200 * (xyz[1] - xyz[2])];
}

/** CIELAB hue angle of `hex`, in degrees. */
function hue(hex: string): number {
  const [, a, b] = lab(hex);
  return ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360;
}

describe('fallback systems', () => {
  it('mirrors the backend names and colors', () => {
    const byCode = Object.fromEntries(FALLBACK_SYSTEMS.map((s) => [s.code, s]));
    expect(byCode.UNKNOWN?.name).toBe('No system');
    expect(byCode.SAN?.color).toBe('#624230');
    expect(byCode.GAS?.color).toBe('#A28E42');
    expect(byCode.VENT?.color).toBe('#15803D');
    expect(byCode.CD?.color).toBe('#0F766E');
    expect(byCode.CHW?.color).toBe('#0891B2');
    expect(byCode.CNDW?.color).toBe('#164E63');
  });

  it('keeps every system line at least 3:1 on a white sheet', () => {
    for (const s of FALLBACK_SYSTEMS) {
      expect(contrastOnWhite(s.color), s.code).toBeGreaterThanOrEqual(3);
    }
    expect(new Set(FALLBACK_SYSTEMS.map((s) => s.color)).size).toBe(FALLBACK_SYSTEMS.length);
  });

  it('keeps gas clearly apart from sanitary and the review ambers', () => {
    const byCode = Object.fromEntries(FALLBACK_SYSTEMS.map((s) => [s.code, s.color]));
    // On a thin line hue tells two systems apart more than lightness does.
    expect(Math.abs(hue(byCode.GAS!) - hue(byCode.SAN!))).toBeGreaterThanOrEqual(25);
    const gas = lab(byCode.GAS!);
    for (const amber of ['#B45309', '#F59E0B', '#92400E']) {
      const other = lab(amber);
      expect(Math.hypot(...gas.map((v, i) => v - other[i]!)), amber).toBeGreaterThanOrEqual(30);
    }
  });

  it('never reuses a UI state color (amber means needs review)', () => {
    // --warning, --review and --review-edge in index.css.
    const stateColors = ['#B45309', '#F59E0B', '#92400E'];
    for (const s of FALLBACK_SYSTEMS) {
      expect(stateColors, s.code).not.toContain(s.color.toUpperCase());
    }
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
