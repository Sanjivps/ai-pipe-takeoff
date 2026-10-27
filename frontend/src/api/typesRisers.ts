/**
 * Vertical pipe and couplings: mirror of `backend/app/schemas_risers.py`.
 *
 * - A riser mark is a fitting of type `riser` (`FittingOut.riser`): a pipe turning up or
 *   down through a floor on a plan. Vertical pipe is measured per riser, floor to floor,
 *   from the level elevations printed on the drawings (`SheetOut.levels`) or entered in the
 *   project settings (`ProjectSettings.levels`, `typical_floor_height_ft`).
 * - In-line components (valves, unions, strainers, P/T ports) are fittings of the component
 *   types; `FittingOut.tag` is their plan tag ('BV-1').
 * - Couplings are computed per material rule and shown with their basis (`TakeoffLine.basis`).
 */

export type RiserDirection = 'up' | 'down' | 'both';

/** A riser mark's facts (fittings of type `riser`). */
export interface RiserInfo {
  /** As written: '4"S UP', '3"V UP TO ROOF (VTR)'. */
  note?: string | null;
  direction?: RiserDirection | null;
  /**
   * `turn`: the plan pipe turns vertical here; `pass`: the riser only passes this level; `drop`:
   * one vertical piece of a single-storey isometric riser diagram (or of a DOWN WALL note).
   */
  kind?: 'turn' | 'pass' | 'drop';
  /** Level of the plan the mark is on, e.g. "LEVEL 1". */
  level?: string | null;
  /** Goes up to / through the roof (UP TO ROOF, VTR). */
  roof?: boolean;
  material?: string | null;
  /** Estimator overrides: lowest / highest level, or the vertical length outright. */
  bottom_level?: string | null;
  top_level?: string | null;
  length_ft?: number | null;
  /**
   * `drop` only: what the piece runs between, read off the drawing (heights come from the
   * settings, AFF notes and the rough-in table): 'overhead', 'roof', 'floor', 'below_slab',
   * 'fixture:<type>:<supply|drain|receptor>[:<tag>]', 'aff:<feet>[:<tag>]', 'end'.
   */
  top?: string | null;
  bottom?: string | null;
  top_tag?: string | null;
  bottom_tag?: string | null;
  /** The piece ends in a vent through the roof of this size (inches). */
  vtr?: number | null;
  /**
   * `drop` only: where the piece is drawn on a riser diagram (top and bottom, drawing units).
   * Absent for a drop read from a note on a plan (a keyed note, DOWN WALL).
   */
  span?: number[] | null;
}

/** Rough-in heights of one fixture type (feet AFF); empty keeps the built-in table. */
export interface RoughIn {
  fixture_type: string;
  supply_ft?: number | null;
  drain_ft?: number | null;
  /** As a receptor: where an indirect / condensate drain ends above its rim. */
  rim_ft?: number | null;
}

/** Heights for vertical pipe on a single-storey job (feet AFF); empty values use the defaults. */
export interface VerticalHeights {
  piping_elevation_ft?: number | null;
  roof_deck_ft?: number | null;
  below_slab_ft?: number | null;
  vtr_above_roof_ft?: number | null;
  drop_end_ft?: number | null;
  rough_in?: RoughIn[];
}

/** Mirror of `app.takeoff.vertical_drops.DEFAULTS`: shown as placeholders. */
export const VERTICAL_DEFAULTS = {
  piping_elevation_ft: 10,
  roof_deck_ft: 16,
  below_slab_ft: 2,
  vtr_above_roof_ft: 1,
  drop_end_ft: 2,
} as const;

/**
 * Mirror of `app.takeoff.vertical_drops.ROUGH_IN` (supply, drain; null = none / floor outlet) and
 * `RECEPTOR` (rim: where an indirect or condensate drain ends above a receptor; null = not one).
 */
export const ROUGH_IN_DEFAULTS: {
  fixture_type: string;
  name: string;
  supply: number | null;
  drain: number | null;
  rim: number | null;
}[] = [
  { fixture_type: 'water_closet', name: 'Water closet', supply: 1.0, drain: null, rim: null },
  { fixture_type: 'urinal', name: 'Urinal', supply: 3.75, drain: 1.75, rim: null },
  { fixture_type: 'lavatory', name: 'Lavatory', supply: 1.75, drain: 1.5, rim: null },
  { fixture_type: 'sink', name: 'Sink', supply: 1.75, drain: 1.5, rim: 2.75 },
  { fixture_type: 'mop_sink', name: 'Mop / janitor sink', supply: 3.0, drain: null, rim: 1.0 },
  { fixture_type: 'floor_sink', name: 'Floor sink', supply: null, drain: null, rim: 0 },
  { fixture_type: 'floor_drain', name: 'Floor drain', supply: null, drain: null, rim: 0 },
  {
    fixture_type: 'drinking_fountain',
    name: 'Drinking fountain / EWC',
    supply: 2.5,
    drain: 1.5,
    rim: null,
  },
  { fixture_type: 'shower', name: 'Shower', supply: 4.0, drain: null, rim: null },
  { fixture_type: 'bathtub', name: 'Bathtub', supply: 2.5, drain: null, rim: null },
  { fixture_type: 'water_heater', name: 'Water heater', supply: 5.0, drain: null, rim: null },
  { fixture_type: 'expansion_tank', name: 'Expansion tank', supply: 5.0, drain: null, rim: null },
  {
    fixture_type: 'mixing_valve',
    name: 'Mixing valve (TMV)',
    supply: 1.75,
    drain: null,
    rim: null,
  },
  { fixture_type: 'trap_primer', name: 'Trap primer', supply: 1.5, drain: null, rim: null },
  { fixture_type: 'pump', name: 'Pump', supply: 5.0, drain: null, rim: null },
  {
    fixture_type: 'hose_bibb',
    name: 'Hose bibb / wall hydrant',
    supply: 2.0,
    drain: null,
    rim: null,
  },
  {
    fixture_type: 'backflow_preventer',
    name: 'Backflow preventer',
    supply: 4.0,
    drain: null,
    rim: null,
  },
];

/** A floor level and its elevation (feet; only differences matter). */
export interface LevelOut {
  name: string;
  elevation_ft: number;
  text?: string | null;
  source?: 'drawing' | 'settings' | 'typical';
  sheet?: string | null;
}

/** A floor elevation entered by the estimator (wins over the drawings). */
export interface LevelSetting {
  name: string;
  elevation_ft: number;
}

/** How many couplings a material needs (first rule whose words appear in the material wins). */
export interface CouplingRule {
  name: string;
  /** Words looked for in the pipe's material, e.g. ["NO-HUB", "CAST IRON"]. */
  match: string[];
  /** null = the material rule's stick length. */
  stick_length_ft?: number | null;
  per_stick?: boolean;
  per_fitting_end?: boolean;
  enabled?: boolean;
}

/** Hanger spacing for a material (first rule whose words appear in the material and whose size range holds the pipe wins). */
export interface HangerRule {
  name: string;
  /** Words looked for in the pipe's material; empty = every material. */
  match: string[];
  min_size_in?: number;
  max_size_in?: number;
  /** One hanger per this many feet (rounded up, no waste). */
  spacing_ft: number;
  enabled?: boolean;
}

/** One riser measured floor to floor (`GET /projects/{pid}/risers`). */
export interface RiserRunOut {
  key: string;
  tag: string | null;
  system: string;
  size_in: number | null;
  size_label: string | null;
  existing: boolean;
  material: string | null;
  bottom_level: string | null;
  top_level: string | null;
  bottom_elevation_ft: number | null;
  top_elevation_ft: number | null;
  /** null = cannot be measured yet (see `problem`). */
  vertical_ft: number | null;
  basis: string;
  problem: string | null;
  /** The riser fittings (one per plan it is shown on). */
  mark_ids: string[];
  sheets: string[];
  levels: string[];
  counted: boolean;
}

export interface RiserReport {
  levels: LevelOut[];
  runs: RiserRunOut[];
  warnings: string[];
  /** Counted floor-to-floor risers only. */
  total_vertical_ft: number;
  /** Single-storey job: vertical pipe read from the riser diagrams (also in the takeoff). */
  diagram_vertical_ft?: number;
  diagram_pieces?: number;
  diagram_heights_assumed?: boolean;
}

/** Default coupling rules (mirror of `default_coupling_rules()`), shown when a project has none. */
export const DEFAULT_COUPLING_RULES: CouplingRule[] = [
  {
    // gasket joints in the hubs, priced with the pipe and fittings: no couplings
    name: 'Hub-and-spigot cast iron (gasket joints)',
    match: ['HUB & SPIGOT', 'HUB AND SPIGOT', 'HUB-AND-SPIGOT', 'CI_HUB'],
    stick_length_ft: null,
    per_stick: false,
    per_fitting_end: false,
    enabled: true,
  },
  {
    name: 'No-hub cast iron',
    match: ['NO-HUB', 'NO HUB', 'NOHUB', 'CISPI', 'CAST IRON', 'CI_NOHUB'],
    stick_length_ft: 10,
    per_stick: true,
    per_fitting_end: true,
    enabled: true,
  },
  {
    name: 'Copper',
    match: ['COPPER', 'CU_', 'TYPE L', 'TYPE K', 'TYPE M', 'ACR'],
    stick_length_ft: null,
    per_stick: true,
    per_fitting_end: false,
    enabled: true,
  },
  {
    name: 'Steel',
    match: ['STEEL', 'STL'],
    stick_length_ft: null,
    per_stick: true,
    per_fitting_end: false,
    enabled: true,
  },
  {
    name: 'Plastic (PVC / CPVC / ABS)',
    match: ['PVC', 'CPVC', 'ABS'],
    stick_length_ft: null,
    per_stick: true,
    per_fitting_end: false,
    enabled: true,
  },
];

const COPPER_WORDS = ['COPPER', 'CU_', 'TYPE L', 'TYPE K', 'TYPE M', 'ACR'];

/**
 * Default hanger spacing (mirror of `catalog.default_hanger_rules()`): the International
 * Plumbing Code's maximum horizontal spacing (Table 308.5), shown when a project has none.
 */
export const DEFAULT_HANGER_RULES: HangerRule[] = [
  { name: 'Cast iron', match: ['CAST IRON', 'CISPI', 'NO-HUB', 'CI_'], spacing_ft: 10 },
  { name: 'Copper, 1-1/4" and smaller', match: COPPER_WORDS, max_size_in: 1.25, spacing_ft: 6 },
  { name: 'Copper, 1-1/2" and larger', match: COPPER_WORDS, min_size_in: 1.25, spacing_ft: 10 },
  { name: 'CPVC, 1" and smaller', match: ['CPVC'], max_size_in: 1, spacing_ft: 3 },
  { name: 'CPVC, 1-1/4" and larger', match: ['CPVC'], min_size_in: 1, spacing_ft: 4 },
  { name: 'PVC and ABS', match: ['PVC', 'ABS'], spacing_ft: 4 },
  { name: 'Steel', match: ['STEEL', 'STL', 'GALV'], spacing_ft: 12 },
  { name: 'PEX', match: ['PEX'], spacing_ft: 2.67 },
  {
    name: 'Polypropylene, 1" and smaller',
    match: ['POLYPROPYLENE', 'PP-R'],
    max_size_in: 1,
    spacing_ft: 2.67,
  },
  {
    name: 'Polypropylene, 1-1/4" and larger',
    match: ['POLYPROPYLENE', 'PP-R'],
    min_size_in: 1,
    spacing_ft: 4,
  },
].map((r) => ({ min_size_in: 0, max_size_in: 99, enabled: true, ...r }));

/** Fitting types that are in-line components (mirror of `app.systems.COMPONENT_TYPES`). */
export const COMPONENT_TYPES: readonly string[] = [
  'valve',
  'gate_valve',
  'ball_valve',
  'check_valve',
  'balancing_valve',
  'butterfly_valve',
  'union',
  'strainer',
  'pt_port',
];

export const RISER_TYPE = 'riser';
