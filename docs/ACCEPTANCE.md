# Production acceptance checklist

A template for agreeing, with the client, when the takeoff is good enough for production
use (scope section 4, *Accuracy, validation and acceptance*). No accuracy figure is promised
before testing: the thresholds below are **proposals**, to be confirmed or changed with the
estimators after the Phase 1 comparison on representative drawings, then measured again
during the Phase 3 pilot.

Every quantitative criterion is measured by the app itself: the **Compare** tab of a project
(and its *Comparison report* and *Comparison* workbook) compares the automatic takeoff with
an estimator-completed manual takeoff of the same sheets. The `id` column below is the id of
the check in the comparison (`GET /api/benchmarks/{id}/comparison` → `acceptance`).

## 1. What the client provides

| Input | Why |
|---|---|
| Representative drawing sets (PDF, ideally CAD-exported; DWG/DXF if available) | What the tool is validated on |
| A completed manual takeoff **for the same sheets** (their Excel/CSV, any layout) | The reference the takeoff is compared with |
| The systems, components and mechanical elements in scope | Decides which rows count |
| Their estimating software name and an example Excel/report | Export formatting |
| An estimator's time to review output and agree the thresholds | Sign-off |

## 2. How a validation run is done

1. Create a project, upload the drawing set and let it analyze.
2. Review the sheets as an estimator normally would (fix flagged items, confirm or calibrate
   scales, check the sheets left out of the takeoff and why, enter the job's heights for
   vertical pipe, draw what was missed). The change history records the effort.
3. On **Compare**, upload the manual takeoff. Check the columns it was read with
   (*Check columns*); every row that is not compared is listed with its reason (subtotals,
   insulation, hangers, labor …).
4. Read the lines marked **Only in manual**, **Only in takeoff**, **Over** and **Under**.
   Open each one on the drawing (traceability) and decide who is right: a detection miss,
   a false positive, or a manual-takeoff error. Correct the drawing side if needed; the
   comparison updates at once.
5. Export the **Comparison** workbook and the **Comparison report** (the Milestone 1
   feasibility deliverable); fill in the *Result* column below from the report's checklist
   section.

Run it on at least two sets (one of each drawing style the client receives), before review
(raw detection) and after review (what the estimator exports).

## 3. Criteria

Row tolerances decide each row's status (default: pipe ±5 % or ±1 LF for whole-foot
rounding, counts exact; *Tolerances* in the Compare tab). The thresholds below apply to
the totals.

### A. Quantities (measured against the manual takeoff)

| id | Criterion | How it is measured | Proposed threshold | Agreed threshold | Result |
|---|---|---|---|---|---|
| `total_lf` | Total pipe length | Sum of pipe LF, same sheets, new work (existing only when the manual takeoff lists it) | within ±3 % | | |
| `system_lf` | Pipe length per system | LF per system (sanitary, vent, storm, CW, HW, HWR, gas, condensate, hydronic …) | every system within ±5 % (or ±1 LF) | | |
| `size_lf` | Pipe length per system and size | LF per system and nominal size; sizes under 10 LF left out | every size within ±10 % | | |
| `fittings` | Fitting counts per type | Elbows, tees, wyes, reducers … per type, all sizes together | every type within ±10 % | | |
| `fixtures` | Fixture and equipment counts | Per fixture type (WC, LAV, FD, WH …) | exact | | |
| `valves` | Valve counts | Valves and in-line components found on the pipes, per size | exact, or listed as a known limitation | | |
| — | Vertical pipe | LF per system and size of risers, stacks and drops (compared only when the manual takeoff lists vertical pipe), with the job's heights entered in Settings | to agree (no line still *height assumed*) | | |

### B. Behaviour

| id | Criterion | How it is measured | Proposed threshold | Agreed threshold | Result |
|---|---|---|---|---|---|
| `no_invention` | No invented quantities | Every line *Only in takeoff* is opened on its sheet and confirmed or deleted | all confirmed | | |
| `flags` | Uncertainty is flagged, not guessed | Items with inferred sizes, unknown systems or low confidence appear in the review queue; spot-check that the rows that differed were flagged | the differences were flagged | | |
| — | Traceability | Every comparison row and takeoff line opens its items on the drawing (*Show on drawing*) | 100 % of lines | | |
| `manual_read` | Manual takeoff fully accounted for | Every spreadsheet line is compared or carries a stated reason | no line *Not recognized* | | |

### C. Effort

| id | Criterion | How it is measured | Proposed threshold | Agreed threshold | Result |
|---|---|---|---|---|---|
| `review_time` | Review and correction time per plan sheet | Active time between the estimator's recorded changes on each sheet (breaks over 5 min left out) | ≤ 15 min per sheet | | |
| — | Corrections per sheet | Items added, edited, deleted per sheet (Correction effort) | to record | | |
| — | Time per project vs. manual | Wall-clock time for the whole set, from upload to approved export, vs. the current 2–3 days | to agree | | |

### D. Drawing intake (recorded per sheet in the report's *Drawing set* section)

| Criterion | How it is measured | Proposed threshold | Agreed threshold | Result |
|---|---|---|---|---|
| Sheet classification | Sheet number, title, discipline and type read from the title block | every plumbing / mechanical plan found | | |
| Scale | Scale read from the note or measured from dimensions; a reduced print read at its true reduction from the paper outline, or assumed half size and flagged; otherwise the sheet is flagged for calibration | no plan sheet measured with a wrong scale unflagged | | |
| Sheet scope | Sheets stamped or noted as reference, landlord or by-others work, or drawn as existing on another sheet, start out of the takeoff with the reason; scope sheets stay in | every out-of-scope sheet out, every scope sheet in (after review) | | |
| Drawing characteristics | Vector / scanned / outlined text per sheet | recorded for every sheet | | |
| Repeated details | Riser diagrams, details, enlarged-plan areas and the strip beyond a matchline are not counted twice | no double counting | | |

### E. Exports and scope

| Criterion | How it is measured | Proposed threshold | Agreed threshold | Result |
|---|---|---|---|---|
| Exports | Excel, CSV and marked-up PDF with source references (sheet per quantity) | all three open in the client's tools | | |
| Format | Excel export follows the client's template | template accepted | | |
| Exclusions | Sprinklers, electrical, ductwork, pricing and labor are not part of the takeoff | confirmed | | |

## 4. Known limitations to state with the results

The comparison report lists the ones that apply to each set. State these with the results
as they apply:

- **Scanned sheets** are traced automatically and every item on them goes to review; at low
  resolution (under about 200 dpi, half-size prints) detection is a starting point, not a
  takeoff. `SCAN_DETECTION=0` leaves scans to the manual tools.
- **Outlined or stroked text** ("Print to PDF", SHX fonts without a text layer) is read with the
  local OCR; check sizes, tags and scale notes on those sheets.
- **Reduced prints** without a paper outline are assumed half size at low confidence; every
  sheet's scale is confirmed against a dimension.
- **Valves and in-line components** are found on the pipes where they are drawn as symbols;
  valves shown only in a schedule or a detail are not counted.
- **Materials** come from the pipe's label, then the specification rules (below grade where
  the legend's below-floor line type, an underground plan or the lowest floor says so), then
  the project's material table.
- **Vertical pipe** on one-storey jobs is worked out from heights (Settings, notes on the
  drawings, a rough-in table), never from the drawing; lines still *height assumed* are
  estimates.
- **Couplings and hangers** are calculated from length, fittings and per-material rules, not
  counted.

The report's own *Limitations* section is generated by the app and may still carry older
wording; use this list where they differ.

## 5. Sign-off

| | Name | Date | Signature |
|---|---|---|---|
| Client estimator | | | |
| Client sponsor | | | |
| Developer | | | |

Thresholds agreed here are entered in the Compare tab (**Acceptance checklist** › **Edit
thresholds**, stored as the comparison settings `settings.accept_*` of
`PATCH /api/benchmarks/{id}`), so the report measures every later project against the same
numbers.
