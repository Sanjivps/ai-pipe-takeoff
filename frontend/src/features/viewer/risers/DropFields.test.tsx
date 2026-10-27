/**
 * The vertical-pipe section of a drop says where the piece was read: a riser diagram, or a
 * note on a plan (a keyed note or DOWN WALL note has no span on a diagram).
 */
import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { makeFitting } from '@/test/fixtures';
import { renderWithProviders } from '@/test/utils';

import { ViewerServicesContext, type ViewerServices } from '../state/context';
import { createStore, initialViewerState, ViewerStoreContext } from '../state/store';
import type { Editor } from '../state/useEditor';
import type { ViewerActions } from '../state/useViewerActions';
import { ViewportController } from '../state/viewportController';
import { DropFields } from './DropFields';

function renderDrop(span: number[] | null) {
  const store = createStore(initialViewerState());
  const services: ViewerServices = {
    sheetId: 'sheet',
    projectId: 'proj',
    store,
    controller: new ViewportController(),
    editor: {} as Editor,
    actions: {} as ViewerActions,
    readOnly: true,
  };
  const fitting = makeFitting({
    type: 'riser',
    riser: { kind: 'drop', top: 'overhead', bottom: 'fixture:mop_sink:receptor:MS', span },
  });
  return renderWithProviders(
    <ViewerStoreContext.Provider value={store}>
      <ViewerServicesContext.Provider value={services}>
        <DropFields fitting={fitting} />
      </ViewerServicesContext.Provider>
    </ViewerStoreContext.Provider>,
  );
}

describe('DropFields', () => {
  it('says a drop drawn on a riser diagram was read there', () => {
    renderDrop([10, 50]);
    expect(screen.getByText(/Read on a not-to-scale riser diagram/)).toBeInTheDocument();
  });

  it('says a drop from a keyed note was read from a note on the plan', () => {
    renderDrop(null);
    expect(screen.getByText(/Read from a note on the plan/)).toBeInTheDocument();
    expect(screen.queryByText(/riser diagram/)).not.toBeInTheDocument();
  });
});
