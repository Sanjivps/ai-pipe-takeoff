import { describe, expect, it } from 'vitest';

import { displayTitle, plainWarning } from './text';

describe('displayTitle', () => {
  it('title-cases drawing titles in capitals', () => {
    expect(displayTitle('PLUMBING PLAN - LEVEL 1')).toBe('Plumbing Plan – Level 1');
    expect(displayTitle('ENLARGED RESTROOM PLAN OF THE WEST WING')).toBe(
      'Enlarged Restroom Plan of the West Wing',
    );
  });

  it('keeps codes, abbreviations and mixed-case titles', () => {
    expect(displayTitle('HVAC AND PVC DWV RISER (SEE P1.1)')).toBe(
      'HVAC and PVC DWV Riser (See P1.1)',
    );
    expect(displayTitle('Plumbing plan')).toBe('Plumbing plan');
    expect(displayTitle(null)).toBe('');
  });
});

describe('plainWarning', () => {
  it('describes pens in words and names Line styles', () => {
    expect(
      plainWarning(
        '1 VENT label sits on a line style that was not recognized as pipe (0.50 pt solid #7a7a7a). If it is piping, set it in the Layers panel.',
      ),
    ).toBe(
      '1 VENT label sits on a line style that was not recognized as pipe (a thin solid gray line). If it is piping, set its line style in Line styles.',
    );
  });

  it('leaves other warnings alone', () => {
    expect(plainWarning('1 pipe run has no size.')).toBe('1 pipe run has no size.');
  });
});
