import { screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { makeSettings, makeSheet, makeTakeoff } from '@/test/fixtures';
import { renderRoute } from '@/test/utils';

import { makeTemplate } from '@/features/exports/testData';

const URL = `/projects/${PROJECT_ID}/takeoff`;
const sheets = [makeSheet({ id: 's1', sheet_number: 'P1.0A', reviewed: true })];

const download = (filename: string) => ({
  status: 200,
  body: 'bytes',
  headers: { 'content-disposition': `attachment; filename="${filename}"` },
});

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

describe('Takeoff export menu', () => {
  it('offers the Excel template export only when the project has a template', async () => {
    mockProjectServer({ sheets, takeoff: makeTakeoff() });
    const { user } = renderRoute(URL);
    await screen.findByRole('button', { name: 'Export to Excel' });
    await user.click(screen.getByRole('button', { name: 'More export options' }));
    await screen.findByRole('menuitem', { name: /Export marked-up PDF/ });
    expect(
      screen.queryByRole('menuitem', { name: /Export to your Excel template/ }),
    ).not.toBeInTheDocument();
  });

  it('fills the Excel template with the current filters', async () => {
    const { api } = mockProjectServer(
      {
        sheets,
        takeoff: makeTakeoff(),
        settings: makeSettings({ export_template: makeTemplate() }),
      },
      { 'GET /api/projects/:pid/export.xlsx': download('riverside-takeoff-template.xlsx') },
    );
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('switch', { name: 'Include existing work' }));
    await user.click(screen.getByRole('button', { name: 'More export options' }));
    await user.click(
      await screen.findByRole('menuitem', {
        name: /Export to your Excel template.*ACME takeoff form/,
      }),
    );
    expect(await screen.findByText('riverside-takeoff-template.xlsx')).toBeInTheDocument();
    const call = api.calls.find((c) => c.path.endsWith('/export.xlsx'));
    expect(call?.query.get('template')).toBe('1');
    expect(call?.query.get('include_existing')).toBe('true');
  });

  it('downloads takeoff lines or every counted item as CSV', async () => {
    const { api } = mockProjectServer(
      { sheets, takeoff: makeTakeoff() },
      {
        'GET /api/projects/:pid/export.csv': ({ query }) =>
          download(
            query.get('detail') === 'items'
              ? 'riverside-takeoff-items.csv'
              : 'riverside-takeoff.csv',
          ),
      },
    );
    const { user } = renderRoute(URL);
    await user.click(await screen.findByRole('button', { name: 'More export options' }));
    await user.click(
      await screen.findByRole('menuitem', { name: /Export every counted item \(CSV\)/ }),
    );
    expect(await screen.findByText('riverside-takeoff-items.csv')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'More export options' }));
    await user.click(await screen.findByRole('menuitem', { name: /Export takeoff lines \(CSV\)/ }));
    expect(await screen.findByText('riverside-takeoff.csv')).toBeInTheDocument();
    await waitFor(() => {
      const csv = api.calls.filter((c) => c.path.endsWith('/export.csv'));
      expect(csv.map((c) => c.query.get('detail'))).toEqual(['items', null]);
    });
  });
});
