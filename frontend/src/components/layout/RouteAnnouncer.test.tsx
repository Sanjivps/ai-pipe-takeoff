import { act, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { renderRoute } from '@/test/utils';

import { announcementKey } from './route-context';

const region = () => screen.getByTestId('route-announcer');
const tabTitle = () => document.title.replace(/ – Estimator$/, '');

describe('route announcer', () => {
  it('reads the new page and puts focus on its heading', async () => {
    mockProjectServer();
    const { router } = renderRoute('/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    // A full page load is announced by the browser itself.
    expect(region()).toHaveTextContent('');
    expect(region()).toHaveAttribute('aria-live', 'polite');

    await act(() => router.navigate(`/projects/${PROJECT_ID}`));
    const heading = await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    // Read once the project has loaded: its title, not the bare app name or the last page's.
    await waitFor(() => expect(region()).toHaveTextContent('Sheets – Riverside MOB'));
    expect(region().textContent).toBe(tabTitle());
    await waitFor(() => expect(heading).toHaveFocus());

    await act(() => router.navigate('/'));
    const projects = await screen.findByRole('heading', { level: 1, name: 'Projects' });
    await waitFor(() => expect(region()).toHaveTextContent(/^Projects$/));
    await waitFor(() => expect(projects).toHaveFocus());
  });

  it('leaves a project tab switch to the focused tab link', async () => {
    mockProjectServer();
    const { router, user } = renderRoute('/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    await act(() => router.navigate(`/projects/${PROJECT_ID}/sheets`));
    await waitFor(() => expect(region()).toHaveTextContent('Sheets – Riverside MOB'));

    const tab = screen.getByRole('link', { name: /Takeoff/ });
    await user.click(tab);
    await waitFor(() => expect(document.title).toMatch(/^Takeoff – Riverside MOB/));
    expect(region()).toHaveTextContent('Sheets – Riverside MOB');
    expect(tab).toHaveFocus();
  });

  it('gives each viewer sheet its own key and a project one key', () => {
    expect(announcementKey('/projects/p1/sheets')).toBe('/projects/p1');
    expect(announcementKey('/projects/p1/takeoff')).toBe('/projects/p1');
    expect(announcementKey('/projects/p1/sheets/s1')).toBe('/projects/p1/sheets/s1');
    expect(announcementKey('/projects/p1/sheets/s2')).not.toBe(
      announcementKey('/projects/p1/sheets/s1'),
    );
    expect(announcementKey('/admin/users')).toBe('/admin/users');
  });
});
