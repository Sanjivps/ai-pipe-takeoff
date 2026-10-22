/**
 * Calibrate scale dialog: it compares the new scale with the one in use where the line was
 * drawn, warns before a scale far from it rewrites every length (never blocking), stays calm
 * about a half-size print, and sets the scale through the editor so it can be undone.
 */
import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { Point, SheetOut } from '@/api/types';
import { makeSheet } from '@/test/fixtures';
import { renderWithProviders } from '@/test/utils';

import { calibrationCheck } from '../lib/calibrationCheck';
import { ViewerServicesContext, type ViewerServices } from '../state/context';
import { createStore, initialViewerState, ViewerStoreContext } from '../state/store';
import type { Editor } from '../state/useEditor';
import type { ViewerActions } from '../state/useViewerActions';
import { ViewportController } from '../state/viewportController';
import { CalibrateDialog } from './ToolDialogs';

// 1/8" = 1'-0" is 9 pt per foot; a 180 pt line measures 20'-0" at that scale.
const LINE: [Point, Point] = [
  [100, 100],
  [280, 100],
];

function renderDialog(sheet: SheetOut = makeSheet({ id: 'sheet' })) {
  const store = createStore(initialViewerState({ tool: 'calibrate', calibration: LINE }));
  const applyScale = vi.fn<Editor['applyScale']>().mockResolvedValue(true);
  const services: ViewerServices = {
    sheetId: sheet.id,
    projectId: sheet.project_id,
    store,
    controller: new ViewportController(),
    editor: { applyScale } as unknown as Editor,
    actions: {} as ViewerActions,
  };
  const view = renderWithProviders(
    <ViewerStoreContext.Provider value={store}>
      <ViewerServicesContext.Provider value={services}>
        <CalibrateDialog sheet={sheet} />
      </ViewerServicesContext.Provider>
    </ViewerStoreContext.Provider>,
  );
  return { ...view, applyScale, store };
}

const eighth = makeSheet({
  id: 'sheet',
  scale: {
    pts_per_ft: 9,
    text: '1/8" = 1\'-0"',
    source: 'text',
    nts: false,
    confidence: 0.95,
    warning: null,
  },
});

describe('calibrationCheck', () => {
  it('warns when far from the current scale, notes a half-size print, else says nothing', () => {
    expect(calibrationCheck(54, 9)?.kind).toBe('far');
    expect(calibrationCheck(54, 9)?.text).toMatch(/6× the current scale/);
    expect(calibrationCheck(1.5, 9)?.kind).toBe('far');
    expect(calibrationCheck(1.5, 9)?.text).toMatch(/6× smaller/);
    expect(calibrationCheck(10, 9)).toBeNull(); // within 15%
    expect(calibrationCheck(18, 9)?.kind).toBe('half-size');
    expect(calibrationCheck(4.5, 9)?.kind).toBe('half-size');
    expect(calibrationCheck(4.5, 9)?.text).toMatch(/half-size print/);
    expect(calibrationCheck(54, null)).toBeNull();
  });
});

describe('CalibrateDialog', () => {
  it('compares with the current scale and warns about a 6x scale without blocking', async () => {
    const { user, applyScale } = renderDialog(eighth);
    const dialog = await screen.findByRole('dialog', { name: 'Calibrate scale' });
    const input = within(dialog).getByLabelText('Real distance');
    expect(dialog).toHaveTextContent(/20'-0" at the current scale/);

    // 20 ft at 1/8": what the drawing says. No warning.
    await user.type(input, '20');
    expect(dialog).toHaveTextContent(
      /New scale: 1\/8" = 1'-0"\. At the current scale this line measures 20'-0"\./,
    );
    expect(within(dialog).queryByText(/× the current scale/)).toBeNull();

    // 3'-4": six times the printed scale. A warning, and the action still works.
    await user.clear(input);
    await user.type(input, `3'-4"`);
    expect(
      await within(dialog).findByText(/6× the current scale \(1\/8" = 1'-0"\)/),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Check that 3'-4" is the dimension for the line you drew/),
    ).toBeInTheDocument();
    const set = within(dialog).getByRole('button', { name: 'Set scale anyway' });
    expect(set).toBeEnabled();

    // 10 ft: twice the current scale, a half-size print: a calm note, the usual label.
    await user.clear(input);
    await user.type(input, '10');
    expect(within(dialog).getByText(/half-size print/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Set scale' })).toBeEnabled();

    await user.click(within(dialog).getByRole('button', { name: 'Set scale' }));
    await waitFor(() => expect(applyScale).toHaveBeenCalledTimes(1));
    expect(applyScale.mock.calls[0]![1]).toMatchObject({
      p1: LINE[0],
      p2: LINE[1],
      distance_ft: 10,
    });
    expect(applyScale.mock.calls[0]![2]).toMatchObject({ title: 'Scale set to 1/4" = 1\'-0"' });
  });
});
