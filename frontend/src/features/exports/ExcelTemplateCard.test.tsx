import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createQueryClient } from '@/api/queryClient';
import type { ExportTemplate } from '@/api/types';
import { toast } from '@/components/ui';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSettings } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { makeTemplate, makeTemplateInfo } from './testData';
import type { ExportTemplateInfo, ExportTemplateUpdate } from './types';

const URL = `/projects/${PROJECT_ID}/settings`;
const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

beforeEach(() => {
  Object.assign(globalThis.URL, {
    createObjectURL: vi.fn(() => 'blob:export'),
    revokeObjectURL: vi.fn(),
  });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Project server with a stateful export-template endpoint. */
function templateServer(initial: ExportTemplate | null = null, extra = {}) {
  let info: ExportTemplateInfo | null = initial ? makeTemplateInfo({ template: initial }) : null;
  const server = mockProjectServer(
    { settings: makeSettings({ export_template: initial }) },
    {
      'GET /api/projects/:pid/export-template': () =>
        info ?? { status: 404, body: { detail: 'No Excel template is set for this project.' } },
      'POST /api/projects/:pid/export-template': () => {
        info = makeTemplateInfo();
        server.state.settings = { ...server.state.settings, export_template: info.template };
        return { status: 201, body: info };
      },
      'PUT /api/projects/:pid/export-template': ({ body }) => {
        const change = body as ExportTemplateUpdate;
        const template = { ...(info ?? makeTemplateInfo()).template, ...change };
        info = makeTemplateInfo({ template });
        server.state.settings = { ...server.state.settings, export_template: template };
        return info;
      },
      'DELETE /api/projects/:pid/export-template': () => {
        info = null;
        server.state.settings = { ...server.state.settings, export_template: null };
        return { status: 204 };
      },
      ...extra,
    },
  );
  return server;
}

const calls = (api: ReturnType<typeof mockProjectServer>['api'], method: string) =>
  api.calls.filter((c) => c.method === method && c.path.endsWith('/export-template'));

describe('ExcelTemplateCard', () => {
  it('reuses the template already set up on another project', async () => {
    const reused = makeTemplate({ filename: 'northwind_plumbing_estimate.xlsx' });
    const server = templateServer(null, {
      'GET /api/projects/:pid/export-template/sources': () => [
        {
          project_id: 'p-north',
          project_name: 'Northgate Medical Office',
          filename: 'northwind_plumbing_estimate.xlsx',
          uploaded_at: '2026-10-20T15:00:00Z',
        },
      ],
      'POST /api/projects/:pid/export-template/copy': () => {
        const info = makeTemplateInfo({ template: reused });
        server.state.settings = { ...server.state.settings, export_template: reused };
        return { status: 201, body: info };
      },
    });
    const { user } = renderRoute(URL);
    await user.click(
      await screen.findByRole('button', { name: 'Use a template from another project' }),
    );
    await user.click(await screen.findByRole('menuitem', { name: /Northgate Medical Office/ }));
    expect(await screen.findByText('Excel template added')).toBeInTheDocument();
    // The menu's trigger went with the dropzone: focus moves to the Columns heading.
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 4, name: 'Columns' })).toHaveFocus(),
    );
    expect(
      server.api.calls.find((c) => c.method === 'POST' && c.path.endsWith('/copy'))?.body,
    ).toEqual({ source_project_id: 'p-north' });
    expect(await screen.findByText('northwind_plumbing_estimate.xlsx')).toBeInTheDocument();
  });

  it('offers no reuse when no other project has a template', async () => {
    templateServer(null, { 'GET /api/projects/:pid/export-template/sources': () => [] });
    renderRoute(URL);
    await screen.findByText('Drop the Excel template here, or choose a file');
    expect(
      screen.queryByRole('button', { name: 'Use a template from another project' }),
    ).toBeNull();
  });

  it('uploads a template and shows the columns it matched, with a preview', async () => {
    const { api } = templateServer();
    const { container } = renderRoute(URL);
    expect(
      await screen.findByText('Drop the Excel template here, or choose a file'),
    ).toBeInTheDocument();

    screen.getByRole('button', { name: /Drop the Excel template here/ }).focus();
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(['xlsx'], 'ACME takeoff form.xlsx', { type: XLSX_TYPE })] },
    });

    expect(await screen.findByText('Excel template uploaded')).toBeInTheDocument();
    // "Check them below": focus is on the Columns heading, not on <body>.
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 4, name: 'Columns' })).toHaveFocus(),
    );
    expect(
      screen.getByText(/matched on the “Material Takeoff” worksheet\. Check them below\.$/),
    ).toBeInTheDocument();
    expect(calls(api, 'POST')).toHaveLength(1);
    const init = api.fetch.mock.calls.find(([, i]) => i?.method === 'POST')?.[1];
    expect((init?.body as FormData).get('file')).toBeInstanceOf(File);
    expect(screen.getByText('ACME takeoff form.xlsx')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Column E is filled with' })).toHaveTextContent(
      'Quantity',
    );
    expect(screen.getByRole('combobox', { name: 'Column D is filled with' })).toHaveTextContent(
      'Leave empty',
    );
    expect(
      screen.getByText('3 lines will be written to the “Material Takeoff” worksheet, rows 8–10.'),
    ).toBeInTheDocument();
    const preview = screen.getByRole('table', { name: 'Preview of the first rows' });
    expect(within(preview).getByText('Qty')).toBeInTheDocument();
    expect(within(preview).getByText('120.5')).toBeInTheDocument();
    expect(within(preview).getByText('Water Closet (WC)')).toBeInTheDocument();
    // The template saves itself: the settings form has nothing unsaved.
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();
  });

  it('refuses files that are not workbooks before uploading', async () => {
    const { api } = templateServer();
    const { container } = renderRoute(URL);
    await screen.findByText('Drop the Excel template here, or choose a file');
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    const pdf = new File(['%PDF'], 'drawings.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [pdf] } });
    expect(await screen.findByText('Choose an Excel workbook')).toBeInTheDocument();
    expect(calls(api, 'POST')).toHaveLength(0);
  });

  it('shows why the server refused a template', async () => {
    templateServer(null, {
      'POST /api/projects/:pid/export-template': {
        status: 422,
        body: {
          detail: 'This is an old-style .xls workbook. Open it in Excel and save it as .xlsx.',
        },
      },
    });
    const queryClient = createQueryClient({
      onMutationError: (title, detail) => toast.error(title, detail),
    });
    const { user, container } = renderRoute(URL, { queryClient });
    await screen.findByText('Drop the Excel template here, or choose a file');
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    await user.upload(input, new File(['x'], 'old.xlsx', { type: XLSX_TYPE }));
    expect(await screen.findByText('Couldn’t use this template')).toBeInTheDocument();
    expect(screen.getByText(/old-style \.xls workbook/)).toBeInTheDocument();
    expect(screen.getByText('Drop the Excel template here, or choose a file')).toBeInTheDocument();
  });

  it('remaps a column and saves it right away', async () => {
    const { api } = templateServer(makeTemplate());
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('combobox', { name: 'Column G is filled with' }));
    await user.click(await screen.findByRole('option', { name: /Sheets/ }));
    await waitFor(() => expect(calls(api, 'PUT')).toHaveLength(1));
    expect(calls(api, 'PUT')[0]?.body).toEqual({
      columns: {
        line_no: 'A',
        description: 'B',
        size_label: 'C',
        quantity: 'E',
        unit: 'F',
        sheets: 'G',
      },
    });
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Column G is filled with' })).toHaveTextContent(
        'Sheets',
      ),
    );
  });

  it('moves the header row, chooses the lines and the items tab', async () => {
    const { api } = templateServer(makeTemplate());
    const { user } = renderRoute(URL);
    const header = await screen.findByRole('spinbutton', { name: 'Header row' });
    await user.clear(header);
    await user.type(header, '5{Enter}');
    await waitFor(() => expect(calls(api, 'PUT').at(-1)?.body).toEqual({ header_row: 5 }));

    await user.click(await screen.findByRole('checkbox', { name: 'Hangers' }));
    await waitFor(() =>
      expect(calls(api, 'PUT').at(-1)?.body).toEqual({
        categories: ['pipe', 'fitting', 'fixture'],
      }),
    );
    await user.click(screen.getByRole('switch', { name: /Takeoff Items/ }));
    await waitFor(() => expect(calls(api, 'PUT').at(-1)?.body).toEqual({ add_items_sheet: false }));
  });

  it('lists what to check and downloads a filled copy', async () => {
    const { api } = templateServer(makeTemplate(), {
      'GET /api/projects/:pid/export-template': makeTemplateInfo({
        warnings: [
          'No column is matched to Description, so the exported rows won’t say what each line is.',
        ],
      }),
      'GET /api/projects/:pid/export.xlsx': {
        status: 200,
        body: 'xlsx',
        headers: {
          'content-disposition': 'attachment; filename="riverside-takeoff-template.xlsx"',
        },
      },
    });
    const { user } = renderRoute(URL);
    expect(await screen.findByText('Check before exporting')).toBeInTheDocument();
    expect(screen.getByText(/No column is matched to Description/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Download filled copy' }));
    expect(await screen.findByText('riverside-takeoff-template.xlsx')).toBeInTheDocument();
    const call = api.calls.find((c) => c.path.endsWith('/export.xlsx'));
    expect(call?.query.get('template')).toBe('1');
  });

  it('removes the template after confirming', async () => {
    const { api } = templateServer(makeTemplate());
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'Remove' }));
    const dialog = await screen.findByRole('dialog', { name: 'Remove the Excel template?' });
    await user.click(within(dialog).getByRole('button', { name: 'Remove template' }));
    await waitFor(() => expect(calls(api, 'DELETE')).toHaveLength(1));
    expect(await screen.findByText('Excel template removed')).toBeInTheDocument();
    expect(
      await screen.findByText('Drop the Excel template here, or choose a file'),
    ).toBeInTheDocument();
  });
});
