import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { TakeoffChecks } from './TakeoffChecks';

const WARNINGS = [
  '38 items are still flagged for review (P1.1: 38). Open the sheet and check them before you export.',
  '1 pipe (12.6 LF) on P1.1 has no size. Set the size before you export.',
  '2 existing fittings are not included.',
  '4 existing pipes (74.8 LF) are not included.',
];
const LINKS = new Map([['P1.1', 's2']]);

function renderChecks(canEdit: boolean) {
  render(
    <MemoryRouter>
      <TakeoffChecks projectId="p1" warnings={WARNINGS} sheetLinks={LINKS} canEdit={canEdit} />
    </MemoryRouter>,
  );
  return screen.getByRole('region', { name: 'Before you export' });
}

describe('TakeoffChecks', () => {
  it('leads each check with its count and offers the fix', () => {
    const checks = renderChecks(true);
    expect(
      within(checks)
        .getAllByRole('listitem')
        .map((li) => li.firstElementChild?.textContent),
    ).toEqual([
      '38 items need reviewStart review',
      '1 pipe with no sizeOpen P1.1',
      'Not counted in this takeoff2 left out',
    ]);
    expect(within(checks).getByRole('link', { name: 'Open P1.1' })).toHaveAttribute(
      'href',
      '/projects/p1/sheets/s2',
    );
  });

  it('gives a view-only account a sheet to open, not a review to start', () => {
    const checks = renderChecks(false);
    expect(within(checks).queryByRole('link', { name: 'Start review' })).toBeNull();
    const links = within(checks).getAllByRole('link', { name: 'Open P1.1' });
    for (const link of links) {
      expect(link.getAttribute('href')).toBe('/projects/p1/sheets/s2');
    }
  });
});
