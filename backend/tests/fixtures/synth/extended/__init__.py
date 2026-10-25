"""Extended synthetic set: risers, valves / in-line components, couplings, materials,
notes, enlarged-plan callouts and a schedule mismatch - with exact ground truth.

A two-level building (84' x 52', LEVEL 1 FF EL 0'-0", LEVEL 2 FF EL 14'-0", ROOF EL
28'-0") on seven 34x22 sheets (ANSI D)::

    P0.1  PLUMBING SYMBOLS LEGEND           legend   line types, valve / specialty symbols, abbreviations
    P1.0  PLUMBING PLAN - LEVEL 1           plan     1/4" = 1'-0"; restroom core only as a reference callout
    P1.1  PLUMBING ENLARGED RESTROOM PLANS  enlarged two views at 1/2" = 1'-0" (1 = LEVEL 1, 2 = LEVEL 2)
    P1.2  PLUMBING PLAN - LEVEL 2           plan     1/4" = 1'-0"; restroom core only as a reference callout
    P2.0  PLUMBING SCHEDULES                schedule fixture connection schedule + valve / specialty schedule
    P2.1  PLUMBING RISER DIAGRAMS           riser    NTS elevation diagram with floor lines and elevations
    P3.0  PLUMBING SPECIFICATIONS           specs    CSI sections 22 05 00 ... 23 11 23

Variants (registered in ``tests.fixtures.synth.VARIANTS``)::

    set_extended           full size (34x22), vector, distinct pens
    set_extended_outlined  printed half size on 11x17, every glyph a filled outline, no text layer
    set_extended_raster    printed half size on 11x17, flattened to ~200 dpi grayscale JPEG pages

Generate with ``backend/.venv/bin/python backend/scripts/generate_samples.py set_extended``.
All truth is in DISPLAY space (PDF points, y down) like the base package; every base
field and rule (pipes, fittings, fixtures, labels, crossings, aggregates, fitting
conventions) applies unchanged. What follows are the ADDITIONS.

Conventions
-----------
* **Levels.** ``views[].level`` is ``"LEVEL 1"`` / ``"LEVEL 2"`` for plan views (``null``
  for the riser diagram); every pipe / fitting / fixture repeats its view's ``level``.
* **Sizes are drawn.** The truth states no size the drawing hides: where a pipe changes
  size end to end (reducer, reducing elbow: the restroom CW / HW headers after their
  1 1/4" / 3/4" mains, the LEVEL 1 vent header growing from 2" to 3" toward VS-1) both
  sides carry a size label, and so does the 1/2" HWR return entering the enlarged plan from
  the level plan. Unlabelled pipes are fixture branches (sized by the P2.0 schedule) or
  continue the size before them.
* **Reference-only (enlarged-plan reconciliation).** Each level plan has ONE dashed
  callout (``extra.callouts[0]``: ``bbox``, ``rect_ft``, ``text`` 'SEE ENLARGED PLAN n/P1.1',
  ``refers_to {sheet, view_number, level}``). Inside it the plan still shows the restroom
  fixtures (tagged) and simplified mains / stacks / riser marks. None of that is in the
  page's ``pipes`` / ``fittings`` / ``fixtures`` (so aggregates never double count); it is
  listed in ``extra.reference_only {pipes, fittings, fixtures, labels}`` with
  ``counted: false, reference_only: true, same_as {sheet: 'P1.1', pipe_id | fixture_key}``.
  A pipe crossing the callout edge is split exactly on it: the level plan counts the part
  outside, P1.1 counts the part inside. An engine must count nothing inside the callout.
* **Risers / vertical pipe.** ``extended.risers[]``: ``tag, system, size_in, bottom_level,
  top_level, bottom_elevation_ft, top_elevation_ft, vertical_lf, vtr, location
  ('above_grade'), material, spec_section, plan_location_ft, marks {level: {kind, note}}``.
  ``vertical_lf = top FF/roof elevation - bottom FF elevation`` (floor to floor; no
  allowance for slab depth or the VTR extension above the roof). ``kind`` 'turn' = the
  plan pipe turns vertical at the riser circle (an ``elbow_90`` in that plan's fittings);
  'pass' = the riser only passes through that level (lone circle, no fitting, no plan LF).
  Plan marks: ``extra.riser_marks[] {tag, level, kind, system, size_in, view_index, x, y,
  pipe_id, note, tag_bbox, note_bbox, reference_only}`` (tags 'WS-1', 'VS-1', 'VS-2',
  'SR-1', 'WR-1', 'WR-2'; notes like '4"S DN', '4"ST UP TO ROOF', '2"V UP TO ROOF (VTR)').
  The P2.1 diagram (``extra.riser_diagram {view_index, levels[{name, elevation_ft, text,
  text_bbox, line_y}], risers[{tag, system, size_in, x, pipe_ids, label}]}``) is NTS: its
  pipes are in ``pipes`` with ``length_ft: null, counted: false`` and must never be measured.
  ``extended.vertical_lf_by_system_size`` = {'SAN|4': 14, 'VENT|3': 28, ...}.
* **Components.** ``extra.components[] {id, type, system, size_in, pipe_id, view_index,
  level, x, y, angle (deg, 0-180, pipe direction), bbox, tag, tag_bbox, text, text_bbox,
  fixture, counted}``. ``type`` in ``gate_valve, ball_valve, check_valve, balancing_valve,
  union, pt_port, strainer, cleanout``; the component takes the system and size of the
  pipe it sits on (the pipe is drawn continuous through the symbol, so the pipe LF and
  fittings are unaffected). Tagged: 'BV-1' (balancing), 'CV' (check), 'CO' (every
  in-line cleanout - also listed in ``fixtures`` as a ``cleanout`` with tag 'CO';
  ``fixture: true`` marks that duplicate, count it once). ``counted`` = measurable plan
  view (the two ball valves on the P2.1 riser diagram are ``counted: false``).
  ``extended.components_by_type`` / ``components_by_type_system_size`` ('ball_valve|CW|1.25').
* **Materials.** Each pipe has ``location`` ('below_grade' = SAN / STORM on LEVEL 1, under
  the slab per general note 4; everything else 'above_grade'), ``material`` and
  ``spec_section`` from the P3.0 rules: SAN / VENT / STORM above grade ``CI_NOHUB`` (22 13 16
  / 22 14 13), below grade ``PVC_SCH40``; CW / HW / HWR ``CU_L`` (22 11 16); GAS
  ``STEEL_SCH40`` (23 11 23). ``extra.specifications {sections[{number, title,
  heading_bbox, paragraphs[{text, bbox}]}], material_rules[{system, location, material,
  material_name, section, paragraph, text, bbox}]}`` on P3.0. Labels carry ``material``
  when the text names one ('4"S PVC', '4" PVC', '3" PVC', '1 1/4"CW CU', '3/4" CU',
  '1 1/4" CU', '4" CI', '2"V CI'); labels and specs always agree. Note that '4" PVC' /
  '3/4" CU' / '4" CI' have no system token: the system comes from the line style.
  ``extended.materials.plan_lf_by_material_system_size`` ('PVC_SCH40|SAN|4').
* **Couplings.** Rule (``common.COUPLING_RULES``), new work only, per (material, system,
  size): ``sticks = ceil(LF / stick)`` with ``LF = counted plan LF + vertical riser LF``
  rounded to 0.01 ft, no waste factor; stick = 10 ft no-hub cast iron, 20 ft PVC, 20 ft
  copper, 21 ft steel. Copper / steel / PVC: one coupling per stick. No-hub cast iron: one
  per stick PLUS one per fitting end (elbow / reducer 2, tee / wye 3, cross 4; each end at
  its own size: a 4x3 tee adds two 4" and one 3"), over counted new fittings (riser-turn
  elbows included). ``extended.couplings {rule, rows[{material, system, size_in, plan_lf,
  vertical_lf, total_lf, stick_ft, sticks, fitting_ends, couplings, basis}],
  by_material_system_size, total}``; ``basis`` is the human-readable derivation.
* **Fitting materials and hangers** (Track I). Every fitting has ``material``: its pipe's (the
  P3.0 rule at its level; riser-view fittings above grade); ``extended
  .fittings_by_material_type_system_size`` counts the counted new ones. ``extended.hangers``:
  counted new plan pipe ABOVE grade per (material, system, size), ``ceil(LF / spacing)`` with
  ``common.HANGER_SPACING`` (IPC Table 308.5 maxima: cast iron 10 ft, PVC 4 ft, copper 6 ft to
  1-1/4" and 10 ft above, steel 12 ft); pipe below grade (under the slab) gets none
  (``below_grade_lf_not_hung``); vertical risers get none (riser clamps, client Q10).
* **Notes.** ``extra.notes_blocks[] {heading, kind ('general'|'keyed'), bbox, items[{number,
  text}]}`` and ``extra.keyed_notes[] {number, text, view_index, hex_bbox, target}``: the
  hexagon ``number`` on the plan maps to the keyed block item with the same number on the
  same sheet (``text`` repeats it).
* **Schedule cross-check.** ``extra.fixture_connections[] {fixture_key, fixture_tag,
  fixture_type, fixture_bbox, view_index, level, system, pipe_id, drawn_size_in,
  schedule_size_in, mismatch}`` for every drawn branch serving a scheduled fixture
  (missing connections, e.g. undrawn lavatory vents, are not listed). Exactly one
  mismatch: the LEVEL 2 enlarged plan's 'WCW2' water closet cold water branch is drawn
  3/4" (labelled '3/4"CW') where the P2.0 schedule says 1" -> ``extended.schedule_mismatches``.
  It is a review flag, never a silent change: the pipe truth stays 3/4".
* **Schedules.** P2.0 ``extra.schedule`` (same shape as set_basic) and
  ``extra.valve_schedule[] {type, name, description, symbol_bbox}``; P0.1 ``extra.legend
  {line_types, symbols[{label, kind, abbreviation, bbox}], abbreviations}`` (``kind`` is a
  component type or riser_turn / riser_pass / floor_drain / fixture_tag / keyed_note /
  enlarged_plan_callout).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..build import Variant
from ..styles import RenderOptions
from .render import ALL_EXT_SHEETS, render_extended


@dataclass(frozen=True)
class ExtendedVariant(Variant):
    def render(self) -> tuple[bytes, dict[str, Any]]:
        return render_extended(self)


EXTENDED_VARIANTS: dict[str, ExtendedVariant] = {v.name: v for v in [
    ExtendedVariant("set_extended", "Extended 7-sheet two-level set (34x22): risers with floor elevations, valves and "
                    "in-line components, materials in labels and specs, keyed notes, enlarged-plan callouts, a "
                    "schedule mismatch.", ALL_EXT_SHEETS, RenderOptions(), sheet_size="ANSI_D"),
    ExtendedVariant("set_extended_outlined", "set_extended printed half size on 11x17 with every glyph a filled "
                    "outline and no text layer.", ALL_EXT_SHEETS, RenderOptions(scale=0.5, outlined=True),
                    sheet_size="ANSI_D"),
    ExtendedVariant("set_extended_raster", "set_extended printed half size on 11x17 and flattened to ~200 dpi "
                    "grayscale JPEG pages (scanned look).", ALL_EXT_SHEETS, RenderOptions(scale=0.5),
                    sheet_size="ANSI_D", raster_dpi=200),
]}


def register(variants: dict[str, Variant]) -> None:
    """Add the extended variants to the package's variant catalogue."""
    variants.update(EXTENDED_VARIANTS)


__all__ = ["EXTENDED_VARIANTS", "ExtendedVariant", "register", "render_extended"]
