/**
 * Fixture and fitting vocabularies with offline fallbacks (mirrors `backend/app/systems.py`).
 * `/api/meta` is the source of truth; these keep the tools usable before it loads.
 */
import type { FittingTypeMeta, FixtureTypeMeta } from '@/api/types';
import type { Vocabulary } from '@/lib/systems';

export const FALLBACK_FIXTURE_TYPES: readonly FixtureTypeMeta[] = [
  {
    code: 'water_closet',
    name: 'Water closet',
    tags: ['WC', 'W.C.', 'TOILET'],
    systems: ['SAN', 'VENT', 'CW'],
  },
  { code: 'urinal', name: 'Urinal', tags: ['UR', 'U'], systems: ['SAN', 'VENT', 'CW'] },
  {
    code: 'lavatory',
    name: 'Lavatory',
    tags: ['LV', 'LAV', 'L'],
    systems: ['SAN', 'VENT', 'CW', 'HW'],
  },
  {
    code: 'sink',
    name: 'Sink',
    tags: ['S', 'SK', 'SINK', 'KS', 'BS', 'HS'],
    systems: ['SAN', 'VENT', 'CW', 'HW'],
  },
  {
    code: 'mop_sink',
    name: 'Mop / janitor sink',
    tags: ['MS', 'JS', 'MSB', 'SS'],
    systems: ['SAN', 'VENT', 'CW', 'HW'],
  },
  { code: 'floor_drain', name: 'Floor drain', tags: ['FD'], systems: ['SAN', 'VENT'] },
  { code: 'floor_sink', name: 'Floor sink', tags: ['FS'], systems: ['SAN', 'VENT'] },
  {
    code: 'cleanout',
    name: 'Cleanout',
    tags: ['CO', 'FCO', 'WCO', 'GCO', 'COTG', 'ECO', 'CODB'],
    systems: ['SAN'],
  },
  {
    code: 'drinking_fountain',
    name: 'Drinking fountain / EWC',
    tags: ['EWC', 'DF', 'BF'],
    systems: ['SAN', 'VENT', 'CW'],
  },
  { code: 'shower', name: 'Shower', tags: ['SH', 'SHR'], systems: ['SAN', 'VENT', 'CW', 'HW'] },
  { code: 'bathtub', name: 'Bathtub', tags: ['BT', 'TUB'], systems: ['SAN', 'VENT', 'CW', 'HW'] },
  {
    code: 'water_heater',
    name: 'Water heater',
    tags: ['WH', 'EWH', 'GWH'],
    systems: ['CW', 'HW', 'GAS'],
  },
  { code: 'expansion_tank', name: 'Expansion tank', tags: ['ET', 'EXT'], systems: ['CW'] },
  {
    code: 'hose_bibb',
    name: 'Hose bibb / wall hydrant',
    tags: ['HB', 'WHY', 'WH-H', 'NFWH'],
    systems: ['CW'],
  },
  { code: 'roof_drain', name: 'Roof drain', tags: ['RD', 'OD', 'ORD'], systems: ['STORM'] },
  { code: 'trap_primer', name: 'Trap primer', tags: ['TP', 'TPV'], systems: ['CW'] },
  { code: 'arrester', name: 'Water hammer arrester', tags: [], systems: ['CW', 'HW'] },
  {
    code: 'backflow_preventer',
    name: 'Backflow preventer',
    tags: ['RP', 'RPZ', 'BFP', 'DCV', 'DCVA', 'RPBP'],
    systems: ['CW'],
  },
  {
    code: 'mixing_valve',
    name: 'Thermostatic mixing valve',
    tags: ['TMV', 'MV'],
    systems: ['CW', 'HW'],
  },
  { code: 'pump', name: 'Pump / circulator', tags: ['RCP', 'CP', 'P', 'HWP'], systems: ['HWR'] },
  { code: 'humidifier', name: 'Humidifier', tags: ['HU', 'HUM'], systems: ['CW'] },
  { code: 'valve', name: 'Valve', tags: ['V', 'BV', 'GV', 'SOV', 'PRV'], systems: [] },
  { code: 'other', name: 'Other', tags: [], systems: [] },
];

export const FALLBACK_FITTING_TYPES: readonly FittingTypeMeta[] = [
  { code: 'elbow_90', name: '90° elbow' },
  { code: 'elbow_45', name: '45° elbow' },
  { code: 'elbow_other', name: 'Elbow (other angle)' },
  { code: 'tee', name: 'Tee' },
  { code: 'wye', name: 'Wye' },
  { code: 'cross', name: 'Cross' },
  { code: 'reducer', name: 'Reducer' },
  { code: 'cap', name: 'Cap / plug' },
  { code: 'coupling', name: 'Coupling' },
  { code: 'valve', name: 'Valve' },
  { code: 'transition', name: 'Transition' },
];

export const fixtureTypesOf = (vocab: Vocabulary): readonly FixtureTypeMeta[] =>
  vocab.fixtureTypes.length > 0 ? vocab.fixtureTypes : FALLBACK_FIXTURE_TYPES;

export const fittingTypesOf = (vocab: Vocabulary): readonly FittingTypeMeta[] =>
  vocab.fittingTypes.length > 0 ? vocab.fittingTypes : FALLBACK_FITTING_TYPES;

/** Name of a fixture type with the fallback list consulted before meta loads. */
export function fixtureName(vocab: Vocabulary, code: string | null | undefined): string {
  if (!code) return '';
  return fixtureTypesOf(vocab).find((f) => f.code === code)?.name ?? vocab.fixtureTypeName(code);
}

export function fittingName(vocab: Vocabulary, code: string | null | undefined): string {
  if (!code) return '';
  return fittingTypesOf(vocab).find((f) => f.code === code)?.name ?? vocab.fittingTypeName(code);
}
