import { describe, expect, it } from 'vitest';

import { anchorText } from './riserText';

describe('anchorText', () => {
  it('says what a single-storey riser piece runs between', () => {
    expect(anchorText('overhead')).toBe('Overhead piping');
    expect(anchorText('below_slab')).toBe('Below the slab');
    expect(anchorText('fixture:lavatory:supply:LV')).toBe('LV water connection');
    expect(anchorText('fixture:mop_sink:receptor')).toBe('mop sink rim');
    expect(anchorText('aff:4:DCV')).toBe('DCV at 4\'-0" AFF (on the drawing)');
    expect(anchorText('aff:12.5')).toBe('12\'-6" AFF (on the drawing)');
    expect(anchorText(null)).toBe('—');
  });
});
