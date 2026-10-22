import { describe, expect, it } from 'vitest';

import { plainWarning } from './text';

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
