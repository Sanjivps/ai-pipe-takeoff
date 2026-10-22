import { screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { ApiError, NETWORK_ERROR_DETAIL, SERVER_ERROR_DETAIL } from '@/api/client';
import { EmptyState } from '@/components/ui/EmptyState';
import { renderWithProviders } from '@/test/utils';

import { ErrorPanel } from './ErrorPanel';

function renderPanel(ui: React.ReactElement) {
  return renderWithProviders(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      {ui}
    </MemoryRouter>,
  );
}

describe('ErrorPanel', () => {
  it('uses an h2 by default and an h1 when it replaces the page', () => {
    const { unmount } = renderPanel(<ErrorPanel title="Couldn’t load sheets" />);
    expect(screen.getByRole('heading', { level: 2, name: 'Couldn’t load sheets' })).toBeVisible();
    unmount();
    renderPanel(<ErrorPanel title="Couldn’t load the project" headingLevel={1} />);
    expect(
      screen.getByRole('heading', { level: 1, name: 'Couldn’t load the project' }),
    ).toBeVisible();
  });

  it('shows a secondary action between Try again and Go to projects', () => {
    renderPanel(
      <ErrorPanel
        title="This sheet couldn’t be opened"
        onRetry={() => {}}
        secondaryAction={<a href="/sheets">Back to sheets</a>}
      />,
    );
    const names = screen
      .getAllByRole('link')
      .concat(screen.getAllByRole('button'))
      .map((el) => el.textContent);
    expect(names).toEqual(expect.arrayContaining(['Back to sheets', 'Go to projects']));
    const tryAgain = screen.getByRole('button', { name: 'Try again' });
    const back = screen.getByRole('link', { name: 'Back to sheets' });
    expect(tryAgain.compareDocumentPosition(back) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('says network and server failures in the same words as toasts', () => {
    const { unmount } = renderPanel(<ErrorPanel error={new ApiError(0, NETWORK_ERROR_DETAIL)} />);
    expect(screen.getByText(NETWORK_ERROR_DETAIL)).toBeVisible();
    unmount();
    renderPanel(<ErrorPanel error={new ApiError(502, SERVER_ERROR_DETAIL)} />);
    expect(screen.getByText(SERVER_ERROR_DETAIL)).toBeVisible();
    expect(screen.queryByText(/502|backend/i)).not.toBeInTheDocument();
  });
});

describe('EmptyState', () => {
  it('renders its title at the requested heading level', () => {
    renderWithProviders(<EmptyState title="Project not found" headingLevel={1} />);
    expect(screen.getByRole('heading', { level: 1, name: 'Project not found' })).toBeVisible();
  });
});
