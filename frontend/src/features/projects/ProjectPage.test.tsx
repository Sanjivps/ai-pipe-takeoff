import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { queryKeys } from '@/api/queryKeys';
import { makeDocument, makeJob, makeProject, makeSheet, makeTakeoff } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { mockProjectServer, PROJECT_ID } from './testServer';

afterEach(() => {
  vi.unstubAllGlobals();
});

const URL = `/projects/${PROJECT_ID}/sheets`;

describe('ProjectPage header', () => {
  it('shows the name, client, status and the takeoff’s figures', async () => {
    mockProjectServer({
      takeoff: makeTakeoff({
        project_id: PROJECT_ID,
        summary: {
          total_pipe_ft: 2950.4,
          total_pipe_ft_with_waste: 3245.4,
          fittings: 230,
          fixtures: 64,
          couplings: 95,
          by_system_ft: {},
          total_cost: null,
        },
      }),
    });
    renderRoute(URL);
    expect(await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' })).toBeVisible();
    expect(screen.getByText('Hartwell')).toBeInTheDocument();
    expect(screen.getByText('In review')).toHaveAttribute('data-status', 'in_review');
    const figures = screen.getByLabelText('Project figures');
    expect(figures).toHaveTextContent('Sheets18');
    expect(figures).toHaveTextContent('Sheets reviewed3 of 18');
    expect(figures).toHaveTextContent('15 to go');
    // Measured pipe is the Takeoff tab's figure (plan pipe plus vertical pipe), not the
    // plan-only sum of the sheets.
    await waitFor(() => expect(figures).toHaveTextContent('Measured pipe2,950 LF'));
    expect(figures).toHaveTextContent('Fittings230 EA');
    // Couplings are a takeoff figure: shown once, on the Takeoff tab.
    expect(figures).not.toHaveTextContent('couplings');
    expect(figures).toHaveTextContent('Fixtures64 EA');
  });

  it('shows existing and reference-only pipe apart from measured pipe', async () => {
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
    // The tile is replaced once the takeoff arrives: look it up again each time.
    const stat = () => screen.getByText('Measured pipe').closest('div')!;
    await waitFor(() => expect(stat()).toHaveTextContent('+154 LF reference'));
    expect(stat()).not.toHaveTextContent('existing');
    expect(screen.getByRole('button', { name: 'How this is counted' })).toBeInTheDocument();
  });

  it('marks the takeoff tab once it is approved, and says so next to the name', async () => {
    mockProjectServer({
      project: makeProject({
        id: PROJECT_ID,
        name: 'Riverside MOB',
        approval: {
          approved: true,
          stale: true,
          approved_by: 'Dana',
          approved_at: '2026-10-20T10:00:00',
          note: null,
          takeoff_hash: 'x',
        },
      }),
    });
    renderRoute(URL);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    expect(screen.getAllByText('Changed since approval').length).toBeGreaterThan(0);
    const tabs = screen.getByRole('navigation', { name: 'Project sections' });
    expect(within(tabs).getByRole('link', { name: /Takeoff/ })).toHaveTextContent(
      '(Changed since approval)',
    );
  });

  it('keeps an approval with items still to review amber in the header and on the tab', async () => {
    const approval = {
      approved: true,
      stale: false,
      approved_by: 'Dana',
      approved_at: '2026-10-20T10:00:00',
      note: null,
      takeoff_hash: 'x',
    };
    const reviewedStats = {
      ...makeProject().stats,
      sheets_included: 4,
      sheets_included_reviewed: 4,
    };
    mockProjectServer({
      project: makeProject({
        id: PROJECT_ID,
        name: 'Riverside MOB',
        approval,
        stats: { ...reviewedStats, items_to_review: 40 },
      }),
    });
    renderRoute(URL);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    expect(screen.getByText('Approved, review open')).toHaveAttribute(
      'data-status',
      'needs_review',
    );
    const tabs = screen.getByRole('navigation', { name: 'Project sections' });
    const takeoff = within(tabs).getByRole('link', { name: /Takeoff/ });
    expect(takeoff).toHaveTextContent('Review open');
    expect(takeoff).toHaveTextContent('(Approved, review open)');
  });

  it('shows a plain approval once nothing is left to review', async () => {
    mockProjectServer({
      project: makeProject({
        id: PROJECT_ID,
        name: 'Riverside MOB',
        approval: {
          approved: true,
          stale: false,
          approved_by: 'Dana',
          approved_at: '2026-10-20T10:00:00',
          note: null,
          takeoff_hash: 'x',
          open_items: 40,
        },
        stats: {
          ...makeProject().stats,
          sheets_included: 4,
          sheets_included_reviewed: 4,
          items_to_review: 0,
        },
      }),
    });
    renderRoute(URL);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    expect(screen.getByText('Approved')).toHaveAttribute('data-status', 'approved');
    const tabs = screen.getByRole('navigation', { name: 'Project sections' });
    expect(within(tabs).getByRole('link', { name: /Takeoff/ })).toHaveTextContent('(Approved)');
  });

  it('says No drawings yet next to the name of a project without drawings, as the list does', async () => {
    mockProjectServer({
      project: makeProject({
        id: PROJECT_ID,
        name: 'Riverside MOB',
        stats: { ...makeProject().stats, documents: 0, sheets: 0, analyzing: false },
      }),
      sheets: [],
      documents: [],
    });
    renderRoute(URL);
    await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    expect(screen.getByText('No drawings yet')).toHaveAttribute('data-status', 'not_started');
  });

  it('counts the sheets to review on the Sheets tab', async () => {
    mockProjectServer({
      sheets: [
        makeSheet({ id: 's1', sheet_number: 'P1.0' }),
        makeSheet({ id: 's2', sheet_number: 'P1.1', reviewed: true }),
      ],
    });
    renderRoute(URL);
    const tabs = await screen.findByRole('navigation', { name: 'Project sections' });
    await waitFor(() =>
      expect(within(tabs).getByRole('link', { name: /Sheets/ })).toHaveTextContent(
        'Sheets1 to review',
      ),
    );
  });

  it('shows a project that no longer exists as not found', async () => {
    mockProjectServer(
      {},
      {
        'GET /api/projects/:pid': () => ({ status: 404, body: { detail: 'Project not found' } }),
      },
    );
    renderRoute(URL);
    expect(await screen.findByText('Project not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to projects' })).toHaveAttribute('href', '/');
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

  it('starts the edit from the text itself, keeping the heading', async () => {
    mockProjectServer();
    const { user } = renderRoute(URL);
    const heading = await screen.findByRole('heading', { level: 1, name: 'Riverside MOB' });
    // The edit button lies over the name (no pencil beside it), so the layout matches a
    // view-only account's.
    const rename = screen.getByRole('button', { name: 'Rename project' });
    expect(rename).toBeEmptyDOMElement();
    expect(rename.parentElement).toContainElement(heading);

    await user.click(rename);
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue('Riverside MOB');

    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Edit client' }));
    expect(screen.getByRole('textbox', { name: 'Client' })).toHaveValue('Hartwell');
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
            filename: 'Redwood_Plans.pdf',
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
          message: '12 of 18 sheets analyzed: 412 pipes, 230 fittings, 64 fixtures.',
        }),
      },
    );
    const { queryClient } = renderRoute(URL);

    expect(await screen.findByText('Analyzing Redwood_Plans.pdf')).toBeInTheDocument();
    expect(screen.getByText('Detecting pipes on P1.0A (7 of 18)')).toBeInTheDocument();
    expect(screen.getByText('42%')).toBeInTheDocument();
    expect(
      screen.getByRole('progressbar', { name: 'Analyzing Redwood_Plans.pdf' }),
    ).toHaveAttribute('aria-valuenow', '42');

    state.jobs = [];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });

    expect(await screen.findByText('Redwood_Plans.pdf analyzed')).toBeInTheDocument();
    expect(
      screen.getByText('12 of 18 sheets analyzed: 412 pipes, 230 fittings, 64 fixtures.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Analyzing Redwood_Plans.pdf')).not.toBeInTheDocument();
  });

  it('announces each step once, not every poll’s percentage', async () => {
    const job = makeJob({
      id: 'j1',
      project_id: PROJECT_ID,
      document_id: 'd1',
      status: 'running',
      progress: 0.3,
      step: 2,
      steps: 3,
      message: 'Reading the text, 3 of 7 sheets done',
    });
    const { state } = mockProjectServer({
      documents: [
        makeDocument({
          id: 'd1',
          project_id: PROJECT_ID,
          filename: 'Redwood_Plans.pdf',
          status: 'processing',
        }),
      ],
      sheets: [makeSheet({ status: 'analyzing' })],
      jobs: [job],
    });
    const { queryClient } = renderRoute(URL);
    expect(await screen.findByText('Analyzing Redwood_Plans.pdf')).toBeInTheDocument();
    // Mounted before any job, and says the step without its count.
    const live = screen.getByRole('status', { name: '' });
    await waitFor(() =>
      expect(live).toHaveTextContent('Analyzing Redwood_Plans.pdf: step 2 of 3, reading the text.'),
    );
    // The percentage is the progress bar's, outside the live region.
    expect(live).not.toHaveTextContent('%');

    // A new poll in the same step: nothing new to say.
    state.jobs = [{ ...job, progress: 0.5, message: 'Reading the text, 5 of 7 sheets done' }];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });
    expect(await screen.findByText('Reading the text, 5 of 7 sheets done')).toBeInTheDocument();
    expect(live).toHaveTextContent('Analyzing Redwood_Plans.pdf: step 2 of 3, reading the text.');

    state.jobs = [{ ...job, progress: 0.7, step: 3, message: 'Finding pipe on P1.0A (1 of 7)' }];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });
    await waitFor(() =>
      expect(live).toHaveTextContent(
        'Analyzing Redwood_Plans.pdf: step 3 of 3, finding pipe on P1.0A.',
      ),
    );

    // Done: the finished step doesn't stay in the page.
    state.jobs = [];
    await queryClient.invalidateQueries({ queryKey: queryKeys.activeJobs(PROJECT_ID) });
    await waitFor(() => expect(live).toBeEmptyDOMElement());
  });

  it('lets an estimator stop a running analysis', async () => {
    const job = makeJob({
      id: 'j3',
      project_id: PROJECT_ID,
      document_id: 'd1',
      status: 'running',
      progress: 0.2,
      message: 'Reading sheet 2 of 9',
    });
    const stopped = {
      ...job,
      status: 'error' as const,
      message: 'Stopped',
      error: 'Pat stopped the analysis.',
      stopped: true,
    };
    const { api, state } = mockProjectServer(
      {
        documents: [makeDocument({ id: 'd1', project_id: PROJECT_ID, filename: 'Huge.pdf' })],
        jobs: [job],
      },
      {
        'POST /api/jobs/:jid/cancel': () => {
          state.jobs = [];
          return stopped;
        },
        'GET /api/jobs/:jid': () => stopped,
      },
    );
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Stop: Analyzing Huge.pdf' }));
    await user.click(await screen.findByRole('button', { name: 'Stop analysis' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', path: '/api/jobs/j3/cancel' }),
      ),
    );
    // Stopping on purpose is said neutrally, not as a failure.
    expect(await screen.findByText('Analysis stopped')).toBeInTheDocument();
    expect(screen.getByText(/Pat stopped the analysis\./)).toBeInTheDocument();
    expect(screen.queryByText(/Couldn’t analyze/)).not.toBeInTheDocument();
    expect(screen.queryByText('Analyzing Huge.pdf')).not.toBeInTheDocument();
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
