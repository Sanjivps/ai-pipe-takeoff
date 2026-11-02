import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createQueryClient } from '@/api/queryClient';
import { toast } from '@/components/ui';
import { makeDocument, makeJob, makeMeta, makeSheet, makeTakeoff } from '@/test/fixtures';
import type { ApprovalInfo } from '@/api/types';
import { renderRoute } from '@/test/utils';

import { installFakeXhr, mockProjectServer, PROJECT_ID } from './testServer';

afterEach(() => {
  vi.unstubAllGlobals();
});

const SHEETS_URL = `/projects/${PROJECT_ID}/sheets`;

function setOfSheets() {
  return [
    makeSheet({ id: 'p10a', sheet_number: 'P1.0A', title: 'PLUMBING PLAN', page_index: 0 }),
    makeSheet({
      id: 'p10b',
      sheet_number: 'P1.0B',
      title: 'PLUMBING PLAN - AREA B',
      page_index: 1,
      reviewed: true,
      scale: {
        pts_per_ft: null,
        text: null,
        source: 'none',
        nts: false,
        confidence: 0,
        warning: null,
      },
    }),
    makeSheet({
      id: 'm10',
      sheet_number: 'M1.0',
      title: 'MECHANICAL PLAN',
      discipline: 'mechanical',
      page_index: 2,
      counts: { pipes: 6, fittings: 4, fixtures: 0, pipe_ft: 127, existing_pipe_ft: 0 },
    }),
    makeSheet({
      id: 'mp10',
      sheet_number: 'MP1.0',
      title: 'SYMBOLS LEGEND',
      sheet_type: 'legend',
      status: 'skipped',
      included: false,
      page_index: 3,
    }),
  ];
}

describe('SheetsTab: upload', () => {
  it('starts with a drop zone and uploads a PDF with progress', async () => {
    const xhr = installFakeXhr();
    const { state } = mockProjectServer();
    const { container } = renderRoute(SHEETS_URL);

    expect(
      await screen.findByText('Drop the drawing set here, or choose a file'),
    ).toBeInTheDocument();
    expect(screen.getByText(/Drawings exported from CAD give the best results/)).toBeVisible();
    expect(screen.getByText(/Scanned sets work too: pipe is traced from the images/)).toBeVisible();
    // The three steps of a takeoff, so the path is obvious before anything is uploaded.
    const steps = screen.getByRole('list', { name: 'How a takeoff works' });
    expect(steps).toHaveTextContent('Add drawings');
    expect(steps).toHaveTextContent('Review sheets');
    expect(steps).toHaveTextContent('Approve and export');

    const file = new File(['%PDF-1.7'], 'Redwood_Plans.pdf', { type: 'application/pdf' });
    // Chosen from the keyboard: focus on the drop zone, which the sheets list replaces.
    screen.getByRole('button', { name: /Drop the drawing set here/ }).focus();
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(xhr).toHaveLength(1));
    // Focus goes to the Sheets heading beside the new upload, not to <body>.
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 2, name: 'Sheets' })).toHaveFocus(),
    );
    expect(xhr[0]?.url).toBe(`/api/projects/${PROJECT_ID}/documents`);
    expect((xhr[0]?.body?.get('file') as File).name).toBe('Redwood_Plans.pdf');

    act(() => xhr[0]?.progress(0.5));
    expect(await screen.findByText('Uploading 50%')).toBeInTheDocument();
    expect(
      screen.getByRole('progressbar', { name: 'Uploading Redwood_Plans.pdf' }),
    ).toHaveAttribute('aria-valuenow', '50');

    const document = makeDocument({
      id: 'd1',
      project_id: PROJECT_ID,
      filename: 'Redwood_Plans.pdf',
      status: 'processing',
      page_count: 18,
    });
    const job = makeJob({
      id: 'j1',
      project_id: PROJECT_ID,
      document_id: 'd1',
      message: 'Reading sheet 3 of 18',
      progress: 0.1,
    });
    state.documents = [document];
    state.jobs = [job];
    act(() => xhr[0]?.respond(201, { document, job }));

    // The upload row gives way to the document, the job strip and placeholder cards.
    expect(await screen.findByText('Analyzing Redwood_Plans.pdf')).toBeInTheDocument();
    expect(screen.getByText('Reading sheet 3 of 18')).toBeInTheDocument();
    expect(screen.queryByText(/Uploading/)).not.toBeInTheDocument();
    // Progress in one place: the strip. The set's row shows the analyzing status, and
    // placeholder cards stand in for its sheets with no extra "Reading…" line.
    expect(screen.getByRole('region', { name: 'Reading Redwood_Plans.pdf' })).toBeInTheDocument();
    expect(screen.queryByText(/Reading the sheets in/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete Redwood_Plans.pdf' })).toBeInTheDocument();
  });

  it('rejects files that are not drawings', async () => {
    const xhr = installFakeXhr();
    mockProjectServer();
    renderRoute(SHEETS_URL);
    const zone = await screen.findByRole('button', { name: /Drop the drawing set here/ });
    const notes = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    fireEvent.drop(zone, { dataTransfer: { files: [notes], types: ['Files'] } });
    expect(await screen.findByText('File not added')).toBeInTheDocument();
    expect(
      screen.getByText('notes.txt isn’t a drawing. Upload a PDF, DXF or DWG.'),
    ).toBeInTheDocument();
    expect(xhr).toHaveLength(0);
  });

  it('accepts CAD drawings (DXF, DWG) and labels them CAD', async () => {
    const xhr = installFakeXhr();
    mockProjectServer({
      documents: [
        makeDocument({ id: 'c1', filename: 'Level 1.dxf', source_format: 'dxf', page_count: 2 }),
        makeDocument({ id: 'c2', filename: 'Level 2.dwg', source_format: 'dwg', page_count: 1 }),
        makeDocument({ id: 'p1', filename: 'Set.pdf', page_count: 3 }),
      ],
    });
    const { container } = renderRoute(SHEETS_URL);
    expect(await screen.findByText('Level 1.dxf')).toBeInTheDocument();
    expect(screen.getAllByText('CAD')).toHaveLength(2);
    expect(screen.getByText(/^2 sheets,/)).toBeInTheDocument();
    expect(screen.getByText(/^1 sheet,/)).toBeInTheDocument();
    expect(screen.getByText(/^3 sheets,/)).toBeInTheDocument();

    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.accept).toContain('.dxf');
    expect(input.accept).toContain('.dwg');
    const dxf = new File(['  0\nSECTION\n'], 'Plumbing.dxf', { type: '' });
    const dwg = new File(['AC1032'], 'Plumbing.dwg', { type: '' });
    fireEvent.change(input, { target: { files: [dxf, dwg] } });
    await waitFor(() => expect(xhr).toHaveLength(2));
    expect((xhr[0]?.body?.get('file') as File).name).toBe('Plumbing.dxf');
    expect((xhr[1]?.body?.get('file') as File).name).toBe('Plumbing.dwg');
  });

  it('uses the server upload limit', async () => {
    const xhr = installFakeXhr();
    mockProjectServer(
      {},
      { 'GET /api/meta': () => makeMeta({ max_upload_mb: 1, max_pages: 500 }) },
    );
    renderRoute(SHEETS_URL);
    expect(
      await screen.findByText(/PDF, DXF or DWG up to 1(\.0)? MB and 500 pages\./),
    ).toBeInTheDocument();
    const zone = screen.getByRole('button', { name: /Drop the drawing set here/ });
    const big = new File([new Uint8Array(2 * 1024 * 1024)], 'big.pdf', {
      type: 'application/pdf',
    });
    fireEvent.drop(zone, { dataTransfer: { files: [big], types: ['Files'] } });
    expect(await screen.findByText('File not added')).toBeInTheDocument();
    expect(xhr).toHaveLength(0);
  });

  it('keeps a failed upload with the reason and Upload again', async () => {
    const xhr = installFakeXhr();
    mockProjectServer({ documents: [makeDocument({ id: 'd0', filename: 'Old.pdf' })] });
    const { container, user } = renderRoute(SHEETS_URL);
    await screen.findByText('Old.pdf');

    const file = new File(['%PDF'], 'Big.pdf', { type: 'application/pdf' });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(xhr).toHaveLength(1));
    const detail =
      'This file is larger than the 200 MB limit. Split the drawing set into smaller files and upload them separately.';
    act(() => xhr[0]?.respond(413, { detail }));

    // The reason on the row, with no "Upload failed:" prefix.
    const files = screen.getByRole('region', { name: /Drawing sets/ });
    expect(await within(files).findByText(detail)).toBeInTheDocument();
    expect(screen.queryByText(/Upload failed/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Upload again' }));
    await waitFor(() => expect(xhr).toHaveLength(2));
  });

  it('holds back a file that is already in the project, with Upload anyway', async () => {
    const xhr = installFakeXhr();
    mockProjectServer({ documents: [makeDocument({ id: 'd0', filename: 'Set.pdf' })] });
    const { container, user } = renderRoute(SHEETS_URL);
    await screen.findByText('Set.pdf');

    const file = new File(['%PDF'], 'Set copy.pdf', { type: 'application/pdf' });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(xhr).toHaveLength(1));
    const detail =
      'This file is already in the project as Set.pdf (uploaded Oct 20, 2026). Uploading it again would count every sheet twice.';
    act(() => xhr[0]?.respond(409, { detail }));

    // A plain explanation once, on the file's row (no toast repeating it); no "Upload failed".
    expect(await screen.findByText('Already in this project')).toBeInTheDocument();
    expect(screen.getAllByText(detail)).toHaveLength(1);
    expect(screen.queryByRole('status', { name: /Already in this project/ })).toBeNull();
    expect(screen.queryByText(/Upload failed/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Upload again' })).not.toBeInTheDocument();

    const files = screen.getByRole('region', { name: /Drawing sets/ });
    await user.click(within(files).getByRole('button', { name: 'Upload anyway' }));
    await waitFor(() => expect(xhr).toHaveLength(2));
    expect(xhr[1]?.url).toBe(`/api/projects/${PROJECT_ID}/documents?allow_duplicate=true`);
    expect(screen.queryByText('Already in this project')).not.toBeInTheDocument();
  });

  it('drops a refused duplicate when dismissed', async () => {
    const xhr = installFakeXhr();
    mockProjectServer({ documents: [makeDocument({ id: 'd0', filename: 'Set.pdf' })] });
    const { container, user } = renderRoute(SHEETS_URL);
    await screen.findByText('Set.pdf');
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, {
      target: { files: [new File(['%PDF'], 'Set.pdf', { type: 'application/pdf' })] },
    });
    await waitFor(() => expect(xhr).toHaveLength(1));
    act(() => xhr[0]?.respond(409, { detail: 'This file is already in the project as Set.pdf.' }));
    await user.click(await screen.findByRole('button', { name: 'Dismiss Set.pdf' }));
    expect(screen.queryByText('Already in this project')).not.toBeInTheDocument();
    expect(xhr).toHaveLength(1);
  });
});

describe('SheetsTab: failed analysis', () => {
  const failed = () =>
    makeDocument({
      id: 'd1',
      project_id: PROJECT_ID,
      filename: 'Set.pdf',
      status: 'error',
      error: 'The analysis stopped on page 3: the page could not be read.',
    });

  function server(sheets: ReturnType<typeof makeSheet>[] = []) {
    let documents = [failed()];
    let jobs: ReturnType<typeof makeJob>[] = [];
    const job = makeJob({
      id: 'j7',
      project_id: PROJECT_ID,
      document_id: 'd1',
      kind: 'analyze_document',
      status: 'running',
      progress: 0.2,
      message: 'Reading page 2 of 7',
    });
    return mockProjectServer(
      { sheets },
      {
        'GET /api/projects/:pid/documents': () => documents,
        'GET /api/projects/:pid/jobs': () => jobs,
        'POST /api/documents/:did/reanalyze': () => {
          documents = [{ ...failed(), status: 'processing', error: null }];
          jobs = [job];
          return { status: 202, body: job };
        },
      },
    );
  }

  it('says why the file failed and analyzes it again with progress', async () => {
    const { api } = server();
    const { user } = renderRoute(SHEETS_URL);
    expect(
      await screen.findByText('The analysis stopped on page 3: the page could not be read.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Analyze again' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', path: '/api/documents/d1/reanalyze' }),
      ),
    );
    // The job strip follows the analysis; the row no longer offers a retry.
    expect(await screen.findByText('Analyzing Set.pdf')).toBeInTheDocument();
    expect(screen.getByText('Reading page 2 of 7')).toBeInTheDocument();
    expect(await screen.findByText('Analyzing Set.pdf again')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Analyze again' })).not.toBeInTheDocument(),
    );
  });

  it('shows a set someone stopped as stopped, not failed, and still offers Analyze again', async () => {
    mockProjectServer({
      documents: [
        makeDocument({
          id: 'd1',
          project_id: PROJECT_ID,
          filename: 'Set.pdf',
          status: 'error',
          error: 'Pat stopped the analysis.',
          stopped: true,
        }),
      ],
    });
    renderRoute(SHEETS_URL);
    expect(await screen.findByText('Analysis stopped')).toBeInTheDocument();
    expect(screen.queryByText('Analysis failed')).not.toBeInTheDocument();
    expect(screen.getByText(/Pat stopped the analysis\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Analyze again' })).toBeInTheDocument();
  });

  it('asks first when the retry would replace work on the file’s sheets', async () => {
    const { api } = server([
      makeSheet({ id: 's1', document_id: 'd1', sheet_number: 'P1.0A', reviewed: true }),
    ]);
    const { user } = renderRoute(SHEETS_URL);
    await user.click(await screen.findByRole('button', { name: 'Analyze again' }));
    const dialog = await screen.findByRole('dialog', { name: 'Analyze Set.pdf again?' });
    expect(dialog).toHaveTextContent('1 of its sheets already has takeoff work on it');
    expect(api.calls.some((c) => c.path.endsWith('/reanalyze'))).toBe(false);
    await user.click(within(dialog).getByRole('button', { name: 'Analyze again' }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.path === '/api/documents/d1/reanalyze')).toBe(true),
    );
  });

  it('shows the server’s reason when the file can’t be analyzed again', async () => {
    mockProjectServer(
      { documents: [failed()] },
      {
        'POST /api/documents/:did/reanalyze': {
          status: 404,
          body: { detail: 'The uploaded file is missing. Delete it and upload it again.' },
        },
      },
    );
    // The app's client: failed mutations raise a toast.
    const queryClient = createQueryClient({ onMutationError: (t, d) => toast.error(t, d) });
    const { user } = renderRoute(SHEETS_URL, { queryClient });
    await user.click(await screen.findByRole('button', { name: 'Analyze again' }));
    expect(await screen.findByText('Couldn’t analyze the drawing set again')).toBeInTheDocument();
    expect(
      screen.getByText('The uploaded file is missing. Delete it and upload it again.'),
    ).toBeInTheDocument();
  });
});

describe('SheetsTab: the same sheet number in two files', () => {
  it('names the file on each copy and warns when both count', async () => {
    mockProjectServer({
      documents: [
        makeDocument({ id: 'a', project_id: PROJECT_ID, filename: 'Set rev A.pdf' }),
        makeDocument({ id: 'b', project_id: PROJECT_ID, filename: 'Set rev B.pdf' }),
      ],
      sheets: [
        makeSheet({ id: 's1', document_id: 'a', sheet_number: 'P1.0A' }),
        makeSheet({ id: 's2', document_id: 'a', sheet_number: 'P1.0B' }),
        makeSheet({ id: 's3', document_id: 'b', sheet_number: 'P1.0A' }),
      ],
    });
    renderRoute(SHEETS_URL);
    const first = await screen.findByRole('article', { name: 'Sheet P1.0A (Set rev A.pdf)' });
    const second = screen.getByRole('article', { name: 'Sheet P1.0A (Set rev B.pdf)' });
    expect(first).toHaveTextContent('Set rev A.pdf');
    expect(second).toHaveTextContent('Set rev B.pdf');
    // The reason is visible on the card, not only in a tooltip; the file name follows it.
    expect(first).toHaveTextContent('Counted twice·Set rev A.pdf');
    expect(second).toHaveTextContent('Counted twice·Set rev B.pdf');
    expect(first).toHaveTextContent(/the takeoff counts this sheet twice/);
    expect(
      within(first).getByRole('link', { name: 'Open P1.0A (Set rev A.pdf)' }),
    ).toHaveAccessibleDescription(
      expect.stringContaining('Turn off In takeoff on the copy you don’t need.'),
    );
    // One callout over the grid says it for the whole set.
    expect(screen.getByText('P1.0A is counted twice')).toBeInTheDocument();
    // A sheet number used once needs no file name.
    expect(screen.getByRole('article', { name: 'Sheet P1.0B' })).not.toHaveTextContent('.pdf');
  });

  it('only notes the other copy when one of them is excluded', async () => {
    mockProjectServer({
      documents: [
        makeDocument({ id: 'a', project_id: PROJECT_ID, filename: 'Set rev A.pdf' }),
        makeDocument({ id: 'b', project_id: PROJECT_ID, filename: 'Set rev B.pdf' }),
      ],
      sheets: [
        makeSheet({ id: 's1', document_id: 'a', sheet_number: 'P1.0A', included: false }),
        makeSheet({ id: 's3', document_id: 'b', sheet_number: 'P1.0A' }),
      ],
    });
    renderRoute(SHEETS_URL);
    const kept = await screen.findByRole('article', { name: 'Sheet P1.0A (Set rev B.pdf)' });
    expect(kept).toHaveTextContent('Another sheet in this project is also numbered P1.0A');
    expect(kept).not.toHaveTextContent(/counts this sheet twice/);
    expect(kept).not.toHaveTextContent('Counted twice');
    expect(screen.queryByText(/is counted twice/)).not.toBeInTheDocument();
  });
});

describe('SheetsTab: sheets', () => {
  it('groups sheets by discipline with Other sheets collapsed', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user } = renderRoute(SHEETS_URL);

    const plumbing = await screen.findByRole('region', { name: /Plumbing/ });
    expect(within(plumbing).getByRole('button', { name: /Plumbing 2 sheets/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(within(plumbing).getByText('1 of 2 reviewed')).toBeInTheDocument();
    expect(
      within(plumbing)
        .getAllByRole('article')
        .map((a) => a.getAttribute('aria-label')),
    ).toEqual(['Sheet P1.0A', 'Sheet P1.0B']);

    const p10a = within(plumbing).getByRole('article', { name: 'Sheet P1.0A' });
    expect(within(p10a).getByRole('link')).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/p10a`,
    );
    expect(p10a).toHaveTextContent('42 pipes');
    expect(p10a).toHaveTextContent('12 fixtures');
    expect(p10a).toHaveTextContent('318 LF');
    expect(p10a).toHaveTextContent('1/4" = 1\'-0"');

    const p10b = within(plumbing).getByRole('article', { name: 'Sheet P1.0B' });
    expect(p10b).toHaveTextContent('Reviewed');
    expect(p10b).toHaveTextContent('No scale');

    const other = screen.getByRole('region', { name: /Other sheets/ });
    const toggle = within(other).getByRole('button', { name: /Other sheets 1 sheet/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(within(other).queryByRole('article')).not.toBeInTheDocument();
    await user.click(toggle);
    expect(within(other).getByRole('article', { name: 'Sheet MP1.0' })).toHaveTextContent(
      'Not analyzed',
    );
  });

  it('opens Other sheets when a sheet there is in the takeoff and not reviewed yet', async () => {
    const riser = makeSheet({
      id: 'p21',
      sheet_number: 'P2.1',
      title: 'PLUMBING RISER DIAGRAM',
      sheet_type: 'riser',
      status: 'skipped',
      included: true,
      page_index: 4,
      counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
    });
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: [...setOfSheets().map((s) => ({ ...s, reviewed: true })), riser],
    });
    renderRoute(SHEETS_URL);
    const other = await screen.findByRole('region', { name: /Other sheets/ });
    // Open by default, and the header says why the tab still counts a sheet to review.
    expect(
      within(other).getByRole('button', { name: /Other sheets 2 sheets · 1 to review/ }),
    ).toHaveAttribute('aria-expanded', 'true');
    const card = within(other).getByRole('article', { name: 'Sheet P2.1' });
    // Not "Not analyzed": a riser diagram isn't analyzed on purpose, and says how it counts.
    expect(card).not.toHaveTextContent('Not analyzed');
    expect(card).toHaveTextContent('Vertical pipe is counted from the plans.');
    // The legend keeps its badge, without repeating the group's "Not analyzed automatically".
    const legend = within(other).getByRole('article', { name: 'Sheet MP1.0' });
    expect(legend).toHaveTextContent('Not analyzed');
    expect(legend).not.toHaveTextContent('Not analyzed automatically');
    // The riser diagram is still to review: not "Every takeoff sheet is reviewed".
    expect(screen.queryByText(/Every takeoff sheet is reviewed/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review next sheet/ })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/p21?review=1`,
    );
  });

  it('shows new and existing pipe separately, as the takeoff counts them', async () => {
    const sheets = setOfSheets();
    sheets[0] = {
      ...sheets[0]!,
      counts: { pipes: 20, fittings: 8, fixtures: 4, pipe_ft: 45.5, existing_pipe_ft: 555.4 },
    };
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets,
    });
    renderRoute(SHEETS_URL);

    const plumbing = await screen.findByRole('region', { name: /Plumbing/ });
    const p10a = within(plumbing).getByRole('article', { name: 'Sheet P1.0A' });
    expect(p10a).toHaveTextContent('46 LF');
    expect(p10a).toHaveTextContent('+555 LF existing');
    expect(p10a).not.toHaveTextContent('601');
    // P1.0B has no existing pipe: no existing sub-value.
    const p10b = within(plumbing).getByRole('article', { name: 'Sheet P1.0B' });
    expect(p10b).not.toHaveTextContent('existing');
    // Group: 45.5 + 318.25 new on the plans, 555.4 existing.
    expect(within(plumbing).getByText('364 LF').closest('p')).toHaveTextContent(
      '364 LF on the plans+555 LF existing',
    );
  });

  it('adds each group’s vertical pipe, so the groups add up to Measured pipe', async () => {
    const sheets = setOfSheets();
    sheets[0] = { ...sheets[0]!, counts: { ...sheets[0]!.counts, pipe_ft: 1000 } };
    sheets[1] = { ...sheets[1]!, counts: { ...sheets[1]!.counts, pipe_ft: 57 } };
    const base = makeTakeoff({ project_id: PROJECT_ID });
    const riser = {
      ...base.lines[0]!,
      item_type: 'riser',
      description: '4" PVC DWV Sch 40 — Sanitary / Waste — vertical',
      quantity: 112,
      sheets: ['P1.0A', 'M1.0'],
      by_sheet: { 'P1.0A': 100, 'M1.0': 12 },
    };
    // 1,057 LF on the plumbing plans + 127 LF on the mechanical plan + 112 LF vertical.
    const takeoff = makeTakeoff({
      project_id: PROJECT_ID,
      lines: [riser],
      summary: { ...base.summary, total_pipe_ft: 1296 },
    });
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets,
      takeoff,
    });
    renderRoute(SHEETS_URL);

    const plumbing = await screen.findByRole('region', { name: /Plumbing/ });
    const mechanical = screen.getByRole('region', { name: /Mechanical/ });
    const plumbingLine = within(plumbing).getByText('1,057 LF').closest('p')!;
    expect(plumbingLine).toHaveTextContent('1,057 LF on the plans');
    expect(await within(plumbing).findByText('+100 LF vertical')).toBeInTheDocument();
    expect(within(mechanical).getByText('127 LF').closest('p')).toHaveTextContent(
      '127 LF on the plans+12 LF vertical',
    );
    // Plan + vertical of each group adds up to the header's Measured pipe.
    const measured = screen.getByText('Measured pipe').closest('div')!;
    await waitFor(() => expect(measured).toHaveTextContent('1,296'));
    expect(1057 + 100 + 127 + 12).toBe(1296);
  });

  it('filters by discipline and by sheets that need review', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user, router } = renderRoute(SHEETS_URL);
    await screen.findByRole('region', { name: /Plumbing/ });

    await user.click(screen.getByRole('radio', { name: /Mechanical/ }));
    expect(screen.queryByRole('region', { name: /Plumbing/ })).not.toBeInTheDocument();
    expect(screen.getByRole('article', { name: 'Sheet M1.0' })).toBeInTheDocument();
    expect(router.state.location.search).toBe('?discipline=mechanical');

    await user.click(screen.getByRole('radio', { name: /All/ }));
    const needsReview = screen.getByRole('button', { name: /Not reviewed/ });
    expect(needsReview).toHaveAttribute('aria-pressed', 'false');
    await user.click(needsReview);
    expect(needsReview).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByRole('article').map((a) => a.getAttribute('aria-label'))).toEqual([
      'Sheet P1.0A',
      'Sheet M1.0',
    ]);
  });

  it('includes, excludes and marks sheets reviewed from the card', async () => {
    const { api } = mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user } = renderRoute(SHEETS_URL);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });

    await user.click(within(card).getByRole('switch', { name: 'Include P1.0A in takeoff' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/sheets/p10a',
          body: { included: false },
        }),
      ),
    );

    const toggle = within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' });
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await user.click(toggle);
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/sheets/p10a',
          body: { reviewed: true },
        }),
      ),
    );
    // One name in both states; aria-pressed says which.
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'true'));
    expect(toggle).toHaveTextContent('Reviewed');
  });

  it('keeps focus on the review toggle when it is pressed from the keyboard', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user } = renderRoute(SHEETS_URL);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });
    const toggle = within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' });
    toggle.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'true'));
    // The same element, still focused: the state flip doesn't remount it.
    expect(within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' })).toBe(toggle);
    expect(document.activeElement).toBe(toggle);
    await user.keyboard('{Enter}');
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'false'));
    expect(document.activeElement).toBe(toggle);
  });

  it('moves focus to the next card when Not reviewed hides the one just reviewed', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user } = renderRoute(`${SHEETS_URL}?review=1`);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });
    within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' }).focus();
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(screen.queryByRole('article', { name: 'Sheet P1.0A' })).not.toBeInTheDocument(),
    );
    // M1.0 is the next card left to review.
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole('button', { name: 'Mark reviewed: M1.0' }),
      ),
    );
    // The last one: nothing left in this view, so Clear filters takes focus (not <body>).
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Nothing left to review here')).toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).toHaveTextContent('Clear filters'));
    expect(document.activeElement).toHaveAttribute('data-sheets-empty-action');
  });

  it('says a sheet marked reviewed left the Not reviewed view, with Undo to bring it back', async () => {
    const { api } = mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets().map((s) =>
        s.id === 'p10a' ? { ...s, counts: { ...s.counts, needs_review: 15 } } : s,
      ),
    });
    const { user } = renderRoute(`${SHEETS_URL}?review=1`);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });
    await user.click(within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' }));
    await waitFor(() =>
      expect(screen.queryByRole('article', { name: 'Sheet P1.0A' })).not.toBeInTheDocument(),
    );
    expect(await screen.findByText('P1.0A marked reviewed')).toBeInTheDocument();
    expect(
      screen.getByText('15 items still need review. 1 sheet left to review.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/sheets/p10a',
          body: { reviewed: false },
        }),
      ),
    );
    expect(await screen.findByRole('article', { name: 'Sheet P1.0A' })).toBeInTheDocument();
    act(() => toast.clear());
  });

  it('says nothing when the reviewed card stays on screen: its Reviewed state is the feedback', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { user } = renderRoute(SHEETS_URL);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });
    const toggle = within(card).getByRole('button', { name: 'Mark reviewed: P1.0A' });
    await user.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'true'));
    expect(screen.queryByText('P1.0A marked reviewed')).not.toBeInTheDocument();
  });

  it('comes back from the viewer to the sheet that was open, focused', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    const { router } = renderRoute(`/projects/${PROJECT_ID}/takeoff`);
    await act(() => router.navigate(SHEETS_URL, { state: { fromSheet: 'm10' } }));
    const card = await screen.findByRole('article', { name: 'Sheet M1.0' });
    await waitFor(() =>
      expect(document.activeElement).toBe(within(card).getByRole('link', { name: 'Open M1.0' })),
    );
    // Once only: the state is cleared, so a refresh doesn't do it again.
    await waitFor(() => expect(router.state.location.state).toBeNull());
    expect(router.state.location.pathname).toBe(SHEETS_URL);
  });

  it('re-analyzes a sheet from the card after asking, keeping corrections', async () => {
    const { api } = mockProjectServer(
      {
        documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
        sheets: setOfSheets(),
      },
      {
        'POST /api/sheets/:sid/reanalyze': ({ params }) => ({
          status: 202,
          body: makeJob({
            id: 'j7',
            project_id: PROJECT_ID,
            kind: 'reanalyze_sheet',
            sheet_id: params.sid,
          }),
        }),
      },
    );
    const { user } = renderRoute(SHEETS_URL);
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });

    await user.click(within(card).getByRole('button', { name: 'More actions for P1.0A' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Re-analyze sheet…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Re-analyze P1.0A?' });
    expect(dialog).toHaveTextContent(
      'Detection runs again on this sheet. Your corrections and items you marked verified are kept.',
    );
    expect(api.calls.some((c) => c.path.endsWith('/reanalyze'))).toBe(false);

    await user.click(within(dialog).getByRole('button', { name: 'Re-analyze sheet' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', path: '/api/sheets/p10a/reanalyze' }),
      ),
    );
    expect(await screen.findByText('Re-analyzing P1.0A')).toBeInTheDocument();
  });

  it('sets expectations for scanned sheets traced from the image', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID, kind: 'raster' })],
      sheets: [
        makeSheet({
          id: 't1',
          sheet_number: 'P1.0A',
          discipline: 'plumbing',
          sheet_type: 'plan',
          status: 'ready',
          is_raster: true,
          has_vector: true,
        }),
      ],
    });
    const { user } = renderRoute(SHEETS_URL);
    expect(
      await screen.findByText(
        'Scanned drawings: check every item and calibrate each sheet’s scale',
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByText('Scanned drawings: take these sheets off by hand'),
    ).not.toBeInTheDocument();
    // Said once, in the callout and on the drawing set's row, not on every card.
    const card = await screen.findByRole('article', { name: 'Sheet P1.0A' });
    expect(card).not.toHaveTextContent(/scan/i);
    await user.click(screen.getByRole('button', { name: '1 drawing set' }));
    expect(screen.getByRole('region', { name: /Drawing sets/ })).toHaveTextContent('Scanned');
    // The next step agrees with the callout: check what was found, not "trace by hand".
    expect(
      screen.getByText(/check what was found against the drawing, then mark it reviewed/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/trace pipe and count fittings/)).not.toBeInTheDocument();
  });

  it('shows a scan whose reading failed as failed, with why, and offers Re-analyze', async () => {
    const why =
      'This scanned sheet couldn’t be traced (it took longer than 1 second). Take it off with the manual tools.';
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID, kind: 'raster' })],
      sheets: [
        makeSheet({
          id: 'r1',
          sheet_number: null,
          title: null,
          discipline: 'unknown',
          sheet_type: 'other',
          status: 'error',
          is_raster: true,
          has_vector: false,
          warnings: [why],
          counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
        }),
      ],
    });
    const { user } = renderRoute(SHEETS_URL);
    const card = await screen.findByRole('article', { name: 'Sheet 1 (unnumbered)' });
    expect(card).toHaveTextContent('Analysis failed');
    expect(card).toHaveTextContent('or re-analyze it');
    expect(screen.queryByText('Other sheets')).not.toBeInTheDocument();
    await user.click(
      within(card).getByRole('button', { name: 'More actions for Sheet 1 (unnumbered)' }),
    );
    expect(await screen.findByRole('menuitem', { name: 'Re-analyze sheet…' })).toBeInTheDocument();
  });

  it('edits sheet details, which can move a sheet into a takeoff group', async () => {
    const { api } = mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID, kind: 'raster' })],
      sheets: [
        makeSheet({
          id: 'r1',
          sheet_number: null,
          title: null,
          discipline: 'unknown',
          sheet_type: 'other',
          status: 'skipped',
          is_raster: true,
          has_vector: false,
          counts: { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 },
        }),
      ],
    });
    const { user } = renderRoute(SHEETS_URL);

    // A scanned set: explained, and "Other sheets" opens by default since it's all there is.
    expect(
      await screen.findByText('Scanned drawings: take these sheets off by hand'),
    ).toBeInTheDocument();
    const card = await screen.findByRole('article', { name: 'Sheet 1 (unnumbered)' });
    expect(card).toHaveTextContent('Scanned');
    expect(card).toHaveTextContent('Take it off by hand with the drawing tools');

    await user.click(
      within(card).getByRole('button', { name: 'More actions for Sheet 1 (unnumbered)' }),
    );
    expect(screen.queryByRole('menuitem', { name: 'Re-analyze sheet…' })).not.toBeInTheDocument();
    await user.click(await screen.findByRole('menuitem', { name: /Edit sheet details/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit Sheet 1 (unnumbered)' });
    await user.type(within(dialog).getByLabelText('Sheet number'), 'P1.0A');
    await user.click(within(dialog).getByRole('button', { name: 'Save sheet' }));

    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/sheets/r1',
          body: { sheet_number: 'P1.0A' },
        }),
      ),
    );
    expect(await screen.findByText('Sheet updated')).toBeInTheDocument();
  });

  it('lists an unclassified sheet under Plumbing in one step', async () => {
    const { api } = mockProjectServer(
      {
        documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
        sheets: [
          makeSheet({
            id: 'r1',
            sheet_number: 'P2.0',
            discipline: 'unknown',
            sheet_type: 'other',
            status: 'skipped',
            is_raster: true,
          }),
          makeSheet({
            id: 'v1',
            sheet_number: 'P3.0',
            discipline: 'architectural',
            sheet_type: 'plan',
            status: 'skipped',
            is_raster: false,
          }),
        ],
      },
      {
        'POST /api/sheets/:sid/reanalyze': ({ params }) => ({
          status: 202,
          body: makeJob({
            id: 'j9',
            project_id: PROJECT_ID,
            kind: 'reanalyze_sheet',
            sheet_id: params.sid,
          }),
        }),
      },
    );
    const { user } = renderRoute(SHEETS_URL);

    const raster = await screen.findByRole('article', { name: 'Sheet P2.0' });
    await user.click(within(raster).getByRole('button', { name: 'More actions for P2.0' }));
    await user.click(await screen.findByRole('menuitem', { name: 'List under Plumbing' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({
          method: 'PATCH',
          path: '/api/sheets/r1',
          body: { discipline: 'plumbing', sheet_type: 'plan' },
        }),
      ),
    );
    expect(await screen.findByText('P2.0 listed under Plumbing')).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: /Plumbing 1 sheet/ })).toBeInTheDocument();
    expect(api.calls.some((c) => c.path.endsWith('/reanalyze'))).toBe(false);

    // A vector sheet the classifier skipped is re-analyzed after the move.
    const vector = screen.getByRole('article', { name: 'Sheet P3.0' });
    await user.click(within(vector).getByRole('button', { name: 'More actions for P3.0' }));
    await user.click(await screen.findByRole('menuitem', { name: 'List under Mechanical' }));
    await waitFor(() =>
      expect(api.calls).toContainEqual(
        expect.objectContaining({ method: 'POST', path: '/api/sheets/v1/reanalyze' }),
      ),
    );
  });

  it('folds the drawing sets into a control beside the filters until one needs attention', async () => {
    const { state } = mockProjectServer({
      documents: [
        makeDocument({ id: 'd1', project_id: PROJECT_ID, filename: 'Set.pdf' }),
        makeDocument({ id: 'd2', project_id: PROJECT_ID, filename: 'Addendum 1.pdf' }),
      ],
      sheets: setOfSheets(),
    });
    const queryClient = createQueryClient();
    const { user } = renderRoute(SHEETS_URL, { queryClient });
    const toggle = await screen.findByRole('button', { name: '2 drawing sets' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('region', { name: /Drawing sets/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add drawings' })).toBeInTheDocument();

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const sets = screen.getByRole('region', { name: 'Drawing sets' });
    expect(sets).toHaveTextContent('Set.pdf');
    expect(sets).toHaveTextContent('Addendum 1.pdf');

    // A failed analysis shows the full list inline, with its reason and the retry.
    state.documents = [
      { ...state.documents[0]!, status: 'error', error: 'The file is damaged.' },
      state.documents[1]!,
    ];
    await act(async () => {
      await queryClient.invalidateQueries();
    });
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: '2 drawing sets' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('region', { name: /Drawing sets/ })).toHaveTextContent(
      'The file is damaged.',
    );
    expect(screen.getByRole('button', { name: 'Analyze again' })).toBeInTheDocument();
  });

  it('deletes a drawing file after confirmation', async () => {
    let documents = [
      makeDocument({ id: 'd1', project_id: PROJECT_ID, filename: 'Set.pdf', page_count: 7 }),
    ];
    const { api } = mockProjectServer(
      { sheets: setOfSheets() },
      {
        'GET /api/projects/:pid/documents': () => documents,
        'DELETE /api/documents/:did': () => {
          documents = [];
          return { status: 204 };
        },
      },
    );
    const { user } = renderRoute(SHEETS_URL);
    await user.click(await screen.findByRole('button', { name: /^\d+ drawing sets?$/ }));
    await user.click(await screen.findByRole('button', { name: 'Delete Set.pdf' }));
    const dialog = await screen.findByRole('dialog', { name: 'Delete Set.pdf?' });
    expect(dialog).toHaveTextContent('Its 7 sheets and every pipe, fitting and fixture');
    await user.click(within(dialog).getByRole('button', { name: 'Delete drawing set' }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.method === 'DELETE' && c.path === '/api/documents/d1')).toBe(
        true,
      ),
    );
    expect(await screen.findByText('Drawing set deleted')).toBeInTheDocument();
  });

  it('points to the takeoff once every sheet is reviewed', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets().map((s) => ({ ...s, reviewed: true })),
    });
    renderRoute(SHEETS_URL);
    expect(
      await screen.findByText('Every takeoff sheet is reviewed. The takeoff is ready to approve.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View takeoff' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/takeoff`,
    );
    expect(screen.queryByRole('link', { name: /Review next sheet/ })).not.toBeInTheDocument();
  });

  it('says the takeoff is approved, or to approve it again once it changed', async () => {
    const approval = {
      approved: true,
      stale: false,
      approved_by: 'u1',
      approved_at: '2026-10-01T12:00:00Z',
      note: null,
      takeoff_hash: null,
    } satisfies ApprovalInfo;
    const { state } = mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets().map((s) => ({ ...s, reviewed: true })),
      takeoff: makeTakeoff({
        project_id: PROJECT_ID,
        approval,
      }),
    });
    const { unmount } = renderRoute(SHEETS_URL);
    expect(
      await screen.findByText('Every takeoff sheet is reviewed and the takeoff is approved.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ready to approve/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View takeoff' })).toBeInTheDocument();
    unmount();

    state.takeoff = makeTakeoff({
      project_id: PROJECT_ID,
      approval: { ...approval, stale: true },
    });
    renderRoute(SHEETS_URL);
    expect(
      await screen.findByText(
        'Every takeoff sheet is reviewed. The quantities changed after the takeoff was approved, so approve it again.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ready to approve/)).not.toBeInTheDocument();
  });

  it('says when the takeoff was approved with items still to review, and leads to them', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets().map((s) => ({
        ...s,
        reviewed: true,
        counts: { ...s.counts, needs_review: s.id === 'm10' ? 40 : 0 },
      })),
      takeoff: makeTakeoff({
        project_id: PROJECT_ID,
        summary: { ...makeTakeoff().summary, items_to_review: 40 },
        approval: {
          approved: true,
          stale: false,
          approved_by: 'u1',
          approved_at: '2026-10-01T12:00:00Z',
          note: null,
          takeoff_hash: null,
        },
      }),
    });
    renderRoute(SHEETS_URL);
    expect(
      await screen.findByText(
        'Every takeoff sheet is reviewed. The takeoff was approved with 40 items still needing review.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/and the takeoff is approved/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review items/ })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/m10`,
    );
  });

  it('makes reviewing the next sheet the main action while sheets need review', async () => {
    mockProjectServer({
      documents: [makeDocument({ id: 'doc', project_id: PROJECT_ID })],
      sheets: setOfSheets(),
    });
    renderRoute(SHEETS_URL);
    // P1.0A is the first included plumbing sheet not yet reviewed: the viewer opens it in
    // review mode, which steps through the rest.
    expect(await screen.findByRole('link', { name: /Review next sheet/ })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/sheets/p10a?review=1`,
    );
    expect(screen.queryByRole('link', { name: 'View takeoff' })).not.toBeInTheDocument();
  });
});
