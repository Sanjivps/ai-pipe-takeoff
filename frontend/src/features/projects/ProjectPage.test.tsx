import { screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { queryKeys } from '@/api/queryKeys';
import { makeDocument, makeJob, makeProject, makeSheet } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { mockProjectServer, PROJECT_ID } from './testServer';

afterEach(() => {
  vi.unstubAllGlobals();
});

const URL = `/projects/${PROJECT_ID}/sheets`;

describe('ProjectPage header', () => {
  it('shows the name, client and project figures', async () => {
    mockProjectServer();
    renderRoute(URL);
    expect(await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' })).toBeVisible();
    expect(screen.getByText('Hartwell')).toBeInTheDocument();
    const figures = screen.getByText('Plan pipe').closest('dl')!;
    expect(figures).toHaveTextContent('Sheets18');
    expect(figures).toHaveTextContent('Reviewed3 of 18');
    expect(figures).toHaveTextContent('2,876 LF');
  });

  it('names the figure Plan pipe and shows reference-only pipe apart', async () => {
    mockProjectServer({
      project: makeProject({
        id: PROJECT_ID,
        name: 'Riverside MOB',
        stats: {
          ...makeProject().stats,
          total_pipe_ft: 529.06,
          existing_pipe_ft: 0,
          reference_pipe_ft: 154.05,
        },
      }),
    });
    renderRoute(URL);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    const stat = screen.getByText('Plan pipe').parentElement!;
    expect(stat).toHaveTextContent('529 LF');
    expect(stat).toHaveTextContent('+154 LF reference');
    expect(stat).not.toHaveTextContent('existing');
    expect(stat.getAttribute('title')).toMatch(/vertical riser pipe/);
  });

  it('renames the project in place', async () => {
    const { api } = mockProjectServer();
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Rename project' }));
    const input = screen.getByRole('textbox', { name: 'Project name' });
    await user.clear(input);
    await user.type(input, 'Riverside Medical Office{Enter}');

    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: `/api/projects/${PROJECT_ID}`,
          body: { name: 'Riverside Medical Office' },
        }),
      ),
    );
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Riverside Medical Office' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rename project' })).toHaveFocus();
  });

  it('cancels with Escape and never saves an empty name', async () => {
    const { api } = mockProjectServer();
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Rename project' }));
    await user.type(screen.getByRole('textbox', { name: 'Project name' }), ' changed{Escape}');
    expect(screen.getByRole('heading', { level: 1, name: 'Riverside MOB' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Rename project' }));
    await user.clear(screen.getByRole('textbox', { name: 'Project name' }));
    await user.keyboard('{Enter}');
    expect(screen.getByRole('heading', { level: 1, name: 'Riverside MOB' })).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('adds a client when there is none', async () => {
    const { api, state } = mockProjectServer();
    state.project = { ...state.project, client: null };
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Add client' }));
    await user.type(screen.getByRole('textbox', { name: 'Client' }), 'Hartwell Construction');
    await user.tab();
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'PATCH', body: { client: 'Hartwell Construction' } }),
      ),
    );
    expect(await screen.findByText('Hartwell Construction')).toBeInTheDocument();
  });
});

describe('ProjectPage analysis progress', () => {
  it('shows running jobs and announces when they finish', async () => {
    const job = makeJob({
      id: 'j1',
      project_id: PROJECT_ID,
      document_id: 'd1',
      status: 'running',
      progress: 0.42,
      message: 'Detecting pipes on P1.0A (7 of 18)',
    });
    const { state } = mockProjectServer(
      {
        documents: [
          makeDocument({
            id: 'd1',
            project_id: PROJECT_ID,
            filename: 'Client_Plans.pdf',
            status: 'processing',
          }),
        ],
        sheets: [makeSheet({ status: 'analyzing' })],
        jobs: [job],
      },
      {
        'GET /api/jobs/:jid': () => ({
          ...job,
          status: 'done',
          progress: 1,
          message: 'Analyzed 12 of 18 sheets — 412 pipes, 230 fittings, 64 fixtures',
        }),
      },
    );
    const { queryClient } = renderRoute(URL);

    expect(await screen.findByText('Analyzing Client_Plans.pdf')).toBeInTheDocument();
    expect(screen.getByText('Detecting pipes on P1.0A (7 of 18)')).toBeInTheDocument();
    expect(screen.getByText('42%')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Analyzing Client_Plans.pdf' })).toHaveAttribute(
      'aria-valuenow',
      '42',
    );

    state.jobs = [];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });

    expect(await screen.findByText('Client_Plans.pdf analyzed')).toBeInTheDocument();
    expect(
      screen.getByText('Analyzed 12 of 18 sheets — 412 pipes, 230 fittings, 64 fixtures'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Analyzing Client_Plans.pdf')).not.toBeInTheDocument();
  });

  it('reports a failed analysis', async () => {
    const job = makeJob({ id: 'j2', project_id: PROJECT_ID, document_id: 'd1', status: 'queued' });
    const { state } = mockProjectServer(
      {
        documents: [makeDocument({ id: 'd1', project_id: PROJECT_ID, filename: 'Broken.pdf' })],
        jobs: [job],
      },
      {
        'GET /api/jobs/:jid': () => ({ ...job, status: 'error', error: 'The PDF is encrypted.' }),
      },
    );
    const { queryClient } = renderRoute(URL);
    expect(await screen.findByText('Waiting to start')).toBeInTheDocument();

    state.jobs = [];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });
    expect(await screen.findByText('Couldn’t analyze Broken.pdf')).toBeInTheDocument();
    expect(screen.getByText('The PDF is encrypted.')).toBeInTheDocument();
  });
});
