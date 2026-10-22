# Scanned drawings: what automatic detection achieves

Measured results of the scanned-sheet front end (`backend/app/pipeline/raster_extract.py`)
and of the parallel text reading (`ocr_text.PageReader`), 2026-10-21. Numbers only: the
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
| `set_raster` (11x17 half size, ~170 dpi JPEG) | 97.8% | 96.6% | 81.7% | 4/4 | 100% / 85.1% | +0.6% | 177 / 135 | 7/7, 6/7, 7/7 |
| same, 2026-10-21 (first background step) | 93.8% | 91.3% | 77.1% | 4/4 | 92.7% / 80.9% | +0.2% | 187 / 135 | 7/7, 6/7, 7/7 |
| same, before the background step | 95.9% | 93.4% | 77.6% | 4/4 | 92.7% / 80.9% | +93.8% | 386 / 135 | 7/7, 6/7, 7/7 |
| `set_extended_raster` (two levels, half size, ~200 dpi) | 94.4% | 92.3% | 72.1% | 3/3 | 100% / 77.3% | +2.5% | 90 / 78 | 7/7, 5/7, 7/7 |
| same, 2026-10-21 | 77.4% | 65.3% | 61.0% | 3/3 | 51.5% / 77.3% | +110.0% | 130 / 78 | 7/7, 5/7, 7/7 |
| `set_basic` rasterized at 300 dpi, full size (scratch only) | 97.2% | 97.1% | 93.0% | 4/4 | 100% / 95.7% | −1.4% | 147 / 135 | 7/7, 5/7, 6/7 |
| same, 2026-10-21 | 96.6% | 96.5% | 92.2% | 4/4 | 100% / 100% | −0.7% | 166 / 135 | 7/7, 5/7, 6/7 |
| same, before the background step | 96.3% | 95.9% | 92.0% | 4/4 | 97.9% / 97.9% | +7.2% | 354 / 135 | 7/7, 5/7, 6/7 |

False pipe (detected LF on no truth pipe, share of the truth LF): `set_raster` 98.5 % → 6.8 % → 3.0 %,
`set_extended_raster` 133.7 % → 8.6 %, 300 dpi 11.3 % → 3.1 % → 1.4 %. Per sheet on `set_raster`: P1.0A −4.0 % LF / 90.2 % found, P1.0B
−0.4 % / 97.2 %, P1.1 (enlarged restroom plan) +12.7 % / 87.6 %, M1.0 (ductwork) +6.4 % / 99.8 %.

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

Generalization (not tuned on, scratch only, before → after): `set_extended` scanned at 250 dpi:
LF +111.6 % → +3.0 %, found 86.1 → 95.7 %, system 83.7 → 92.1 %, size 68.0 → 76.6 %, false pipe
126.1 → 7.5 %, fittings 125 → 86 / 78. The hold-out sheets (a different generator) rasterized at
150 dpi: H1 LF +30.0 → −12.8 %, found 76.5 → 85.4 %, system 39.4 → 48.8 %, false pipe 54.6 →
2.8 %, fixtures recall 71.4 → 57.1 % (one water closet lost); H2 (metric) scale 0/1 → 1/1, LF
+23.4 → −0.3 %, false pipe 2.2 → 0.6 %; H3 has no readable scale either way. `set_basic` half
size at 200 dpi with added noise and uneven lighting: false pipe 59.0 → 42.3 %, LF +19.0 →
+3.7 %, fittings 203 → 137 / 135 (still weak: the faint gray walls break up and grid bubbles do
not close, so the walls and grid lines of P1.0B / M1.0 remain). The same extended set at 170 dpi
with that noise is beyond the tracer before and after (no scale read on any sheet, about half
the pipe found); there the fixture tags fall from 56 / 41 % to 24 / 23 % precision / recall and
system from 43 to 33 %, while false pipe drops from 28 to 11 %.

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
being the vector copy read by the same code, itself not a manual takeoff).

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
