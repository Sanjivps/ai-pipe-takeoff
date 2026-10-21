/**
 * Notes, specifications and drawing-derived material rules (`backend/app/schemas_specs.py`).
 * Geometry is in display-space PDF points.
 */
import type { BBox } from '@/api/types';

export type Location = 'above_grade' | 'below_grade';

export interface NoteItemOut {
  /** "1", "4A", "B"; null for an unnumbered note. */
  number: string | null;
  text: string;
  bbox: BBox;
  /** Indexes into `SheetNotesOut.markers`. */
  markers: number[];
}

export interface NoteBlockOut {
  /** As printed, e.g. "PLUMBING PLAN NOTES:". */
  heading: string;
  kind: 'general' | 'keyed';
  bbox: BBox;
  items: NoteItemOut[];
}

/** A keyed-note number on the drawing. */
export interface NoteMarkerOut {
  number: string;
  /** The enclosing hexagon / circle / diamond. */
  bbox: BBox;
  shape: string;
  block: number;
  item: number;
}

/** A branch whose drawn size differs from the fixture connection schedule (review flag). */
export interface ScheduleFlagOut {
  pipe_id: string;
  fixture_tag: string;
  fixture_type: string;
  system: string;
  schedule_size_in: number;
  drawn_size_in: number | null;
  reason: string;
  fixture_bbox: BBox | null;
  /** The estimator verified or edited the pipe since. */
  resolved: boolean;
}

export interface SpecParagraphOut {
  number: string;
  text: string;
  bbox: BBox | null;
}

export interface SpecSectionOut {
  /** CSI number, e.g. "22 13 16". */
  number: string;
  title: string;
  bbox: BBox | null;
  paragraphs: SpecParagraphOut[];
  sheet_id: string | null;
  sheet_number: string | null;
}

export interface SheetNotesOut {
  sheet_id: string;
  blocks: NoteBlockOut[];
  markers: NoteMarkerOut[];
  specifications: SpecSectionOut[];
  schedule_flags: ScheduleFlagOut[];
  /** False: analyzed before notes were read (re-analyze the sheet to read them). */
  read: boolean;
}

export interface SpecRuleSource {
  sheet_id: string | null;
  sheet_number: string | null;
  section: string;
  section_title: string;
  paragraph: string;
  text: string;
  bbox: BBox | null;
  read_by: 'parser' | 'ai';
}

export interface SpecMaterialRuleOut {
  key: string;
  system: string;
  /** null = any location. */
  location: Location | null;
  min_size_in: number;
  max_size_in: number;
  /** Effective (edited) material name. */
  material: string;
  material_code: string | null;
  stick_length_ft: number;
  enabled: boolean;
  edited: boolean;
  /** As read from the specification. */
  derived_material: string;
  derived_stick_length_ft: number;
  source: SpecRuleSource;
}

export interface SpecMaterialRulesOut {
  rules: SpecMaterialRuleOut[];
  /** Every CSI section found in the project. */
  sections: SpecSectionOut[];
  /** Piping sections whose rules could not be read. */
  unstructured: string[];
}

export interface SpecRuleUpdate {
  material?: string;
  stick_length_ft?: number;
  enabled?: boolean;
}
