import { act, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSheet } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { resetCommandStore, useRegisterCommands } from './command-store';
import { setShortcutsDialogOpen } from './shortcuts-store';

// cmdk measures its list; other suites' `unstubAllGlobals` can drop the jsdom shim.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  if (!('ResizeObserver' in globalThis)) vi.stubGlobal('ResizeObserver', ResizeObserverStub);
});

afterEach(() => {
  act(() => {
    resetCommandStore();
    setShortcutsDialogOpen(false);
  });
  window.localStorage.clear();
});

function server() {
  return mockProjectServer({
    sheets: [
      makeSheet({ id: 's1', project_id: PROJECT_ID, sheet_number: 'P1.1', title: 'PLUMBING PLAN' }),
      makeSheet({ id: 's2', project_id: PROJECT_ID, sheet_number: 'M2.0', title: 'MECHANICAL' }),
    ],
  });
}

describe('command palette', () => {
  it('opens with Ctrl+K and lists the project actions and tabs', async () => {
    server();
    const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });

    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    expect(await within(dialog).findByRole('option', { name: /Export to Excel/ })).toBeVisible();
    expect(within(dialog).getByRole('combobox')).toHaveFocus();
    expect(within(dialog).getByRole('option', { name: /Go to Takeoff/ })).toBeInTheDocument();
    expect(within(dialog).getByRole('option', { name: /New project/ })).toBeInTheDocument();
  });

  it('finds a sheet by number and opens it in the viewer', async () => {
    server();
    const { user, router } = renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });

    await user.click(screen.getByRole('button', { name: /Search or jump to/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.type(within(dialog).getByRole('combobox'), 'P1.1');
    await user.click(await within(dialog).findByRole('option', { name: /P1\.1/ }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/sheets/s1`),
    );
  });

  it('runs a command a page registered, which overrides the built-in one', async () => {
    server();
    const upload = vi.fn();
    function Registers() {
      useRegisterCommands([{ id: 'upload-drawings', label: 'Upload drawings', run: upload }], []);
      return null;
    }
    const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    render(<Registers />);

    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.click(await within(dialog).findByRole('option', { name: /Upload drawings/ }));
    expect(upload).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument();
  });

  it('opens the keyboard shortcuts sheet with ?', async () => {
    server();
    const { user } = renderRoute('/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    const opener = screen.getByRole('button', { name: /Search or jump to/ });
    opener.focus();
    await user.keyboard('?');
    const dialog = await screen.findByRole('dialog', { name: 'Keyboard shortcuts' });
    // Everywhere plus this page's keys; the viewer's keys wait behind a disclosure.
    expect(within(dialog).getByText('Search or jump to anything')).toBeInTheDocument();
    expect(within(dialog).getByText('Search projects')).toBeInTheDocument();
    expect(within(dialog).queryByText('Fit sheet')).not.toBeInTheDocument();
    const more = within(dialog).getByRole('button', { name: 'Sheet viewer shortcuts' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    await user.click(more);
    expect(more).toHaveAttribute('aria-expanded', 'true');
    expect(within(dialog).getByText('Fit sheet')).toBeVisible();
    expect(within(dialog).getByRole('heading', { name: 'Tools' })).toBeVisible();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('lists the save key on project settings', async () => {
    server();
    const { user } = renderRoute(`/projects/${PROJECT_ID}/settings`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    await user.keyboard('?');
    const dialog = await screen.findByRole('dialog', { name: 'Keyboard shortcuts' });
    expect(within(dialog).getByText('Save settings')).toBeInTheDocument();
    expect(within(dialog).queryByText('Search projects')).not.toBeInTheDocument();
  });

  it('returns focus to the control that opened the palette', async () => {
    server();
    const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    const tab = screen.getByRole('link', { name: /Takeoff/ });
    tab.focus();
    await user.keyboard('{Control>}k{/Control}');
    await screen.findByRole('dialog', { name: 'Command palette' });
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(tab).toHaveFocus());
  });
});
