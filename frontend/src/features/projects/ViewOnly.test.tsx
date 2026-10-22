/**
 * View-only accounts across the project screens: everything can be read and exported, nothing
 * offers a change (projects, project header, sheets and files, takeoff approval, settings and
 * the Excel template). The server refuses their changes anyway; these tests keep the UI from
 * offering controls that would only fail.
 */
import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { makeTemplateInfo } from '@/features/exports/testData';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeDocument, makeProject, makeSettings, makeSheet, makeTakeoff } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';
import { renderRoute } from '@/test/utils';

vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCanEdit: () => false,
}));

afterEach(() => {
  vi.unstubAllGlobals();
});

const sheets = [
  makeSheet({ id: 's1', project_id: PROJECT_ID, sheet_number: 'P1.0A', reviewed: true }),
  makeSheet({
    id: 's2',
    project_id: PROJECT_ID,
    sheet_number: 'P1.0B',
    included: false,
    page_index: 1,
  }),
];

describe('view-only account', () => {
  it('lists projects without New project or Delete', async () => {
    mockApi({ 'GET /api/projects': [makeProject({ id: PROJECT_ID, name: 'Riverside MOB' })] });
    renderRoute('/');
    expect(await screen.findByRole('link', { name: 'Riverside MOB' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New project' })).not.toBeInTheDocument();
    // Open is the only thing a viewer can do, so there is no row menu: the row itself opens it.
    expect(
      screen.queryByRole('button', { name: 'Actions for Riverside MOB' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Riverside MOB' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}`,
    );
  });

  it('explains an empty project list instead of offering to create one', async () => {
    mockApi({ 'GET /api/projects': [] });
    renderRoute('/');
    expect(await screen.findByText(/Your account is view-only/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New project' })).not.toBeInTheDocument();
  });

  it('shows the sheets and files read-only', async () => {
    const { api } = mockProjectServer({
      documents: [
        makeDocument({ id: 'd1', project_id: PROJECT_ID, filename: 'Plumbing.pdf' }),
        makeDocument({
          id: 'd2',
          project_id: PROJECT_ID,
          filename: 'Broken.pdf',
          status: 'error',
          error: 'The PDF could not be read.',
        }),
      ],
      sheets: sheets.map((s) => ({ ...s, document_id: 'd1' })),
    });
    renderRoute(`/projects/${PROJECT_ID}/sheets`);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });

    // Project header: name and client shown, not editable.
    expect(screen.getByRole('heading', { name: 'Riverside MOB' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rename project' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit client' })).not.toBeInTheDocument();

    // No uploads, retries or deletes.
    expect(screen.queryByRole('button', { name: 'Add drawings' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Analyze again' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Delete / })).not.toBeInTheDocument();
    expect(screen.getByText('Broken.pdf')).toBeInTheDocument();

    // Sheet cards say whether they count, without switches or review buttons.
    // The same words as the estimator's switch.
    expect(within(card).getByText('In takeoff')).toBeInTheDocument();
    expect(within(card).queryByRole('switch')).not.toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: /Mark P1.0A as/ })).not.toBeInTheDocument();
    expect(
      within(await screen.findByRole('article', { name: 'Sheet P1.0B' })).getByText(
        'Not in takeoff',
      ),
    ).toBeInTheDocument();
    expect(api.calls.filter((c) => c.method !== 'GET')).toEqual([]);
  });

  it('has no drop zone on an empty project', async () => {
    mockProjectServer();
    renderRoute(`/projects/${PROJECT_ID}/sheets`);
    expect(await screen.findByText('No drawings yet')).toBeInTheDocument();
    expect(screen.queryByText(/Drop your drawings here/)).not.toBeInTheDocument();
  });

  it('sees the takeoff approval but cannot approve or withdraw it', async () => {
    mockProjectServer({
      sheets,
      takeoff: makeTakeoff({
        project_id: PROJECT_ID,
        approval: {
          approved: true,
          stale: true,
          approved_by: 'Dana Estimator',
          approved_at: '2026-10-21T15:04:00Z',
          note: 'Bid set',
          takeoff_hash: 'h1',
        },
      }),
    });
    renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    const panel = await screen.findByRole('region', { name: /changed since approval/i });
    expect(within(panel).getByText(/Approved by Dana Estimator/)).toBeInTheDocument();
    expect(within(panel).queryByRole('button')).not.toBeInTheDocument();
    // Exports stay available.
    expect(screen.getByRole('button', { name: 'Export to Excel' })).toBeEnabled();
  });

  it('says who approves when nothing is approved yet', async () => {
    mockProjectServer({ sheets });
    renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    expect(
      await screen.findByText(/An estimator or an admin approves the takeoff/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve takeoff' })).not.toBeInTheDocument();
  });

  it('shows the settings with every control disabled', async () => {
    const info = makeTemplateInfo();
    const { api } = mockProjectServer(
      { settings: makeSettings({ export_template: info.template, show_pricing: true }) },
      { 'GET /api/projects/:pid/export-template': () => info },
    );
    renderRoute(`/projects/${PROJECT_ID}/settings`);
    expect(await screen.findByText('View only')).toBeInTheDocument();
    expect(await screen.findByText(info.template.filename)).toBeInTheDocument();

    expect(screen.getByLabelText('Waste factor')).toBeDisabled();
    expect(screen.getByLabelText('Hanger spacing')).toBeDisabled();
    for (const name of [
      'Include existing work in totals',
      'Show prices and costs',
      'Add a “Takeoff Items” tab',
    ]) {
      expect(screen.getByRole('switch', { name })).toBeDisabled();
    }
    expect(screen.getByRole('textbox', { name: 'Row 1 material' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Row 1 actions' })).not.toBeInTheDocument();
    for (const name of ['Add material', 'Reset to defaults', 'Replace', 'Remove']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
    expect(screen.getByRole('combobox', { name: 'Column B is filled with' })).toBeDisabled();
    // A filled copy can still be downloaded.
    expect(screen.getByRole('button', { name: 'Download filled copy' })).toBeEnabled();
    expect(api.calls.filter((c) => c.method !== 'GET')).toEqual([]);
  });

  it('says when no Excel template is set, without an upload box', async () => {
    mockProjectServer();
    renderRoute(`/projects/${PROJECT_ID}/settings`);
    expect(await screen.findByText(/No Excel template is set for this project/)).toBeVisible();
    expect(screen.queryByText(/Drop the Excel template here/)).not.toBeInTheDocument();
  });
});
