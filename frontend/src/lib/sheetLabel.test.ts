import { describe, expect, it } from 'vitest';

import { displayTitle, sheetLabel, unnumberedSheetLabel } from './sheetLabel';

describe('sheetLabel', () => {
  it('uses the sheet number when there is one', () => {
    expect(sheetLabel({ sheet_number: ' P1.1 ', page_index: 0 })).toBe('P1.1');
  });

  it('calls an unnumbered sheet a sheet, never a page', () => {
    expect(sheetLabel({ sheet_number: null, page_index: 2 })).toBe('Sheet 3 (unnumbered)');
    expect(sheetLabel({ sheet_number: '  ', page_index: 0 })).toBe('Sheet 1 (unnumbered)');
    expect(unnumberedSheetLabel(4)).not.toMatch(/page/i);
  });
});

describe('displayTitle', () => {
  it('title-cases drawing titles in capitals', () => {
    expect(displayTitle('PLUMBING PLAN - LEVEL 1')).toBe('Plumbing Plan – Level 1');
    expect(displayTitle('ENLARGED RESTROOM PLAN OF THE WEST WING')).toBe(
      'Enlarged Restroom Plan of the West Wing',
    );
    // Hyphenated words part by part; codes with digits stay as written.
    expect(displayTitle('FACILITY NATURAL-GAS PIPING')).toBe('Facility Natural-Gas Piping');
    expect(displayTitle('RISER WS-1')).toBe('Riser WS-1');
  });

  it('keeps codes, abbreviations and mixed-case titles', () => {
    expect(displayTitle('HVAC AND PVC DWV RISER (SEE P1.1)')).toBe(
      'HVAC and PVC DWV Riser (See P1.1)',
    );
    expect(displayTitle('Plumbing plan')).toBe('Plumbing plan');
    expect(displayTitle(null)).toBe('');
  });
});
