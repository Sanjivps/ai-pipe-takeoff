import { screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { makeSheet } from '@/test/fixtures';
import { renderWithProviders } from '@/test/utils';

import { SheetCard } from './SheetCard';

const noop = vi.fn();

function renderCard(sheet: ReturnType<typeof makeSheet>) {
  return renderWithProviders(
    <MemoryRouter>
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

  it('counts only the fixtures the takeoff counts and lists reference ones apart', () => {
    renderCard(
      makeSheet({
        sheet_number: 'P1.2',
        counts: {
          pipes: 12,
          fittings: 4,
          fixtures: 6,
          pipe_ft: 0,
          existing_pipe_ft: 0,
          reference_pipe_ft: 60,
          reference_fixtures: 6,
        },
      }),
    );
    const figures = screen.getByText('12').closest('p')!;
    expect(figures).toHaveTextContent(/12 pipes·0 fixtures$/);
    expect(screen.getByText('+6 fixtures for reference')).toBeInTheDocument();
    expect(screen.getByText('+60 LF reference')).toBeInTheDocument();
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

  it('lists the scale warning once, on the scale chip, not again in the things to check', async () => {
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
    await user.click(screen.getByRole('button', { name: '1 to check on P1.0' }));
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

describe('SheetCard review work', () => {
  it('shows how many items need review, as the viewer counts them, and opens the sheet', () => {
    renderCard(
      makeSheet({
        sheet_number: 'P1.0A',
        warnings: ['Two fixtures overlap.'],
        counts: {
          pipes: 40,
          fittings: 10,
          fixtures: 8,
          pipe_ft: 335,
          existing_pipe_ft: 0,
          needs_review: 25,
        },
      }),
    );
    const chip = screen.getByRole('link', { name: '25 need review on P1.0A' });
    expect(chip).toHaveTextContent('25need review');
    expect(chip).toHaveAttribute('href', '/x');
    // Out of the Tab order: the card link says it first.
    expect(chip).toHaveAttribute('tabindex', '-1');
    expect(screen.getByRole('link', { name: 'Open P1.0A' })).toHaveAccessibleDescription(
      /^Plumbing Floor Plan – Area a\. 25 items need review\. 1 thing to check: Two fixtures overlap\./,
    );
    // What the analysis flagged reads as "things to check", apart from the review work.
    expect(screen.getByRole('button', { name: '1 to check on P1.0A' })).toHaveTextContent(
      '1to check',
    );
  });

  it('says one item in the singular', () => {
    renderCard(
      makeSheet({
        sheet_number: 'P1.1',
        counts: {
          pipes: 1,
          fittings: 0,
          fixtures: 0,
          pipe_ft: 9,
          existing_pipe_ft: 0,
          needs_review: 1,
        },
      }),
    );
    expect(screen.getByRole('link', { name: '1 needs review on P1.1' })).toHaveTextContent(
      '1needs review',
    );
  });

  it('shows no review count on a sheet left out of the takeoff', () => {
    renderCard(
      makeSheet({
        sheet_number: 'P1.1',
        included: false,
        counts: {
          pipes: 1,
          fittings: 0,
          fixtures: 0,
          pipe_ft: 9,
          existing_pipe_ft: 0,
          needs_review: 1,
        },
      }),
    );
    expect(screen.queryByText(/need(s)? review/)).not.toBeInTheDocument();
  });

  it('shows no review chip when nothing needs review or the sheet is still being analyzed', () => {
    const { unmount } = renderCard(
      makeSheet({
        sheet_number: 'P1.0B',
        warnings: ['Two fixtures overlap.'],
        counts: {
          pipes: 3,
          fittings: 0,
          fixtures: 0,
          pipe_ft: 40,
          existing_pipe_ft: 0,
          needs_review: 0,
        },
      }),
    );
    expect(screen.queryByRole('link', { name: /need(s)? review/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/need(s)? review/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '1 to check on P1.0B' })).toBeInTheDocument();
    unmount();

    renderCard(
      makeSheet({
        sheet_number: 'P1.0C',
        status: 'analyzing',
        counts: {
          pipes: 3,
          fittings: 0,
          fixtures: 0,
          pipe_ft: 40,
          existing_pipe_ft: 0,
          needs_review: 4,
        },
      }),
    );
    expect(screen.queryByRole('link', { name: /need(s)? review/ })).not.toBeInTheDocument();
  });
});

describe('SheetCard keyboard', () => {
  it('has three tab stops: open, review and more actions, which also holds In takeoff', async () => {
    const onIncludedChange = vi.fn();
    const sheet = makeSheet({
      sheet_number: 'P1.0',
      warnings: ['Pipe on the left wing has no size.', 'Two fixtures overlap.'],
    });
    const { user } = renderWithProviders(
      <MemoryRouter>
        <SheetCard
          sheet={sheet}
          href="/x"
          onIncludedChange={onIncludedChange}
          onReviewedChange={noop}
          onEdit={noop}
          onReanalyze={noop}
          onMoveToGroup={noop}
        />
      </MemoryRouter>,
    );
    const card = screen.getByRole('article', { name: 'Sheet P1.0' });
    const tabbable = Array.from(
      card.querySelectorAll<HTMLElement>('a[href], button, [tabindex]'),
    ).filter((el) => el.tabIndex >= 0 && !el.hasAttribute('disabled'));
    expect(tabbable.map((el) => el.getAttribute('aria-label'))).toEqual([
      'Open P1.0',
      'Mark reviewed: P1.0',
      'More actions for P1.0',
    ]);
    // What the "2 to check" button shows is read with the card link.
    expect(screen.getByRole('link', { name: 'Open P1.0' })).toHaveAccessibleDescription(
      /2 things to check: Pipe on the left wing has no size; Two fixtures overlap\./,
    );
    // The switch stays for the pointer; the menu carries the same setting.
    await user.click(screen.getByRole('button', { name: 'More actions for P1.0' }));
    await user.click(await screen.findByRole('menuitemcheckbox', { name: 'In takeoff' }));
    expect(onIncludedChange).toHaveBeenCalledWith(sheet, false);
  });
});
