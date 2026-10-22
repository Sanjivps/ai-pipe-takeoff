import { describe, expect, it } from 'vitest';

import {
  assignField,
  columnIndex,
  fieldOptions,
  mappedColumns,
  NO_FIELD,
  placementText,
  previewText,
} from './templateModel';
import { makeTemplateInfo } from './testData';

describe('templateModel', () => {
  it('reads column letters', () => {
    expect([columnIndex('A'), columnIndex('z'), columnIndex('AA'), columnIndex('A1')]).toEqual([
      1, 26, 27, 0,
    ]);
  });

  it('keeps one field per column and one column per field', () => {
    const columns = { description: 'B', quantity: 'E', unit: 'F' };
    // Moving a field takes it out of its old column.
    expect(assignField(columns, 'G', 'unit')).toEqual({
      description: 'B',
      quantity: 'E',
      unit: 'G',
    });
    // Choosing a field for an occupied column replaces what was there.
    expect(assignField(columns, 'E', 'quantity_with_waste')).toEqual({
      description: 'B',
      unit: 'F',
      quantity_with_waste: 'E',
    });
    // Leave empty.
    expect(assignField(columns, 'B', null)).toEqual({ quantity: 'E', unit: 'F' });
    expect(columns).toEqual({ description: 'B', quantity: 'E', unit: 'F' }); // not mutated
  });

  it('says where a field already is in the options', () => {
    const info = makeTemplateInfo();
    const options = fieldOptions(info.fields, info.template.columns, 'G');
    expect(options[0]).toEqual({ value: NO_FIELD, label: 'Leave empty' });
    expect(options.find((o) => o.value === 'quantity')?.description).toBe(
      'Now in column E. Choosing it here moves it.',
    );
    expect(options.find((o) => o.value === 'sheets')?.description).toMatch(/Sheets the quantity/);
  });

  it('lists mapped columns in sheet order', () => {
    const info = makeTemplateInfo();
    expect(mappedColumns(info).map((c) => c.column)).toEqual(['A', 'B', 'C', 'E', 'F', 'G']);
  });

  it('formats preview values', () => {
    expect(previewText(1234.5)).toBe('1,234.5');
    expect(previewText(3)).toBe('3');
    expect(previewText(12.3456)).toBe('12.35');
    expect(previewText(null)).toBe('');
    expect(previewText('4"')).toBe('4"');
  });

  it('describes where the lines go', () => {
    const info = makeTemplateInfo();
    expect(placementText(info)).toBe(
      '3 lines will be written to the “Material Takeoff” worksheet, rows 8–10.',
    );
    expect(placementText({ ...info, line_count: 25 })).toBe(
      '25 lines will be written to the “Material Takeoff” worksheet. Your template has 21 blank rows; 4 more are inserted above the totals.',
    );
    expect(placementText({ ...info, line_count: 1 })).toBe(
      '1 line will be written to the “Material Takeoff” worksheet, row 8.',
    );
    expect(placementText({ ...info, line_count: 1500, rows_available: null })).toBe(
      '1,500 lines will be written to the “Material Takeoff” worksheet, rows 8–1,507.',
    );
    expect(placementText({ ...info, line_count: 0 })).toMatch(/^Nothing to write yet/);
  });
});
