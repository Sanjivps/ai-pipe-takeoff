import { describe, expect, it } from 'vitest';

import {
  actorLabel,
  changeRows,
  entityLabel,
  eventSummary,
  smartQuotes,
  eventItemIds,
  groupByDay,
  typeFilter,
  TYPE_FILTERS,
  type NameLookups,
} from './historyModel';
import { makeEvent } from './testData';

const names: NameLookups = {
  systemName: (c) => ({ SAN: 'Sanitary / Waste', VENT: 'Vent' })[c ?? ''] ?? String(c),
  fittingName: (c) => ({ tee: 'Tee', wye: 'Wye' })[c ?? ''] ?? String(c),
  fixtureName: (c) => ({ water_closet: 'Water Closet' })[c ?? ''] ?? String(c),
};

describe('changeRows', () => {
  it('lists the changed fields before → after in estimator terms', () => {
    const rows = changeRows(
      makeEvent({
        before: { size_in: 2, system: 'VENT', status: 'auto', points: [[0, 0]] },
        after: { size_in: 3, system: 'SAN', status: 'edited', points: [[1, 1]] },
      }),
      names,
    );
    expect(rows).toEqual([
      { label: 'Size', before: '2"', after: '3"' },
      { label: 'System', before: 'Vent', after: 'Sanitary / Waste' },
      { label: 'Status', before: 'Detected', after: 'Edited' },
    ]);
  });

  it('leaves out a single change the summary already says', () => {
    const reviewed = makeEvent({
      entity_type: 'sheet',
      summary: 'Marked P1.1 as reviewed',
      before: { reviewed: false },
      after: { reviewed: true },
    });
    expect(changeRows(reviewed, names)).toEqual([]);
    const uploaded = makeEvent({
      entity_type: 'document',
      action: 'create',
      summary: 'Uploaded set_basic.pdf (7 sheets)',
      before: null,
      after: { filename: 'set_basic.pdf' },
    });
    expect(changeRows(uploaded, names)).toEqual([]);
    // Kept: the old value the summary leaves out, and edits of several fields.
    const renamed = makeEvent({
      entity_type: 'sheet',
      summary: 'Renamed P1.1 to Enlarged Plans',
      before: { title: 'Plans' },
      after: { title: 'Enlarged Plans' },
    });
    expect(changeRows(renamed, names)).toEqual([
      { label: 'Title', before: 'Plans', after: 'Enlarged Plans' },
    ]);
    const both = makeEvent({
      entity_type: 'sheet',
      summary: 'Marked P1.1 as reviewed',
      before: { reviewed: false, included: false },
      after: { reviewed: true, included: true },
    });
    expect(changeRows(both, names)).toHaveLength(2);
  });

  it('describes fitting and fixture types with their names', () => {
    const fitting = makeEvent({
      entity_type: 'fitting',
      before: { type: 'tee' },
      after: { type: 'wye' },
    });
    expect(changeRows(fitting, names)).toEqual([{ label: 'Type', before: 'Tee', after: 'Wye' }]);
    const fixture = makeEvent({
      entity_type: 'fixture',
      before: { tag: 'WC' },
      after: { tag: 'WC-1' },
    });
    expect(changeRows(fixture, names)).toEqual([{ label: 'Tag', before: 'WC', after: 'WC-1' }]);
  });

  it('shows one item of a bulk edit, and nothing for the bulk event itself', () => {
    const bulk = makeEvent({
      action: 'bulk',
      entity_id: null,
      item_ids: ['a', 'b'],
      item_count: 2,
      before: { a: { system: 'VENT', size_in: 2 }, b: { system: 'SAN' } },
      after: { system: 'SAN', size_in: 3 },
    });
    expect(changeRows(bulk, names)).toEqual([]);
    expect(changeRows(bulk, names, 'a')).toEqual([
      { label: 'System', before: 'Vent', after: 'Sanitary / Waste' },
      { label: 'Size', before: '2"', after: '3"' },
    ]);
  });

  it('keeps creation and deletion snapshots short', () => {
    const created = makeEvent({
      action: 'create',
      before: null,
      after: { system: 'SAN', size_in: 4, status: 'edited', length_ft: 12.5, existing: false },
    });
    const rows = changeRows(created, names);
    expect(rows.map((r) => r.label)).toEqual(['System', 'Size', 'Length', 'Work']);
    expect(rows.every((r) => r.before === null)).toBe(true);
    const deleted = makeEvent({ action: 'delete', before: { system: 'SAN' }, after: null });
    expect(changeRows(deleted, names)).toEqual([
      { label: 'System', before: 'Sanitary / Waste', after: null },
    ]);
  });

  it('formats sheet, scale and settings changes', () => {
    expect(
      changeRows(
        makeEvent({
          entity_type: 'sheet',
          before: { included: true, reviewed: false },
          after: { included: false, reviewed: true },
        }),
        names,
      ),
    ).toEqual([
      { label: 'Takeoff', before: 'Included', after: 'Excluded' },
      { label: 'Review', before: 'Not reviewed', after: 'Reviewed' },
    ]);
    expect(
      changeRows(
        makeEvent({
          entity_type: 'scale',
          action: 'scale',
          before: { scale: '1/4" = 1\'-0"', pts_per_ft: 18, source: 'text' },
          after: { scale: '1/8" = 1\'-0"', pts_per_ft: 9, source: 'calibrated' },
        }),
        names,
      ),
    ).toEqual([{ label: 'Scale', before: '1/4" = 1\'-0"', after: '1/8" = 1\'-0"' }]);
    expect(
      changeRows(
        makeEvent({
          entity_type: 'settings',
          before: { waste_factor_pct: 10, hanger_spacing_ft: 8 },
          after: { waste_factor_pct: 15, hanger_spacing_ft: 0 },
        }),
        names,
      ),
    ).toEqual([
      { label: 'Waste factor', before: '10%', after: '15%' },
      { label: 'Hanger spacing', before: '8 ft', after: 'Off' },
    ]);
  });
});

describe('groupByDay', () => {
  it('groups newest-first events into Today, Yesterday and dated days', () => {
    const now = new Date(2026, 9, 21, 18, 0);
    const at = (d: number, h: number) => new Date(2026, 9, d, h, 0).toISOString();
    const groups = groupByDay(
      [
        makeEvent({ created_at: at(21, 12) }),
        makeEvent({ created_at: at(21, 9) }),
        makeEvent({ created_at: at(20, 16) }),
        makeEvent({ created_at: at(17, 10) }),
      ],
      now,
    );
    expect(groups.map((g) => [g.label, g.events.length])).toEqual([
      ['Today', 2],
      ['Yesterday', 1],
      ['Sat, Oct 17', 1],
    ]);
  });
});

describe('eventItemIds', () => {
  it('links what is still on the drawing', () => {
    expect(eventItemIds(makeEvent())).toEqual(['pipe-1']);
    expect(eventItemIds(makeEvent({ item_ids: ['a', 'b'], item_count: 2 }))).toEqual(['a', 'b']);
    expect(eventItemIds(makeEvent({ action: 'delete' }))).toEqual([]);
    expect(eventItemIds(makeEvent({ entity_type: 'sheet', entity_id: 's1' }))).toEqual([]);
    expect(eventItemIds(makeEvent({ sheet_id: null }))).toEqual([]);
  });
});

describe('typeFilter', () => {
  it('maps filter values to entity types', () => {
    expect(typeFilter('sheet').types).toBe('sheet,scale');
    expect(typeFilter('nonsense')).toBe(TYPE_FILTERS[0]);
    expect(typeFilter(null).types).toBeNull();
  });
});

describe('approval entries', () => {
  it('show the approved totals and the note', () => {
    const names: NameLookups = {
      systemName: String,
      fittingName: String,
      fixtureName: String,
    };
    const rows = changeRows(
      makeEvent({
        entity_type: 'approval',
        action: 'approve',
        before: null,
        after: {
          takeoff_hash: 'abc',
          note: 'Bid set rev B',
          pipe_ft: 527.7,
          fittings: 66,
          fixtures: 19,
          lines: 75,
          open_issues: ['x'],
        },
      }),
      names,
    );
    expect(rows).toEqual([
      { label: 'Note', before: null, after: 'Bid set rev B' },
      { label: 'Pipe', before: null, after: '527.7 LF' },
      { label: 'Fittings', before: null, after: '66' },
      { label: 'Fixtures', before: null, after: '19' },
    ]);
  });
});

describe('template, manual takeoff and account entries', () => {
  it('files manual takeoffs with the files and names the new kinds', () => {
    expect(typeFilter('document').types).toBe('document,benchmark');
    expect(entityLabel('benchmark')).toBe('Manual takeoff');
    expect(entityLabel('user')).toBe('Account');
  });

  it('shows readable before → after values', () => {
    const template = makeEvent({
      entity_type: 'settings',
      action: 'update',
      sheet_id: null,
      before: { header_row: 7, add_items_sheet: true },
      after: { header_row: 8, add_items_sheet: false },
    });
    expect(changeRows(template, names)).toEqual([
      { label: 'Header row', before: '7', after: '8' },
      { label: 'Items tab', before: 'Added', after: 'Left out' },
    ]);
    const account = makeEvent({
      project_id: null,
      sheet_id: null,
      entity_type: 'user',
      action: 'update',
      before: { role: 'viewer' },
      after: { role: 'estimator', password_reset: true },
    });
    expect(changeRows(account, names)).toEqual([
      { label: 'Role', before: 'View only', after: 'Estimator' },
      { label: 'Password', before: null, after: 'Reset' },
    ]);
  });
});

describe('wording', () => {
  it('uses typographic quotes but keeps inch and foot marks', () => {
    expect(smartQuotes('Created the project "Harbor Point"')).toBe(
      'Created the project “Harbor Point”',
    );
    expect(smartQuotes("Changed Dana's role")).toBe('Changed Dana’s role');
    expect(smartQuotes('Changed 2" Vent pipe to 3"')).toBe('Changed 2" Vent pipe to 3"');
    expect(smartQuotes(`Moved 4" x 2" tee 12'-8" east`)).toBe(`Moved 4" x 2" tee 12'-8" east`);
    expect(smartQuotes(`Renamed "Riser 2" to "Riser 3"`)).toBe('Renamed “Riser 2” to “Riser 3”');
    expect(smartQuotes("Tagged 'WC-1'")).toBe('Tagged ‘WC-1’');
    expect(eventSummary(makeEvent({ summary: 'Renamed "A" to "B"' }))).toBe('Renamed “A” to “B”');
  });

  it('names changes made before sign-in was on in plain words', () => {
    expect(actorLabel({ actor_id: null, actor_name: 'Unknown user' })).toBe(
      'Someone (before sign-in)',
    );
    expect(actorLabel({ actor_id: null, actor_name: 'System' })).toBe('System');
    expect(actorLabel({ actor_id: 'u1', actor_name: 'Dana Estimator' })).toBe('Dana Estimator');
  });

  it('names each changed vertical-pipe height, rough-in row, level and coupling setting', () => {
    const event = makeEvent({
      entity_type: 'settings',
      before: {
        waste_factor_pct: 10,
        vertical_heights: { piping_elevation_ft: null, roof_deck_ft: 16, rough_in: [] },
        couplings: true,
        levels: [],
      },
      after: {
        waste_factor_pct: 15,
        vertical_heights: {
          piping_elevation_ft: 12,
          roof_deck_ft: 16,
          rough_in: [{ fixture_type: 'mop_sink', rim_ft: 1.5 }],
        },
        couplings: false,
        levels: [{ name: 'LEVEL 2', elevation_ft: 14 }],
      },
    });
    const rows = changeRows(event, names);
    expect(rows).toEqual(
      expect.arrayContaining([
        { label: 'Waste factor', before: '10%', after: '15%' },
        { label: 'Overhead piping', before: 'Default (10 ft)', after: '12 ft' },
        { label: 'Couplings', before: 'Counted', after: 'Not counted' },
        { label: 'Floor elevations', before: 'From the drawings', after: 'LEVEL 2 14 ft' },
      ]),
    );
    expect(rows.find((r) => r.label.startsWith('Rough-in'))).toMatchObject({
      before: null,
      after: 'rim 1.5 ft',
    });
    expect(rows.some((r) => r.label === 'Roof deck')).toBe(false);
  });

  it('lists the riser facts an edit changed', () => {
    const event = makeEvent({
      entity_type: 'fitting',
      before: { status: 'auto', riser: { kind: 'drop', top: 'overhead', length_ft: null } },
      after: { status: 'edited', riser: { kind: 'drop', top: 'overhead', length_ft: 9 } },
    });
    expect(changeRows(event, names)).toEqual(
      expect.arrayContaining([
        { label: 'Vertical length', before: 'From the job’s heights', after: '9 ft' },
      ]),
    );
    expect(changeRows(event, names).some((r) => r.label === 'Direction')).toBe(false);
  });

  it('describes existing work and AI assist in the glossary’s words', () => {
    const item = makeEvent({ before: { existing: false }, after: { existing: true } });
    expect(changeRows(item, names)).toEqual([{ label: 'Work', before: 'New', after: 'Existing' }]);
    const settings = makeEvent({
      entity_type: 'settings',
      before: { use_llm: false },
      after: { use_llm: true },
    });
    expect(changeRows(settings, names)).toEqual([
      { label: 'AI assist', before: 'Off', after: 'On' },
    ]);
  });
});
