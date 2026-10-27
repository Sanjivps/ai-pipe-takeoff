# Scanned drawings: what automatic detection achieves

Measured results of the scanned-sheet front end (`backend/app/pipeline/raster_extract.py`)
and of the parallel text reading (`ocr_text.PageReader`), 2026-10-21, updated 2026-10-22. Numbers only: the
client's drawings are never committed, and neither are renders, crops or per-item dumps.

## What happens to a scanned sheet

1. The page image is rendered at the scan's own resolution (the placed image's pixels per
   inch, capped at 300 dpi and 60 MP).
2. Paper tone and uneven lighting are removed (local background estimate), the ink is
   binarized, and the text is read with the local OCR at 2x the scan resolution when the
   scan is below 250 dpi. Readings that a low-resolution scan predictably damages are
   repaired: a lost inch mark (`3W` -> `3"W`), a lost fraction slash (`34"CW` -> `3/4"CW`),
   a lost space (`11/2CW` -> `1 1/2"CW`), scale notes (`1/8" = 1-0°` -> `1/8" = 1'-0"`).
3. Text is erased, small closed shapes (tag circles, ovals, hexagons) become closed paths,
   the sheet border and the title-block column are dropped, and straight strokes are traced
   at 0 / 90 degrees and on the 30 / 45 / 60 degree families (isometric risers), merged
   across small breaks, with dashed runs recognized as dashed pens.
4. Every stroke's ink width is measured across it; the page's pens are the peaks of the
   length-weighted ink-width histogram, so each pen keeps one style, as in a CAD export.
5. Breaks in dashed lines are read directly (labels inlaid in vent lines).
6. Building and sheet linework is set aside as background (a non-pipe layer in the stroke's
   style, shown in the Layers panel as `SCAN-WALL`, `SCAN-GRID`, `SCAN-DUCT`,
   `SCAN-FIXT-OUTLINE`, `SCAN-ANNO`, `SCAN-SYMB`): grid lines leaving a grid bubble and the
   rest of their axis; wall double lines (parallel strokes of similar weight 1.4–8 pt apart,
   each alongside the other for most of its length, horizontal / vertical / 45°); duct sides
   with a duct size between them and the double lines joined to them; strokes joined end to
   end into closed outlines (fixtures, equipment, boxes, rooms), also against a wall; title bars
   under words; small closed shapes (tags, circles, diffuser quadrants). A stroke a pipe label
   annotates, and its collinear continuation, is never set aside, and neither is an outline
   holding one. At scan resolution these are drawn with pens that measure like thin pipe, so
   without this step the pen classifier took them for pipe.
7. The page then goes through the same views / scale / labels / pipe / fixture detectors as
   a vector sheet. Every item found on a scan is capped below the review screen's confidence
   bar, the sheet says "Detected from a scanned image — check sizes and runs", and the job
   message counts the traced sheets. A trained symbol detector (`symbol_detector`), when one
   is installed, adds fixtures and in-line components found in the image as review
   suggestions, not counted in the takeoff until an estimator accepts them.

Settings: `SCAN_DETECTION` (default on), `OCR_ENABLED`, `OCR_WORKERS`, `DETECTOR_AUTO_COUNT` (default off: detector finds stay suggestions).

## Synthetic scans with ground truth

Full stack through the API, scored like `docs/ACCURACY.md` (counted plan views only).

| Set | Recall | System | Size | Scale | Fixtures P / R | LF err | Fittings det / truth | Sheet info (number / title / type) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `set_raster` (11x17 half size, ~170 dpi JPEG) | 97.9% | 96.8% | 81.9% | 4/4 | 100% / 87.2% | +0.7% | 174 / 135 | 7/7, 6/7, 7/7 |
| same, first pass of 2026-10-22 | 97.8% | 96.6% | 81.7% | 4/4 | 100% / 85.1% | +0.6% | 177 / 135 | 7/7, 6/7, 7/7 |
| same, 2026-10-21 (first background step) | 93.8% | 91.3% | 77.1% | 4/4 | 92.7% / 80.9% | +0.2% | 187 / 135 | 7/7, 6/7, 7/7 |
| same, before the background step | 95.9% | 93.4% | 77.6% | 4/4 | 92.7% / 80.9% | +93.8% | 386 / 135 | 7/7, 6/7, 7/7 |
| `set_extended_raster` (two levels, half size, ~200 dpi; every size change labelled, see below) | 95.3% | 93.9% | 83.3% | 3/3 | 100% / 77.3% | +7.2% | 99 / 78 | 7/7, 5/7, 7/7 |
| same scan before the size labels were added (scans work alone) | 94.4% | 92.3% | 72.1% | 3/3 | 100% / 77.3% | +2.7% | 91 / 78 | 7/7, 5/7, 7/7 |
| same, first pass of 2026-10-22 | 94.4% | 92.3% | 72.1% | 3/3 | 100% / 77.3% | +2.5% | 90 / 78 | 7/7, 5/7, 7/7 |
| same, 2026-10-21 | 77.4% | 65.3% | 61.0% | 3/3 | 51.5% / 77.3% | +110.0% | 130 / 78 | 7/7, 5/7, 7/7 |
| `set_basic` rasterized at 300 dpi, full size (scratch only) | 97.2% | 97.1% | 93.0% | 4/4 | 100% / 100% | −1.4% | 147 / 135 | 7/7, 5/7, 6/7 |
| same, 2026-10-21 | 96.6% | 96.5% | 92.2% | 4/4 | 100% / 100% | −0.7% | 166 / 135 | 7/7, 5/7, 6/7 |
| same, before the background step | 96.3% | 95.9% | 92.0% | 4/4 | 97.9% / 97.9% | +7.2% | 354 / 135 | 7/7, 5/7, 6/7 |

False pipe (detected LF on no truth pipe, share of the truth LF): `set_raster` 98.5 % → 6.8 % → 2.9 %,
`set_extended_raster` 133.7 % → 8.7 % (12.4 % on the relabelled scan), 300 dpi 11.3 % → 3.1 % → 1.4 %. Per sheet on `set_raster`: P1.0A −4.0 % LF / 90.2 % found, P1.0B
−0.4 % / 97.2 %, P1.1 (enlarged restroom plan) +12.7 % / 87.6 %, M1.0 (ductwork) +6.4 % / 99.8 %.

`set_extended_raster` was regenerated on 2026-10-22 with a size label on both sides of every
size change of its restroom plans (the truth used to state sizes the drawing did not show; the
truth itself is unchanged). The scans engine alone measures the same on the relabelled scan as
after integration (+7.1 % LF, 95.2 % found, 12.4 % false pipe, 99 fittings), so the move from
+2.7 % to +7.2 % comes with the relabelled scan (more text and leaders on the half-size
restroom plans), not from the merge. On
that scan, `eval_risers.py`: riser marks 9 of 16 found (main: 1), vertical pipe 112.0 LF against
112.0 (main: 28.0), valves and in-line components 7 of 17 (main: 5), coupling rows 12 of 20 with
123 couplings against 96 (main: 5 of 20, 124).

Read: on a scan most pipe is found and most of it gets the right system, and the sizes follow
the labels the OCR can read. The scale notes are read and the half-size print is recognized.
Before the background step the weak point was **extra linework taken for pipe**: at 170 dpi,
walls, grid lines, ductwork and fixture outlines are drawn with pens that cannot be told apart
from thin pipe by line weight. Setting them aside by shape brings the total LF to within a few
percent of the truth for a 2 point loss of recall: short hot / cold branch pairs dropping to a
fixture look like wall stubs, and curved fixture outlines on the enlarged plan (bowls, basins)
that do not close still pass for pipe. At 300 dpi the same set is within 1 % LF, sizes 92 %.

### Why the half-size extended set was weak, and what changed (2026-10-22)

`set_extended_raster` (two level plans with risers, valves and an enlarged-plan callout,
specifications, printed half size and scanned at ~200 dpi) measured +110 % LF and 133.7 % false
pipe while `set_raster` was within 1 %. Sheet by sheet, the false linework was:

* **P1.0 (level 1, 506 LF false on 242 LF of pipe)**: the enlarged-plan callout was not
  recognized, so the restroom piping drawn inside it for reference counted (206 LF, the dashed
  callout boundary itself 44 LF): its bottom edge runs under the word CORRIDOR and was set
  aside as a title bar, which split the outline's pen. The exterior wall's inner face (184 LF):
  the outer face lies on the grid lines, the grid tagging took it, and the inner face had no
  partner left; a gas label written beside the wall, with a leader down to its pipe, also
  protected the face. A dimension line (84 LF) protected by a riser note written under it.
  Partitions ending on that face (≈35 LF) were exempt as "branches" of a labelled run.
* **P1.2 (level 2)**: 106 of its 115 false LF were the same unrecognized callout.
* **P1.1 (enlarged restroom plans)**: pipe was lost rather than added (66 % found): the small
  cells between closely spaced pipes are holes in the ink and were taken for symbols, and their
  rings were erased from the stroke image with the pipe around them; pipes running 4–6 pt from
  a partition face were taken for its other face; the grid line along each exterior wall
  (bubble too small to pass the curve test) and fixture outline pieces added 70 LF.
* Everywhere: tag and note leaders, scalloped revision clouds and short pieces of symbols.

Why the background step did not carry over: at half size and 200 dpi every bubble, riser
circle and tag is a few pixels across (too few for the curve test), plans are dense enough that
pipes run within a wall thickness of walls and of each other, grid lines sit on wall faces, and
labels with leaders sit next to walls. Line weight was never the separator (walls measure 0.19 pt,
water pipes 0.27 pt, inside the old 2x double-line ratio).

What the tracer does now (`raster_extract`): wall faces pair by pen — the two faces are each
other's closest pen (ink width and darkness), a stroke on a grid axis still partners the other
face, thick walls of enlarged plans pair when long and drawn with one pen; a label protects its
nearest stroke, or the stroke its leader lands on; strokes drawn to a tag are leaders; scalloped
edges are revision clouds, not dashed pens; a ring with more than two strokes leaving it is a cell
of linework, not a symbol; a small round hole is a circle (riser marks: 1 → 9 of 16, vertical
pipe 28 → 112 LF, exact); a dashed line broken by a symbol sitting on it is joined (callouts
close); a traced piece that slopes or bows across its length is part of a curve; each stroke
sits at its length-weighted offset; and after detection, short unlabelled solid runs joined to
no pipe (pieces of a symbol) and stubs under a foot are dropped with their fittings.

#### Review pass (2026-10-22): what the first pass broke, and what changed

The review measured the client scan (below) for the first time, a fresh mildly noisy scan and
a wavy one, and found four rules that were fitted to clean synthetic JPEGs:

* **Drift was judged in pixels and dropped long pieces whole.** A 760 pt pipe bowed 0.4 mm by a
  paper wave was dropped entirely at 200 and 300 dpi. Now a drift must exceed both 2 px (a
  thinned centre line steps by whole pixels) and 0.6 pt on the sheet; only a piece under 12 pt
  is dropped for bowing; a longer one is kept whole when it bends gently (radius over 1500 pt,
  within 1 pt of one line) and otherwise cut into 12 pt parts, each kept when it and its two
  neighbours on each side lie on one line (a door swing's apex is level on its own, five parts
  of it are not). A straight piece a few degrees off the traced directions that starts at a
  pipe label is that label's leader: it is kept on the annotation layer, and a pipe label never
  names a stroke whose layer says it is not pipe, nor a scrap shorter than the text at its
  leader's tip (`pipe_network`), so the label follows the leader to its pipe.
* **Rings with more than two strokes leaving them were cells of linework.** On the client's
  enlarged plan a fixture tag sits among fixture outlines, walls and its leader (3-13 strokes
  leave it), so the water heaters, humidifiers, trap primer, backflow preventers, a lavatory and
  a water closet were lost (29 → 19 tags). A hole with text written in it the way a tag's is
  (centred, at least 0.4 of its height, inside it, at most 6 cap heights long) is a tag
  whatever leaves it: 31 tags now (reference 37).
* **A dashed line with ink beside its breaks was a revision cloud**, so a dashed vent 1-2 pt off
  a wall face became `SCAN-REVS`. A cloud also has clean paper beside the tops of its arcs; a
  line drawn alongside has ink beside its dashes too. Those crowded dashed lines are set aside
  only when no pipe label names them.
* **Noisy scans**: on a fresh scan with mild noise (225 dpi, sigma 2.5, JPEG q68) the exterior
  wall of P1.0 was traced as 2 x 760 pt of pipe because an OCR'd note written inside the wall
  (`(E)1"G`, its pipe starting at the inner face) protected both faces. Text centred between two
  strokes that it nearly fills (the band at most 1.5 x its height) is written in the wall, not
  beside a pipe. On wavy scans the sheet border broke into pieces that no longer spanned the
  sheet (pieces along an edge now count together), and storm leaders drawn down column lines
  were taken for the grid (a solid run on a grid axis with 1.8 x the grid pen's ink is pipe).

Each direction now also thins only the box of ink its filter passed: identical strokes, and
tracing `set_extended_raster` costs 7.3-7.9 s of CPU (one thread, OCR cached) against 10.7-11.0 s
on main and 12.1-13.4 s after the first pass (the cells no longer erased as symbols had made the
diagonal passes work on schedule tables).

The client scan subset (legend + P1.0A / P1.0B / P1.1, same input for every row, numbers only):

| Sheet | Main: LF / covered / system / size | First pass | Now | After Wave 1 (2026-10-23) | After Wave 2 (2026-10-24) | After tubing (2026-10-27) |
|---|---|---|---|---|---|---|
| P1.0A | 1.31x / 44 / 26 / 16 % | 1.43x / 48 / 31 / 20 % | 1.30x / 48 / 31 / 20 % | 0.82x / 49 / 34 / 22 % | 0.95x / 49 / 35 / 22 % | 0.95x / 49 / 35 / 22 % |
| P1.0B | 1.61x / 64 / 50 / 24 % | 0.59x / 54 / 39 / 23 % | 0.66x / 61 / 47 / 24 % | 0.69x / 83 / 67 / 39 % | 0.70x / 84 / 68 / 40 % | 0.70x / 84 / 68 / 40 % |
| P1.1 | 1.34x / 56 / 29 / 23 %, 29 tags | 1.30x / 54 / 35 / 26 %, 19 tags | 1.25x / 54 / 37 / 28 %, 31 tags | 1.02x / 57 / 38 / 31 %, 31 tags | 1.12x / 58 / 39 / 31 %, 31 tags | 1.09x / 57 / 38 / 31 %, 31 tags |

(LF is scan / vector reference; the reference has 37 fixture tags on P1.1; Wave 1 note below.) P1.0B still covers 3
points less of the reference than main: main's extra coverage came with 1.6x the reference LF.

(After Wave 1 the vector reference is read at the true 0.367 reduction while the scan, which has no drawn paper outline, keeps the half-size fallback flagged to calibrate, so its LF ratio is not comparable with the earlier columns; covered / system / size and fixture tags are, with one caveat: the vector reference itself now carries less false pipe, which raises the covered share too, so part of P1.0B's gain is a cleaner reference.) After Wave 2 the vector twin loses more false pipe (ticks, valve strokes), so the LF ratio rises again for the same reason; covered, system and size hold or improve and the fixture tags stay at 31. After the tubing work (`hr/tubing`: dashed curved tubing, the chained shutoff valve, the vent 45, narrow crossing breaks between pens) the scan output is identical to Wave 2's (same pipes, fittings and tags on all three sheets; the pen rule for crossings is off on traced scans); only the vector reference changed: it now traces P1.1's two trap-primer tubing runs (about 8 LF), which the scan does not, so P1.1 reads 1.09x / 57 / 38 / 31 % for that reason alone. P1.0A and P1.0B are unchanged. The merged `main` of 2026-10-27 (all six post-release tracks, including the print-size prompts and the review-queue work) reads exactly the *After tubing* column: same LF, coverage, system and size shares, the same 31 fixture tags and the same pipes and fittings on every sheet (123 / 7 / 174 fittings).

**Print size not known (2026-10-26).** The scan has no drawn paper outline and no dimensions, so
its print size can't be told. Its plan views keep half the noted scale as a provisional value but
are now marked `needs_calibration`: the viewer says *Print size not known*, shows their lengths
with ≈, and asks the estimator to calibrate or pick the print size (*30 × 42 (ARCH E1) fitted to
the page* gives the vector copy's 0.367); the takeoff lists the sheets under *Sheets need their
scale*. Same input, every number unchanged: P1.0A 0.95x / 49 / 35 / 22 %, P1.0B 0.70x / 84 / 68 /
40 %, P1.1 1.12x / 58 / 39 / 31 %, 31 fixture tags. The vector copy (read from its outline at
0.367) is not flagged. The same rule now also covers a sheet without view titles (its one view
takes the title block's scale note); every number above is unchanged by it.

Scans not used for any of this (generated after the fixes, scratch only; main → first pass →
now, LF error / found / system / false pipe / fittings against truth):

| Variant | Main | First pass | Now |
|---|---|---|---|
| `set_extended` half size, wave 0.3 mm + noise, 210 dpi | +2.4 / 83.9 / 62.0 / 19.9 % / 158 of 78 | −13.3 / 83.7 / 63.8 / 4.1 % / 83 | same as first pass |
| `set_extended` full size, 300 dpi, noise 1.5 | +33.0 / 88.6 / 81.9 / 44.9 % / 213 | +7.3 / 93.5 / 87.7 / 14.0 % / 132 | +8.2 / 93.9 / 88.1 / 14.5 % / 135 |
| hold-out H1, 250 dpi, noise 2 | +21.8 / 97.9 / 58.8 / 24.6 % / 55 of 20 | −0.1 / 97.8 / 59.1 / 2.4 % / 27 | same as first pass |
| hold-out H2, 250 dpi, noise 2 | −6.8 / 90.4 / 43.7 / 2.9 % / 33 of 13 | −9.2 / 90.2 / 43.5 / 0.7 % / 15 | −9.1 / 90.0 / 43.5 / 1.0 % / 22 |
| `set_basic` half size, 240 dpi, noise 3, q62 (*) | −0.6 / 94.5 / 94.0 / 14.3 % / 172 of 135 | +6.6 / 98.9 / 98.5 / 17.5 % / 184 | +6.4 / 98.9 / 98.5 / 17.3 % / 179 |

(*) used afterwards to find why a looser drift tolerance hurt it (the 2 px floor above), so no
longer unseen. The review's own variants, now: the noisy 225 dpi scan LF +85.3 % (main) → +44.4 %
(first pass) → +14.2 %, false pipe 102.8 → 48.8 → 18.6 % (P1.0 +14.0 %, 16.8 %; this scan was
used to find the wall-note rule); the 0.4 mm wave at 300 dpi +2.9 → +3.3 → +1.8 %, false pipe
10.5 → 8.7 → 7.0 %, fittings 409 → 267 → 215 of 135 (P1.1 +49.5 → +32.4 → −1.5 %); mono pens
at 180 dpi, `set_basic` at 220 dpi and the hold-out sheets at 200 dpi are unchanged from the
first pass. Still open: on the 0.4 mm wave at 200 dpi P1.0 finds 47.9 % of its pipe (main 61.8 %):
the wave puts the two halves of a pipe more than the collinear tolerance apart, and the lower
half closes a loop with a cleanout box drawn on it, so it is set aside as an outline.

Generalization of the first pass (these variants were re-run many times while tuning it, so they
are partly tuning data; numbers are unchanged by the review pass unless given): `set_extended` scanned at 250 dpi:
LF +111.6 % → +3.0 %, found 86.1 → 95.7 %, system 83.7 → 92.1 %, size 68.0 → 76.6 %, false pipe
126.1 → 7.5 %, fittings 125 → 86 / 78. The hold-out sheets (a different generator) rasterized at
150 dpi: H1 LF +30.0 → −12.8 %, found 76.5 → 85.4 %, system 39.4 → 48.8 %, false pipe 54.6 →
2.8 %, fixtures recall 71.4 → 57.1 % (one water closet lost); H2 (metric) scale 0/1 → 1/1, LF
+23.4 → −0.2 %, false pipe 2.2 → 0.7 %; H3 has no readable scale either way. `set_basic` half
size at 200 dpi with added noise and uneven lighting: false pipe 59.0 → 39.9 %, LF +19.0 →
+1.3 %, fittings 203 → 136 / 135 (still weak: the faint gray walls break up and grid bubbles do
not close, so the walls and grid lines of P1.0B / M1.0 remain). The same extended set at 170 dpi
with that noise is beyond the tracer before and after (no scale read on any sheet, about half
the pipe found); there the fixture tags fall from 56 / 41 % to 24 / 23 % precision / recall and
system from 43 to 43 % (33 % after the first pass), while false pipe drops from 28 to 12 %.

## The client's scan against the vector copy of the same sheets

`samples/scan_set.pdf` (18 sheets, 2890 x 1870 grayscale JPEG pages, ~170 dpi, 11x17 half-size
prints) against the same sheets of `samples/vector_set.pdf` read through the vector + OCR
path (the reference: there is no manual takeoff yet). Both were analyzed by the same code,
with each set's own project legend. Both read the same scale note on each sheet.

| Sheet | Title block | Scale note | Pipe labels read (matched / reference) | Reference pipe covered | Same system | Same size | Pipe LF scan / reference | Fixtures scan / reference (matched in place) |
|---|---|---|---:|---:|---:|---:|---:|---:|
| P1.0A | same number and title | 3/16" read, same | 16 / 23 | 47% (59%) | 27% (31%) | 22% (28%) | 1.3x (3.6x) | 1 / 1 (0) |
| P1.0B | same number and title | 3/16" read, same | 7 / 13 | 65% (79%) | 49% (54%) | 24% (29%) | 1.6x (2.6x) | 0 / 1 (0) |
| P1.1 | same number and title | 3/8" read, same | 56 / 107 | 61% (64%) | 30% (33%) | 29% (33%) | 0.9x (1.0x) | 33 / 37 (22) |

In brackets: before the background step. Pipe LF is given as scan / reference (the reference
being the vector copy read by the same code, itself not a manual takeoff). This table is the
whole 18-sheet set analyzed before the 2026-10-22 work and was not re-run since (an hour per
run); the subset comparison in the review pass above (legend and these three sheets, main and
branch on the same input) is the current measurement. After all of the 2026-10-22 work was
merged, the subset measures the same as the scans work alone (P1.0A 1.30x / 48 / 31 / 20 %,
P1.0B 0.66x / 61 / 47 / 24 %, P1.1 1.25x / 54 / 37 / 28 %, 31 of 37 fixture tags), also against
a reference re-read with the merged code (18 sheets, 1,203 LF, 419 fittings, 39 fixtures, as
before).

All 18 sheets were traced; every sheet number and title read on these three sheets matches
the vector copy. Fixtures on the enlarged plan (P1.1) come from the tags and nearly match
the reference by type (33 of 37). Pipe is where the scan falls short: the set was printed in
one color with thin lines, and at 170 dpi the pipe pen (0.25 pt black) and the screened
architectural background (0.25 pt gray) measure the same ink width (median 0.23 vs 0.21 pt)
and nearly the same darkness, so before the background step walls and room outlines were
traced as pipe on P1.0A / P1.0B (3.6x / 2.6x the reference LF). Setting walls, grid lines and
outlines aside by shape brings that to 1.3x / 1.6x, at the cost of 12–14 points of the
reference pipe on those two sheets (pipe running inside a double line or closing a loop with
background linework), and half of the labels are still too small to read.
**At this resolution, automatic detection on these sheets is a starting point for the
estimator, not a takeoff.** Fixture counts on enlarged plans, sheet numbers, titles and
scales are dependable; pipe lengths are not.

What would change this, in order of effect:

1. The CAD-exported (or "Print to PDF") set of the same drawings: the vector path reads it.
2. Scans at 300 dpi or more, and not reduced to 11x17 (see the 300 dpi row above).
3. A symbol / line-type detector trained on reviewed scanned projects (the hook is in place).

## Time and memory

Measured on the shared 12-core development machine while other jobs ran; the load average
is given with every number because it moved between 30 and 330 during the day.

* **Scanned sheet** (client P1.0A / P1.0B / P1.1, one process, nothing cached): 21.0 / 17.5 /
  17.3 s per sheet (load 44 / 32 / 27), of which OCR 16-20 s and tracing under 2 s. With the
  OCR result cached, re-tracing a sheet takes about 1.7 s.
* **Whole client scan** (18 sheets, 4 workers, nothing cached): 56 min at load 100-330; that
  figure says more about the machine that day than about the code.
* **Memory**: one sheet at a time per worker; a worker peaks at about 1-3.5 GB reading an
  11x17 sheet at 300-340 dpi (onnxruntime), tracing adds about 60 MB.

### Parallel OCR of the "Print to PDF" set (`vector_set.pdf`, 18 sheets, all need OCR)

| Run | Workers | Wall time | Load average during the run |
|---|---|---:|---|
| Before (serial, one engine with every core) | 1 | 7465 s | 110-330 |
| After (`PageReader`) | 4 | 1634 s | 48-136 |
| 8-sheet subset, back to back, before / after | 1 / 4 | 420 s / 184 s | 28-44 |
| same, second pair | 1 / 4 | 237 s / 164 s | 44-50 |
| full set, back to back on a quiet machine, before / after | 1 / 4 | 468 s / 391 s | 10 |
| full set, quiet machine, 2 workers | 2 | 478 s | 15 |

The recognized text is identical: 10,591 spans on 18 sheets, the same text, boxes, sizes and
angles before and after (one scale note now reads `3/16" = 1'-0"` where `°` stood for the
inch mark, from a cleanup rule added for scans). The gain is modest on this machine: 1.2x
when it is quiet, 1.4-2.3x when it is busy (the first two rows are not comparable with each
other, the load differed too much). The single engine already spreads one sheet over every
core fairly well (a sheet takes 12.8 s with 12 threads, 19.2 s with 3), and four sheets read
at once slow each other down (37 s each), so the throughput gained is small and the set ends
with its heaviest sheet (the specifications sheet, 67 s alone, about 200 s while sharing the
CPU). Extraction itself takes 21 s for the 18 sheets and overlaps with the reading. Each
reading is also remembered by image (`$DATA_DIR/ocr_cache`), so uploading the same set again
or re-reading a sheet whose page cache was lost costs a render, not an OCR run.

How the work is split: pages that need OCR or tracing are sent to one shared pool of
`OCR_WORKERS` processes (default min(4, cores - 2), each with its own OCR engine reused for
every page and cores / workers threads) while extraction goes on; at most `OCR_WORKERS`
pages are in flight, and two documents analyzed at once share the same pool.
