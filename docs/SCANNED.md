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
| `set_raster` (11x17 half size, ~170 dpi JPEG) | 93.8% | 91.3% | 77.1% | 4/4 | 92.7% / 80.9% | +0.2% | 187 / 135 | 7/7, 6/7, 7/7 |
| same, before the background step | 95.9% | 93.4% | 77.6% | 4/4 | 92.7% / 80.9% | +93.8% | 386 / 135 | 7/7, 6/7, 7/7 |
| `set_basic` rasterized at 300 dpi, full size (scratch only) | 96.6% | 96.5% | 92.2% | 4/4 | 100% / 100% | −0.7% | 166 / 135 | 7/7, 5/7, 6/7 |
| same, before the background step | 96.3% | 95.9% | 92.0% | 4/4 | 97.9% / 97.9% | +7.2% | 354 / 135 | 7/7, 5/7, 6/7 |

False pipe (detected LF on no truth pipe, share of the truth LF): `set_raster` 98.5 % → 6.8 %,
300 dpi 11.3 % → 3.1 %. Per sheet on `set_raster`: P1.0A −4.0 % LF / 90.2 % found, P1.0B
−0.4 % / 97.2 %, P1.1 (enlarged restroom plan) +12.7 % / 87.6 %, M1.0 (ductwork) +6.4 % / 99.8 %.

Read: on a scan most pipe is found and most of it gets the right system, and the sizes follow
the labels the OCR can read. The scale notes are read and the half-size print is recognized.
Before the background step the weak point was **extra linework taken for pipe**: at 170 dpi,
walls, grid lines, ductwork and fixture outlines are drawn with pens that cannot be told apart
from thin pipe by line weight. Setting them aside by shape brings the total LF to within a few
percent of the truth for a 2 point loss of recall: short hot / cold branch pairs dropping to a
fixture look like wall stubs, and curved fixture outlines on the enlarged plan (bowls, basins)
that do not close still pass for pipe. At 300 dpi the same set is within 1 % LF, sizes 92 %.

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
