import { screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { makeSheet } from '@/test/fixtures';
import { renderWithProviders } from '@/test/utils';

import { SheetCard } from './SheetCard';

const noop = vi.fn();

function renderCard(sheet: ReturnType<typeof makeSheet>) {
  return renderWithProviders(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <SheetCard
        sheet={sheet}
        href="/x"
        onIncludedChange={noop}
        onReviewedChange={noop}
        onEdit={noop}
        onReanalyze={noop}
        onMoveToGroup={noop}
      />
    </MemoryRouter>,
  );
}

describe('SheetCard pipe LF', () => {
  it('shows the counted LF and the reference-only pipe apart, with where it is counted', async () => {
    const sheet = makeSheet({
      sheet_number: 'P1.0',
      counts: {
        pipes: 40,
        fittings: 10,
        fixtures: 8,
        pipe_ft: 335.4,
        existing_pipe_ft: 0,
        reference_pipe_ft: 98.2,
      },
      views: [
        {
          id: 2,
          bbox: [0, 0, 10, 10],
          title: 'Enlarged plan area (see P1.1)',
          number: null,
          kind: 'plan',
          scale: {
            pts_per_ft: 18,
            text: null,
            source: 'text',
            nts: false,
            confidence: 1,
            warning: null,
          },
          reference: { kind: 'enlarged', sheet: 'P1.1', view: null, items: 'all', note: '' },
        },
      ],
    });
    const { user } = renderCard(sheet);
    expect(screen.getByText('335')).toBeInTheDocument();
    const ref = screen.getByText('+98 ref');
    await user.hover(ref);
    expect(
      (await screen.findAllByText('Shown for reference, counted on P1.1')).length,
    ).toBeGreaterThan(0);
  });

  it('shows no reference figure when every pipe counts', () => {
    renderCard(
      makeSheet({
        counts: { pipes: 3, fittings: 0, fixtures: 0, pipe_ft: 40, existing_pipe_ft: 0 },
      }),
    );
    expect(screen.queryByText(/ref$/)).toBeNull();
  });
});

describe('SheetCard warnings', () => {
  it('lists the scale warning once, on the scale chip, not again in the warnings badge', () => {
    const half = 'This 11x17 sheet looks like a half-size print. Confirm the scale by calibrating.';
    renderCard(
      makeSheet({
        warnings: [half, '20 pipe runs have no size. Review them and set the size.'],
        scale: {
          pts_per_ft: 9,
          text: '1/4" = 1\'-0"',
          source: 'inferred',
          nts: false,
          confidence: 0.45,
          warning: half,
        },
      }),
    );
    expect(screen.getByText('1/8" = 1\'-0" (estimated)')).toBeInTheDocument();
    expect(screen.getByText('1', { selector: '.num' })).toBeInTheDocument(); // one warning left
    expect(screen.getAllByText(new RegExp(half.slice(0, 30)))).toHaveLength(1);
  });
});
