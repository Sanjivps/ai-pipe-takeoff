import { describe, expect, it } from 'vitest';

import { sheetLabel, unnumberedSheetLabel } from './sheetLabel';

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
