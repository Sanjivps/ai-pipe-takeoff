"""Synthetic CAD-like plumbing / mechanical drawing sets with exact ground truth.

This package is the test oracle for the whole takeoff pipeline. It draws realistic
vector MEP sheets with app.pdfdraw on pikepdf (imitating the client's real set: inline pipe labels
breaking the pipe, fixture tags in ovals/hexagons, keyed notes, revision clouds,
dashed vents, view titles with scales, title-block strip with rotated project name)
and writes, next to every PDF, a ``<name>.truth.json`` derived from the very same
objects that were drawn (single source of truth: pipe networks are *data*; they are
rendered, and the truth is computed from them).

Usage::

    from tests.fixtures.synth import build_set, build_variant, VARIANTS
    paths = build_set("out/")            # {"set_basic": Path("out/set_basic.pdf"), ...}
    build_variant("plan_rotated", "out/")

or ``backend/.venv/bin/python backend/scripts/generate_samples.py [--out DIR] [names...]``.
Generation is deterministic (seeded; byte-stable PDFs and JSON) and takes a few seconds.

Variants (``VARIANTS``)
-----------------------
=================  ===============================================================
set_basic          7 sheets on ARCH D (2592x1728 pt): G0.0, MP1.0, P1.0A, P1.0B, P1.1,
                   P2.0, M1.0. One distinct pen (width/color/dash) per piping system.
plan_rotated       P1.0A on a page with /Rotate 90 (mediabox portrait, displays landscape).
plan_layers        P1.0A monochrome, every entity on an AIA layer (PDF OCG):
                   P-SANR-PIPE P-VENT-PIPE P-DOMW-CPIP P-DOMW-HPIP P-DOMW-RPIP P-NGAS-PIPE
                   P-COND-PIPE P-ANNO-TEXT A-WALL A-DOOR A-GRID A-ANNO-DIMS ...
plan_exploded      P1.0A with dashed lines exploded to loose segments (no dash attribute),
                   polylines split at vertices + random points, 0.3-1.5 pt gaps/overlaps
                   at joints (incl. tee ends).
plan_samestyle     P1.0A with ALL pipes drawn with one pen (0.70 pt black); vents still
                   dashed. Systems are only distinguishable through labels.
plan_halfsize      P1.0A laid out on a 34x22 sheet and printed half size on 11x17
                   (1224x792 pt): the text says 1/4" = 1'-0" but the true scale is 1/8"
                   (truth ``pts_per_ft`` = 9.0, ``scale_text`` still says 1/4").
plan_shx           P1.0A with all text except pipe labels drawn as stroked SHX-style
                   glyph vectors (no text layer for them). Pipe labels are real text.
plan_outlined      plan_halfsize with every glyph redrawn as a filled outline and no text
                   layer at all, like a set printed with "Microsoft Print to PDF" (text is
                   read back with OCR). Truth identical to plan_halfsize.
set_raster         The 7 sheets half-size (11x17) flattened to one ~170 dpi grayscale JPEG
                   per page (2890x1870 px, like the client's set): no vector, no text.
                   Truth geometry is identical to the half-size vector layout.
plan_nonpipe       P1.0A with non-pipe linework in piping pens (synth/nonpipe.py): loose
                   dash-dot grid lines (one 2.4 pt beside the labelled gas main), hatched
                   north arrow, title underline, electrical panels, the RTU with a crossed
                   duct opening and fans; a labelled looped header (real pipe) as control.
plan_nonpipe_same  plan_nonpipe, one pen for all piping, every line loose segments.
plan_nonpipe_outlined  plan_nonpipe half size with glyph outlines (read with OCR).
set_nonpipe        MP1.0 / P1.0A / M1.0 with the legend's pens collapsed onto two plain
                   pens, loose segments, the plan_nonpipe graphics and an electrical
                   one-line diagram on M1.0 wired in a piping pen.
=================  ===============================================================

Further variants register themselves: ``synth/extended`` (set_extended*, risers, valves,
materials) and ``synth/landlord`` (set_landlord*, a landlord coordination sheet MEP1.0 that is
not in the contract, plus the in-memory ``SCOPE_CASES``; see ``sheet_mep10.ScopeCues``).

Coordinates
-----------
Everything in the truth is in DISPLAY space: PDF points, origin top-left of the page
as displayed (after /Rotate), y down - the convention of ``app.pipeline.types``.
``length_ft = polyline_length(points) / view.pts_per_ft`` (display points).

Fitting conventions (``Network.fittings``; the pipe-network detector must match them)
-----------------------------------------------------------------------------------
A *run* is a polyline of constant system, size and existing-ness. A *node* is a run
endpoint; the *arms* at a node are the directions leaving it (one per run endpoint
there, two for a run passing through the node in a segment interior).

* elbow at every interior vertex of a run where its direction changes: deflection
  90 +/- 12 deg -> ``elbow_90``, 45 +/- 12 deg -> ``elbow_45``, otherwise ``elbow_other``.
  Two run endpoints meeting at an angle are an elbow too (size = larger, size2 = smaller
  if they differ).
* 1 arm (dead end): NO fitting - fixture connections, cleanouts, open/continuation ends -
  EXCEPT a riser: a small circle (r 3.4 pt) drawn at a run end means the pipe turns
  vertical there -> ``elbow_90`` at the run end.
* 2 collinear arms: ``reducer`` if the sizes differ (size_in = larger, size2_in = smaller),
  otherwise no fitting (plain joint, e.g. new pipe continuing existing pipe).
* 3 arms with a straight-through pair: branch at 90 -> ``tee``, branch at 45 -> ``wye``
  (size_in = larger size of the straight pair, size2_in = branch size). This covers a
  branch ending on another run's interior and three run ends with two collinear. A
  branch of another system (HWR off HW, a vent off a waste arm in a riser diagram) is
  allowed; the fitting takes the system of the straight-through main.
* 4 arms -> ``cross`` (size_in = largest, size2_in = smallest).
* Pipes crossing without a shared node are NOT fittings (``crossings`` in the truth).
  The lower pipe (drainage < condensate < gas < water < vent) is drawn with a
  ~7-8 pt break at about 65 % of crossings; the rest cross unbroken.
* A label breaking a pipe (inline label in a gap) does not split the run: the truth
  pipe is continuous through the gap and its length includes it.
* ``existing`` of a fitting = all connected runs existing.
* Riser (isometric) views are modelled in 3-D, so fitting types there are 3-D types
  (a rise from a horizontal arm is ``elbow_90``) even though they look 60/120 deg on paper.

Truth JSON schema (``schema_version`` 1)
----------------------------------------
Top level: ``schema_version, generator, name, pdf, description, variant{pen_mode, layers,
exploded, shx_text, rotation, display_scale, sheet_size, raster_dpi}, page_count, pages[],
aggregates`` (set totals, same shape as page aggregates).

Per page: ``index, sheet_number, title, discipline (types.Discipline), sheet_type
(types.SheetType), page_width, page_height, rotation, [raster], views[], pipes[],
fittings[], fixtures[], labels[], crossings[], [extra], aggregates``.

* ``views[]``: ``index, title, number, kind (plan|riser|detail), bbox, pts_per_ft (TRUE
  display pts/ft, null for NTS), nts, scale_text (as printed: '1/4" = 1'-0"', 'NONE'),
  counted`` (plan view with a scale).
* ``pipes[]``: ``id, view_index, system (SYSTEMS code), size_in, size_label, existing,
  points [[x,y]...], length_ft (null in NTS views), counted, labeled, riser_start,
  riser_end``.
* ``fittings[]``: ``x, y, type (FITTING_TYPES code), system, size_in, size2_in, existing,
  view_index, counted (plan views only), pipe_ids``.
* ``fixtures[]``: ``bbox (symbol; the tag bbox in riser views), type (FIXTURE_TYPES code),
  tag, tag_bbox, view_index, counted`` (False in riser/detail views).
* ``labels[]``: ``text (exact string drawn), bbox (span-style: ascender..descender, as
  the PDF engine reports), angle (deg ccw on screen), mode (break|above|below|leader), system,
  systems (['CW','HW'] for '3/4"CW/HW'), size_in, existing, pipe_id (null for a label
  shared by two pipes), view_index, extra ('(84.5 CFH)'...), extra_bbox``.
* ``crossings[]``: ``x, y, over, under (pipe ids), systems, broken, view_index``.
* ``extra``: ``legend {line_types[], symbols[], abbreviations{}}`` on MP1.0,
  ``schedule[] {tag, fixture_type, description, connections{system: size}}`` on P2.0,
  ``sheet_index[]`` on G0.0.
* ``aggregates`` (counted items only): ``pipe_count, total_lf, lf_by_system, lf_by_size,
  lf_by_existing {new, existing}, lf_by_system_size ('SAN|4'), fitting_count,
  fittings_by_type, fittings_by_system, fittings_by_size, fittings_by_type_size,
  fixture_count, fixtures_by_type``. Size keys are ``f"{size_in:g}"`` ('0.75', '4').

The set never double counts: the building-B restroom group is outlined on P1.0B and
detailed (with its piping) only on the P1.1 enlarged plan; riser/detail views and the
P1.0A RTU condensate vs M1.0 are disjoint.
"""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[3]
if str(_BACKEND) not in sys.path:  # standalone use (scripts) without the pytest conftest
    sys.path.insert(0, str(_BACKEND))

from .build import ALL_SHEETS, VARIANTS, Variant, build_set, build_variant, render_variant  # noqa: E402
from .truth import aggregate, dumps  # noqa: E402

__all__ = ["ALL_SHEETS", "VARIANTS", "Variant", "aggregate", "build_set", "build_variant", "dumps",
           "render_variant"]
