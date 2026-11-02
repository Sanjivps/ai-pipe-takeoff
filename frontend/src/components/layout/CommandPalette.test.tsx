import { act, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { setAccountSignIn } from '@/api/auth';
import type { ApprovalInfo } from '@/api/types';
import type { AuthUser } from '@/features/auth/api';
import { makeAuthStatus, makeAuthUser, mockAuthApi, renderApp } from '@/features/auth/testUtils';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeHealth, makeMeta, makeProject, makeSettings, makeSheet } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { resetCommandStore, useRegisterCommands } from './command-store';
import { forgetRecent, recordRecent } from './recent-items';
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
  setAccountSignIn(false);
});

const SHEETS = [
  makeSheet({ id: 's1', project_id: PROJECT_ID, sheet_number: 'P1.1', title: 'PLUMBING PLAN' }),
  makeSheet({ id: 's2', project_id: PROJECT_ID, sheet_number: 'M2.0', title: 'MECHANICAL' }),
];

function server() {
  return mockProjectServer({ sheets: SHEETS });
}

/** The current project plus two others whose names share nothing with the export actions. */
function serverWithProjects() {
  const project = makeProject({ id: PROJECT_ID, name: 'Riverside MOB', client: 'Hartwell' });
  const others = [
    makeProject({ id: 'p-north', name: 'Northgate Medical Office', client: 'Hartwell' }),
    makeProject({ id: 'p-cedar', name: 'Cedar Ridge Middle School', client: 'Lakeside ISD' }),
  ];
  return mockProjectServer(
    { project, sheets: SHEETS },
    { 'GET /api/projects': () => [project, ...others] },
  );
}

/** A page action like the Takeoff tab's client-template export. */
function RegistersTemplateExport() {
  useRegisterCommands(
    [
      {
        id: 'export-template',
        label: 'Export to your Excel template',
        hint: 'northwind_plumbing_estimate.xlsx',
        run: () => {},
      },
    ],
    [],
  );
  return null;
}

const selectedOption = (dialog: HTMLElement) =>
  within(dialog)
    .getAllByRole('option')
    .find((o) => o.getAttribute('aria-selected') === 'true');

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

  it('leaves deleted projects and sheets out of Recent', async () => {
    serverWithProjects();
    recordRecent({
      kind: 'project',
      id: 'p-gone',
      projectId: 'p-gone',
      label: 'QA Timeout Scan',
      href: '/projects/p-gone/sheets',
    });
    recordRecent({
      kind: 'sheet',
      id: 's-gone',
      projectId: PROJECT_ID,
      label: 'P9.9',
      href: `/projects/${PROJECT_ID}/sheets/s-gone`,
    });
    recordRecent({
      kind: 'project',
      id: 'p-north',
      projectId: 'p-north',
      label: 'Northgate Medical Office',
      href: '/projects/p-north/sheets',
    });
    try {
      const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
      await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
      await user.keyboard('{Control>}k{/Control}');
      const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
      const recent = await within(dialog).findByRole('group', { name: 'Recent' });
      await waitFor(() =>
        expect(within(recent).queryByText('QA Timeout Scan')).not.toBeInTheDocument(),
      );
      expect(within(recent).getByText('Northgate Medical Office')).toBeInTheDocument();
      expect(within(recent).queryByText('P9.9')).not.toBeInTheDocument();
    } finally {
      forgetRecent(() => true);
    }
  });

  it('finds a sheet by number and opens it in the viewer', async () => {
    server();
    const { user, router } = renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });

    await user.click(screen.getByRole('button', { name: /Search or jump to/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.type(within(dialog).getByRole('combobox'), 'P1.1');
    // The drawing's "PLUMBING PLAN" reads in title case, like the viewer header.
    const option = await within(dialog).findByRole('option', { name: /P1\.1/ });
    expect(option).toHaveTextContent('P1.1Plumbing Plan');
    expect(option).toHaveAttribute('aria-selected', 'true');
    await user.click(option);
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/sheets/s1`),
    );
  });

  it('puts an exact project match above weak action matches, so Enter opens it', async () => {
    serverWithProjects();
    const { user, router } = renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    render(<RegistersTemplateExport />);

    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await within(dialog).findByRole('option', { name: /Export to your Excel template/ });
    await user.type(within(dialog).getByRole('combobox'), 'Northgate');
    await waitFor(() =>
      expect(selectedOption(dialog)).toHaveTextContent(/^Northgate Medical Office/),
    );
    // "Northgate" only scatters across "northwind_plumbing_estimate": not a match.
    expect(
      within(dialog).queryByRole('option', { name: /Export to your Excel template/ }),
    ).not.toBeInTheDocument();
    expect(within(dialog).getAllByRole('option')[0]).toBe(selectedOption(dialog));

    await user.keyboard('{Enter}');
    // /projects/:id opens the project on its Sheets tab.
    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(/^\/projects\/p-north(\/sheets)?$/),
    );
  });

  it('shows only real matches while searching, best group first', async () => {
    serverWithProjects();
    const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });

    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await within(dialog).findByRole('option', { name: /Export to Excel/ });
    await user.type(within(dialog).getByRole('combobox'), 'Cedar');
    await waitFor(() =>
      expect(selectedOption(dialog)).toHaveTextContent(/^Cedar Ridge Middle School/),
    );
    expect(within(dialog).queryByRole('option', { name: /Export/ })).not.toBeInTheDocument();

    await user.clear(within(dialog).getByRole('combobox'));
    await user.type(within(dialog).getByRole('combobox'), 'zzqx');
    expect(await within(dialog).findByText('No results for “zzqx”.')).toBeVisible();
    expect(within(dialog).queryAllByRole('option')).toHaveLength(0);
  });

  it('runs a command a page registered, which overrides the built-in one', async () => {
    server();
    const upload = vi.fn();
    function Registers() {
      useRegisterCommands([{ id: 'upload-drawings', label: 'Add drawings', run: upload }], []);
      return null;
    }
    const { user } = renderRoute(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    render(<Registers />);

    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.click(await within(dialog).findByRole('option', { name: /Add drawings/ }));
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

const APPROVED: ApprovalInfo = {
  approved: true,
  stale: false,
  approved_by: 'Avery Admin',
  approved_at: '2026-01-01T00:00:00Z',
  note: null,
  takeoff_hash: 'h',
};

/** Signed in as `user`, on project p1 (Harbor Point, client Redwood Fire Protection). */
function signedInServer(user: Partial<AuthUser>, approval: ApprovalInfo | null = null) {
  const project = makeProject({
    id: PROJECT_ID,
    name: 'Harbor Point Senior Living',
    client: 'Redwood Fire Protection',
    approval,
  });
  return mockAuthApi(makeAuthStatus({ user: makeAuthUser(user) }), {
    'GET /api/health': makeHealth(),
    'GET /api/meta': makeMeta(),
    'GET /api/projects': [project],
    'GET /api/projects/:pid': project,
    'GET /api/projects/:pid/sheets': SHEETS,
    'GET /api/projects/:pid/documents': [],
    'GET /api/projects/:pid/jobs': [],
    'GET /api/projects/:pid/settings': makeSettings(),
    'GET /api/users': [],
  });
}

async function openPalette(user: ReturnType<typeof renderApp>['user'], search: string) {
  await user.keyboard('{Control>}k{/Control}');
  const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
  await within(dialog).findByRole('option', { name: /All projects/ });
  await user.type(within(dialog).getByRole('combobox'), search);
  return dialog;
}

describe('command palette: approval, template and users', () => {
  it('offers Approve takeoff… to an estimator and opens the Takeoff tab at the approval', async () => {
    signedInServer({ role: 'estimator' });
    const { user, router } = renderApp(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Harbor Point Senior Living' });
    const dialog = await openPalette(user, 'approve');
    const option = await within(dialog).findByRole('option', { name: /Approve takeoff…/ });
    expect(selectedOption(dialog)).toBe(option);
    await user.click(option);
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/takeoff`),
    );
    expect(router.state.location.hash).toBe('#takeoff-approval');
  });

  it('runs the page’s own approve command when one is registered', async () => {
    server();
    const approve = vi.fn();
    function Registers() {
      useRegisterCommands([{ id: 'approve-takeoff', label: 'Approve takeoff…', run: approve }], []);
      return null;
    }
    const { user } = renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    render(<Registers />);
    await user.keyboard('{Control>}k{/Control}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.type(within(dialog).getByRole('combobox'), 'sign off');
    await user.click(await within(dialog).findByRole('option', { name: /Approve takeoff…/ }));
    expect(approve).toHaveBeenCalledOnce();
  });

  it('offers no approval to a view-only account, and short words don’t scatter into projects', async () => {
    signedInServer({ role: 'viewer' });
    const { user } = renderApp(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Harbor Point Senior Living' });
    const dialog = await openPalette(user, 'appro');
    // "appro" scatters across "Harbor Point … Fire Protection": not a match.
    expect(await within(dialog).findByText('No results for “appro”.')).toBeVisible();
    expect(within(dialog).queryByRole('option', { name: /Approve/ })).not.toBeInTheDocument();
  });

  it('hides Approve takeoff… once the takeoff is approved', async () => {
    signedInServer({ role: 'estimator' }, APPROVED);
    const { user } = renderApp(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Harbor Point Senior Living' });
    const dialog = await openPalette(user, 'approve');
    await waitFor(() =>
      expect(within(dialog).queryByRole('option', { name: /Approve takeoff/ })).toBeNull(),
    );
  });

  it('offers Re-approve takeoff… when the quantities changed since', async () => {
    signedInServer({ role: 'estimator' }, { ...APPROVED, stale: true });
    const { user } = renderApp(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Harbor Point Senior Living' });
    const dialog = await openPalette(user, 'approve');
    expect(
      await within(dialog).findByRole('option', { name: /Re-approve takeoff…/ }),
    ).toBeInTheDocument();
  });

  it('finds the Excel template in the project’s settings', async () => {
    signedInServer({ role: 'estimator' });
    const { user, router } = renderApp(`/projects/${PROJECT_ID}/sheets`);
    await screen.findByRole('heading', { level: 1, name: 'Harbor Point Senior Living' });
    const dialog = await openPalette(user, 'template');
    const option = await within(dialog).findByRole('option', { name: /Excel template/ });
    expect(selectedOption(dialog)).toBe(option);
    await user.click(option);
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT_ID}/settings`),
    );
    expect(router.state.location.hash).toBe('#settings-template');
  });

  it('offers Add user… to admins only', async () => {
    signedInServer({ role: 'admin' });
    const { user, router } = renderApp('/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    const dialog = await openPalette(user, 'add user');
    const option = await within(dialog).findByRole('option', { name: /Add user…/ });
    expect(selectedOption(dialog)).toBe(option);
    await user.click(option);
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/users'));
    // The Users page opens its Add user dialog and drops the flag from the address.
    expect(await screen.findByRole('dialog', { name: 'Add user' })).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('doesn’t offer Add user… to an estimator', async () => {
    signedInServer({ role: 'estimator' });
    const { user } = renderApp('/');
    await screen.findByRole('heading', { level: 1, name: 'Projects' });
    const dialog = await openPalette(user, 'add user');
    await waitFor(() =>
      expect(within(dialog).queryByRole('option', { name: /Add user/ })).toBeNull(),
    );
    expect(within(dialog).queryByRole('option', { name: /Manage users/ })).toBeNull();
  });
});
