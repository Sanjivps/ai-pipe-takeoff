import { screen, within } from '@testing-library/react';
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
    const ref = screen.getByText('+98 LF reference');
    await user.hover(ref);
    expect(
      (await screen.findAllByText('Shown for reference, counted on P1.1')).length,
    ).toBeGreaterThan(0);
    // The hint is a hover extra, not a tab stop: keyboard users hear it on the card's link.
    expect(ref).not.toHaveAttribute('tabindex');
    expect(screen.getByRole('link', { name: /^Open / })).toHaveAccessibleDescription(
      expect.stringContaining('+98 LF reference: Shown for reference, counted on P1.1.'),
    );
    expect(screen.getByRole('article').querySelectorAll('[tabindex="0"]')).toHaveLength(0);
  });

  it('shows no reference figure when every pipe counts', () => {
    renderCard(
      makeSheet({
        counts: { pipes: 3, fittings: 0, fixtures: 0, pipe_ft: 40, existing_pipe_ft: 0 },
      }),
    );
    expect(screen.queryByText(/reference$/)).toBeNull();
    expect(screen.queryByText(/existing$/)).toBeNull();
  });
});

describe('SheetCard warnings', () => {
  const half = 'This 11x17 sheet looks like a half-size print. Confirm the scale by calibrating.';

  it('lists the scale warning once, on the scale chip, not again in things to check', async () => {
    const { user } = renderCard(
      makeSheet({
        sheet_number: 'P1.0',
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
    // The scale's hint is part of the card link's description (no extra tab stop for it).
    expect(screen.getByRole('link', { name: 'Open P1.0' })).toHaveAccessibleDescription(
      expect.stringContaining(`Scale 1/8" = 1'-0" (estimated), check it. ${half}`),
    );
    await user.click(screen.getByRole('button', { name: '1 thing to check on P1.0' }));
    const list = await screen.findByRole('dialog', { name: 'Things to check on P1.0' });
    expect(list).toHaveTextContent('20 pipe runs have no size');
    expect(list).not.toHaveTextContent('half-size');
    expect(within(list).getByRole('link', { name: 'Open P1.0' })).toHaveAttribute('href', '/x');
  });

  it('flags the scale when a view of the sheet needs checking', () => {
    renderCard(
      makeSheet({
        warnings: [`Enlarged plan: ${half}`],
        views: [
          {
            id: 3,
            bbox: [0, 0, 10, 10],
            title: 'Enlarged plan',
            number: null,
            kind: 'plan',
            scale: {
              pts_per_ft: 36,
              text: '1/2" = 1\'-0"',
              source: 'text',
              nts: false,
              confidence: 0.8,
              warning: half,
            },
          },
        ],
      }),
    );
    const open = screen.getByRole('link', { name: /^Open / });
    expect(open).toHaveAccessibleDescription(expect.stringMatching(/Scale .*, check it\./));
    expect(open).toHaveAccessibleDescription(expect.stringContaining(`Enlarged plan: ${half}`));
    // Said once, on the chip.
    expect(screen.queryByRole('button', { name: /to check on/ })).not.toBeInTheDocument();
  });
});
