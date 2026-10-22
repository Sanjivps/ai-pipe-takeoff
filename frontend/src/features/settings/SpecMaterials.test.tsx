import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { SpecMaterialRuleOut, SpecMaterialRulesOut } from '@/features/specs/types';
import { sizeRangeText, sourceText } from '@/features/specs/format';
import { mockProjectServer, PROJECT_ID } from '@/features/projects/testServer';
import { renderRoute } from '@/test/utils';

const canEdit = vi.hoisted(() => ({ value: true }));
vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCanEdit: () => canEdit.value,
}));

const URL = `/projects/${PROJECT_ID}/settings`;

function rule(overrides: Partial<SpecMaterialRuleOut> = {}): SpecMaterialRuleOut {
  return {
    key: '22 13 16|2.1|SAN|above_grade|0-99',
    system: 'SAN',
    location: 'above_grade',
    min_size_in: 0,
    max_size_in: 99,
    material: 'Cast Iron No-Hub (CISPI 301)',
    material_code: 'CI_NOHUB',
    stick_length_ft: 10,
    enabled: true,
    edited: false,
    derived_material: 'Cast Iron No-Hub (CISPI 301)',
    derived_stick_length_ft: 10,
    source: {
      sheet_id: 's1',
      sheet_number: 'P3.0',
      section: '22 13 16',
      section_title: 'SANITARY WASTE AND VENT PIPING',
      paragraph: '2.1',
      text: '2.1 ABOVE GRADE SOIL, WASTE AND VENT: SERVICE WEIGHT CAST IRON ... NO-HUB.',
      bbox: null,
      read_by: 'parser',
    },
    ...overrides,
  };
}

function setup(
  rules: SpecMaterialRuleOut[] = [rule()],
  unstructured: string[] = [],
  sections: SpecMaterialRulesOut['sections'] = [],
) {
  const state: SpecMaterialRulesOut = { rules, sections, unstructured };
  return mockProjectServer(
    {},
    {
      'GET /api/projects/:pid/material-rules': () => state,
      'PATCH /api/projects/:pid/material-rules/:key': ({ params, body }) => {
        const key = decodeURIComponent(params.key!);
        state.rules = state.rules.map((r) =>
          r.key === key ? { ...r, ...(body as object), edited: true } : r,
        );
        return state.rules.find((r) => r.key === key);
      },
      'DELETE /api/projects/:pid/material-rules/:key': ({ params }) => {
        const key = decodeURIComponent(params.key!);
        state.rules = state.rules.map((r) => (r.key === key ? rule({ key, edited: false }) : r));
        return state.rules.find((r) => r.key === key);
      },
    },
  );
}

describe('Materials from specifications', () => {
  it('formats sizes and sources', () => {
    expect(sizeRangeText(0, 99)).toBe('All sizes');
    expect(sizeRangeText(0, 2)).toBe('2" and smaller');
    expect(sizeRangeText(2.5, 99)).toBe('2-1/2" and larger');
    expect(sourceText(rule())).toBe('P3.0 · 22 13 16 ¶2.1');
  });

  it('lists each rule with its source and saves an edited material right away', async () => {
    canEdit.value = true;
    const { api } = setup();
    const { user } = renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Materials from specifications' });
    // The source reads as words, named after its rule ("¶" and "·" are not read aloud).
    const source = await within(section).findByRole('button', {
      name: 'Source for the Sanitary / Waste, above grade rule: sheet P3.0, section 22 13 16, paragraph 2.1',
    });
    expect(source).toHaveTextContent('P3.0 · 22 13 16 ¶2.1');
    // The section title is display-cased; the spec's own capitals stay in the tooltip.
    expect(within(section).getByText('Sanitary Waste and Vent Piping')).toHaveAttribute(
      'title',
      'SANITARY WASTE AND VENT PIPING',
    );
    expect(within(section).getByText('Above grade')).toBeInTheDocument();
    const input = within(section).getByRole('textbox', {
      name: 'Sanitary / Waste, above grade material',
    });
    await user.clear(input);
    await user.type(input, 'Cast Iron Hub & Spigot{Enter}');
    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({
        material: 'Cast Iron Hub & Spigot',
      }),
    );
    expect(
      api.calls
        .find((c) => c.method === 'PATCH')
        ?.path.endsWith(encodeURIComponent('22 13 16|2.1|SAN|above_grade|0-99')),
    ).toBe(true);
    expect(
      await within(section).findByText('Specification: Cast Iron No-Hub (CISPI 301)'),
    ).toBeInTheDocument();
    // the settings form itself is not dirty: rule edits are saved on their own
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument();

    await user.click(
      within(section).getByRole('button', {
        name: 'Reset the Sanitary / Waste, above grade rule to the specification',
      }),
    );
    await waitFor(() => expect(api.calls.some((c) => c.method === 'DELETE')).toBe(true));
  });

  it('turns a rule off', async () => {
    canEdit.value = true;
    const { api } = setup();
    const { user } = renderRoute(URL);
    const toggle = await screen.findByRole('switch', {
      name: 'Use the Sanitary / Waste, above grade rule',
    });
    await user.click(toggle);
    await waitFor(() =>
      expect(api.calls.find((c) => c.method === 'PATCH')?.body).toEqual({ enabled: false }),
    );
  });

  it('is read-only for view-only accounts and explains an empty project', async () => {
    canEdit.value = false;
    setup([], ['22 10 00']);
    renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Materials from specifications' });
    expect(await within(section).findByText('No specification rules')).toBeInTheDocument();
    expect(within(section).getByText(/Section 22 10 00 names pipe materials/)).toBeInTheDocument();
    canEdit.value = true;
  });

  it('counts the sections read in the singular too', async () => {
    canEdit.value = true;
    setup([], [], [{} as SpecMaterialRulesOut['sections'][number]]);
    renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Materials from specifications' });
    expect(
      await within(section).findByText(
        '1 specification section was read, but none sets a pipe material by system.',
      ),
    ).toBeInTheDocument();
  });

  it('shows the rule as text for view-only accounts', async () => {
    canEdit.value = false;
    setup();
    renderRoute(URL);
    const section = await screen.findByRole('region', { name: 'Materials from specifications' });
    expect(await within(section).findByText('Cast Iron No-Hub (CISPI 301)')).toBeInTheDocument();
    expect(within(section).queryByRole('textbox')).toBeNull();
    canEdit.value = true;
  });
});
