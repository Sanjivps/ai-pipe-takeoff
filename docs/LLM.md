# Claude vision assists: model routing and cost

The pipeline is geometric: vector PDFs are measured from their linework and text, scans are
traced and read with local OCR. Claude is an optional helper (enabled when `ANTHROPIC_API_KEY`
is set) for what geometry cannot see. Each assist is routed to the **cheapest model and effort
that proved good enough on the client's real drawings**. A failed or unsure answer is retried
once on the next model up.

## What leaves the server

When the AI is on (a key is set, `LLM_DISABLED` is not `1`, and the project's **Settings › AI
assist** is on), the server calls the Anthropic API (through the official `anthropic` Python
SDK, `api.anthropic.com` by default) **only while a drawing set is being analyzed** (an upload, or
**Analyze again** on a failed file), and only for the cases below. Re-analyzing a single sheet,
reviewing, editing, count-by-example, exports, the Compare tab and the health checks never call
it.

| When | Model | What is sent |
|---|---|---|
| A **scanned** sheet, or a vector sheet whose title block the parser read with low confidence (below 0.5) | Claude Haiku 5.5 (`claude-haiku-5-5`) | Two or three images of that sheet: the whole sheet reduced to 1,200 px on its long edge, and crops of its right-hand edge strip and (unless a right-hand title block was found alone) its bottom edge strip, where title blocks sit, each reduced to at most 1,568 px on its long edge |
| A **legend** sheet (or the cover, when the set has no legend sheet) on which the parser found no legend | Claude Opus 5.5 (`claude-opus-5-5`) | Up to 4 overlapping image tiles of the sheet's drawn area (frame and title block trimmed off), each at most 1,568 px, upsampled towards 220 dpi so small lettering stays legible |
| A **schedule** sheet on which the parser found no fixture rows with sizes | Claude Haiku 5.5 | Up to 6 image tiles of the sheet's drawn area, each at most 1,568 px |
| A piping section on a **specification** sheet that names a material the parser could not turn into rules | Claude Haiku 5.5 | Text only: that section's number, title and paragraphs (at most 6,000 characters), no image |

Each request also carries the same fixed instructions (a system prompt describing drawing
conventions, the list of piping systems and fixture types the app knows, and the task's
question and answer format). A title-block, legend or schedule request that fails or is judged
unsure is sent once more, unchanged, to the next model up (Haiku → Sonnet 5.5 → Opus 5.5); the
specification assist is not escalated.

**Not sent:** the original PDF or DXF file, other sheets, project and client names, file names,
user names or emails, pricing, the manual takeoffs, the Excel template, OCR text of plan sheets,
or anything about the takeoff. Images are PNG (JPEG if a tile would exceed 3.5 MB), rendered from
the drawing at the resolution the viewer uses. The images themselves are of course drawings of
the project: a title block names the project, its address and the design firm.

**Kept on the server:** each answer (the model's JSON, with the model name and token counts) is
cached in `$DATA_DIR/llm_cache/` so analyzing the same file again sends nothing; the images are
not stored there. The daily call count lives in `$DATA_DIR/llm_cache/usage/`. The key is never
logged; the log records each call's task, model, timing and token use, and the sheet image's
file name for tiled legend and schedule requests (`llm.*` events), never the images or the prompts.

**At Anthropic:** how API inputs and outputs are retained, and whether they may be used, is set
by the agreement of the Anthropic account whose key is configured: Anthropic's **Commercial
Terms of Service** and its privacy and data-retention documentation (on anthropic.com), plus
any data-retention arrangement that account owner has made with Anthropic. Read those before
turning the AI on for a client's drawings; this application adds no terms of its own.

**Spend caps:** at most `LLM_MAX_CALLS_PER_DOC` (40) requests per uploaded file and
`LLM_MAX_CALLS_PER_DAY` (300) per UTC day for the whole install; cached answers are free and
count against neither ([Spend limits](#spend-limits)).

**Turning it off:** set `LLM_DISABLED=1` (or leave `ANTHROPIC_API_KEY` empty) and restart; or
switch it off per project in **Settings › AI assist**. Nothing is sent then. Everything else
works: vector sets are read from their text and linework, outlined and scanned sheets with the
local OCR (which never leaves the server), legends, schedules and specifications with the
parsers. What is lost is only the fallback for sheets those parsers can't read: a scanned sheet
whose title block OCR misses keeps no sheet number until you type it (**Edit sheet details…**),
and a legend or schedule drawn as an image or in an unusual layout adds nothing to the system
names and fixture sizes. The *AI assist on / off* line at the foot of the account menu shows
the state; `GET /api/meta` gives the reason (`llm_reason`).

| Task (`app.pipeline.llm`) | What it does | Called by the pipeline |
|---|---|---|
| `classify_sheet` | Reads the title block: sheet number, title, discipline, sheet type, and whether to analyze the sheet | Every raster (scanned) sheet; vector sheets whose title block was read with confidence below 0.5 |
| `read_legend` | Reads a legend sheet: piping line types → system, abbreviations, symbols. Fills `Legend.system_aliases`, the label-token map the label parser uses | Sheets typed legend (the cover when the set has no legend sheet) on which the vector parse found no legend content |
| `read_schedule` | Reads fixture / equipment schedules: tag → fixture type and branch sizes (CW / HW / waste / vent) | Sheets typed schedule on which the vector parse found no rows with sizes |
| `review_labels` | Checks parsed pipe labels against the image: confirmed, corrected (size, system, (E)) or not a label | Not called yet (available to the review tools) |
| `classify_symbols` | Picks the fixture type of symbol crops | Not called yet (available to count-by-example) |
| `structure_spec` | Turns one specification section the parser could not structure into pipe material rules (text only, no image) | Piping sections on specification sheets that name a material but yield no rule (`specs.structure_with_llm`) |
| `describe_sheet_for_raster` | Lists pipe labels and fixture tags with positions on a raster sheet | Not called: scanned sheets are traced locally (`raster_extract.py`, geometry + local OCR, no AI) |

## Routing (defaults)

| Task | Model | Effort | Measured accuracy (client set) | $ per call | Why this one |
|---|---|---|---|---|---|
| `classify_sheet` | Claude Haiku 5.5 | low | 18/18 sheets: number, title, discipline, type and analyze flag all exact | $0.0004 | Same 100% as Sonnet and Opus at 1/20 and 1/40 of their cost |
| `read_schedule` | Claude Haiku 5.5 | low | 24/24 schedule cells | $0.0013 / tile | Same 100% as Sonnet and Opus |
| `read_legend` | Claude Opus 5.5 | low | 94% line types (98% and 90% in two runs), 97% codes, 0 invented systems | $0.10 / tile | Only model at ≥ 90% recall; Haiku and Sonnet stop at 78-84% |
| `review_labels` | Claude Sonnet 5.5 | low | 27/27 verdicts, in both runs | $0.008 (≈ 7 labels) | Ties Opus at half the price; Haiku misreads one label in both runs (96%) |
| `classify_symbols` | Claude Opus 5.5 | low | 22/22, in both runs | $0.023 (≤ 16 crops) | Sonnet 91% and Haiku 82% miss drawn symbols (tags are easy for all) |
| `structure_spec` | Claude Haiku 5.5 | low | not evaluated: the parser read every section of the synthetic and client specification sheets, so the assist has not run on them | ≈ $0.0004 (1-2k tokens in, ~0.3k out) | Text only; runs only for a piping section on a specification sheet that names a material the parser could not turn into rules (`app/pipeline/specs.py`). Off unless the AI is enabled; cached, inside the per-document budget and the daily cap |
| `describe_sheet_for_raster` | Claude Haiku 5.5 | medium | 64-80% recall of verified labels (3 runs) | $0.002 / tile | Best recall of all models (Opus 48%, Sonnet 40%); raster detection is outside the MVP |

**Escalation** (on by default, `LLM_ESCALATE`): when an answer fails (refusal, unparseable
or truncated JSON, API error after retries) or the task's check rejects it, the same request
is repeated once on the next tier (Haiku → Sonnet → Opus; Opus is the top). Checks:
`classify_sheet` — no plausible sheet number, or confidence below `LLM_ESCALATE_BELOW`
(0.6); `read_schedule` — more than a fifth of the sizes unreadable; `review_labels` /
`classify_symbols` — an answer missing, below the confidence bar, or "unreadable". The
stronger answer is kept when it has one. Every escalation is logged
(`llm.escalate from_model=… to_model=… reason=…`) and costs one unit of the per-document
call budget. On the eval set no default route needed to escalate (correct Haiku title-block
answers report 0.8-0.97 confidence; Sonnet's review answers 0.85+).

**Refusals.** Opus and Sonnet requests carry server-side fallbacks (`fallbacks: "default"`).
Haiku 5.5 has no server-side fallback, so a Haiku refusal escalates to Sonnet instead.

**Cache.** Answers are cached on disk by model, effort, prompt, schema and image bytes, so
re-analysing a document costs nothing and an escalated answer never shadows the cheaper
tier's entry.

## Cost per project

Measured by replaying the orchestrator's calls on the client's 18-sheet set with the default
routing (`eval_llm_models.py --tasks project --routed`):

| Calls | Sheets | Requests | Cost |
|---|---|---|---|
| `classify_sheet` (Haiku) | 18 | 18 | $0.007 |
| `read_legend` (Opus), legend sheet | 1 | 4 tiles | $0.34 |
| `read_legend` (Opus), 3 sheets typed schedule | 3 | 12 tiles | $0.21 |
| `read_schedule` (Haiku) | 3 | 6 tiles | $0.005 |
| **Total** | 18 | 40 | **$0.56** (90 s of model time) |

The previous defaults (Opus on every task, medium effort for legends and schedules, the old
tiling) come to about **$1.80 per project** from the same per-call measurements. With the legend pass limited
to legend and cover sheets (schedule sheets rarely contain legends; they still get
`read_schedule`) the total drops to **$0.35**. Vector sets cost less: their title blocks and
most legends are parsed from the PDF text, so `classify_sheet` and `read_legend` run only
where the parser comes up short. The per-document budget (`LLM_MAX_CALLS_PER_DOC`, 40) caps
the worst case.

## Spend limits

Two caps bound what the assists can spend; cached answers count against neither.

| Cap | Default | Scope | When reached |
|---|---|---|---|
| `LLM_MAX_CALLS_PER_DOC` | `40` | API requests for one uploaded document (one analysis run) | the remaining assists of that document return their empty result |
| `LLM_MAX_CALLS_PER_DAY` | `300` | API requests by the whole install per UTC day | every assist returns its empty result until 00:00 UTC |

The daily count lives on disk, next to the response cache, as a one-number text file per UTC
day (`$DATA_DIR/llm_cache/usage/calls_YYYY-MM-DD.txt`), so it survives restarts and is shared
by worker threads (a thread lock) and processes (an advisory file lock). Both caps are checked
before a request is sent; a request the daily cap refuses does not use up the document's
budget. Reaching either cap is logged once (`llm: daily AI call cap reached …`, event
`llm.daily_cap`) and is never an error: the analysis carries on exactly as with the AI off
(the geometric pipeline, then the manual tools). At the measured worst case of 40 requests per
project the default allows about seven fully AI-assisted projects a day, roughly $4; raise it
for a busy team, set `-1` for no daily limit or `0` for cached answers only. If the counter
cannot be written (read-only disk) the daily cap is not enforced and that is logged once; the
per-document budget still applies.

`GET /api/meta` reports why the assists are off (`llm_reason`): `no_key` (no
`ANTHROPIC_API_KEY`), `disabled_by_server` (`LLM_DISABLED=1`) or `key_rejected` (the API
answered 401/403 to this key since the server started). It is bookkeeping only: `/meta`
never calls the API.

## Overrides

Resolved per call: process environment → `backend/.env` → `app.config` → default.

| Variable | Default | Meaning |
|---|---|---|
| `LLM_MODEL_<TASK>` | table above | Model for one task. `<TASK>`: `CLASSIFY`, `LEGEND`, `SCHEDULE`, `SYMBOLS`, `REVIEW`, `RASTER` (`structure_spec` always uses Haiku 5.5 at low effort) |
| `LLM_EFFORT_<TASK>` | table above | Effort for one task: `low`, `medium`, `high`, `xhigh`, `max` |
| `LLM_MODEL` | unset | One model for every task **without** its own `LLM_MODEL_<TASK>`. Overrides the measured routing (a warning is logged); leave it unset |
| `LLM_EFFORT` | unset | Effort for every task without its own `LLM_EFFORT_<TASK>` |
| `LLM_ESCALATE` | `1` | `0` turns escalation off |
| `LLM_ESCALATE_BELOW` | `0.6` | Confidence below which an answer is escalated |
| `LLM_LEGEND_DPI` | `220` | Effective dpi legend sheets are upsampled towards (at most 1.6x, at most 4 tiles); `130` turns upsampling off |
| `LLM_FALLBACKS` | `1` | Server-side refusal fallbacks on Opus / Sonnet |
| `LLM_DISABLED`, `LLM_MAX_CALLS_PER_DOC`, `LLM_MAX_CALLS_PER_DAY`, `LLM_CACHE`, `LLM_CACHE_DIR`, `LLM_TIMEOUT_S`, `LLM_MAX_RETRIES`, `LLM_TILE_MAX_PX`, `LLM_MAX_TILES`, `LLM_CONCURRENCY` | see `llm.py` | Operational settings |

Example: `LLM_MODEL_LEGEND=claude-sonnet-5-5 LLM_EFFORT_LEGEND=medium` trades legend recall
for a lower bill.

## How the routing was chosen

**Data.** The client's real MEP set: 18 sheets, raster only (one 2890×1870 grayscale scan per
11×17 page, a half-size print of a 22×34 set), rendered at 150 dpi exactly as the pipeline
does. Half-size scans are the hardest legibility case: legend text is about 5 px tall.
Nothing derived from the set is committed; the truth file, renders and raw answers stay in
the gitignored `backend/data/llm_eval/`.

**Ground truth**, built by reading high-zoom crops of the native scans (never from a model's
output):

| Task | Truth | Scored |
|---|---|---|
| `classify_sheet` | Number, title, discipline, sheet type (two accepted where the sheet is genuinely mixed) and analyze flag of all 18 sheets | Exact sheet number, normalised title, discipline, type, analyze |
| `read_schedule` | Every cell of the fixture branch connection schedule on P2.0 (6 fixtures × CW / HW / waste / vent, blanks included) | Per cell, on the merged pipeline output |
| `read_legend` | All 72 rows of the MP1.0 piping line-type legend (49 map to a system code; steam, medical gas, fuel oil, fire protection… map to none) and 37 single-meaning piping abbreviations / line codes | Line-type recall (correct system), code recall (correct meaning, in the abbreviations or as a line-sample code), and hallucinated systems: a wrong system, a system for a row that has none, a line type that is not on the sheet, or a pipe-label alias the sheet does not support |
| `review_labels` | 27 regions on P1.0A / P1.0B / P1.1: 25 pipe labels plus 2 look-alikes (`(E)FCO`, `(E)WM`); 15 fed a deliberately wrong parse (size, system, (E) flag, dropped digit) | Verdict (confirmed / corrected with the right values / not a label) |
| `classify_symbols` | 22 crops from P1.1: 18 tags (WC, LV, FD, WCO, EWC, SINK, JS, WH, ET, HU, TMV, TP, DCV, RP, TS, WHA) and 4 drawn symbols (water closet, lavatory, floor drain, water heater) | Answer in the accepted fixture types (RP: pump or backflow preventer) |
| `describe_sheet_for_raster` | The 25 verified labels above | Recall: same size, system and (E) within 3% of the sheet of the true position (precision is not measured) |

**Runs.** Every task with Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 at effort `low` and
`medium` through the production code paths, with the response cache bypassed (a fresh
directory per run) and escalation off. Combinations were skipped where a cheaper model was
already at 100% (classify, schedule) or where a measured result made them pointless (Opus
medium on legends: worse recall than low at 3.6x the cost, and it overflowed 16K output
tokens; measured before the tiling fix below). Close calls were run twice. Cost is computed from `response.usage` at
$0.10 / $0.50 (Haiku), $2 / $10 (Sonnet) and $4 / $20 (Opus) per million input / output
tokens, with prompt-cache writes at 1.25x and reads at 0.1x. Total eval spend: $4.88.

**Rule.** For each task: the cheapest model + effort whose accuracy is within about one point
of the best and meets the floor — sheet numbers ≥ 95%, schedule cells ≥ 97%, legend recall
≥ 90% with no hallucinated system, review verdicts ≥ 90%, symbols ≥ 90%. With 22-27 items a
single item is 4-5 points, so ties within one item were repeated before deciding.

## Results

Latency is per request; legend and schedule sheets send their tiles in parallel.

### classify_sheet — 18 sheets

| Model | Effort | Sheet no. | Title | Discipline | Type | Analyze | ms / call | $ / call | $ / 18 sheets |
|---|---|---|---|---|---|---|---|---|---|
| **Haiku 5.5** | **low** | **100%** | **100%** | **100%** | **100%** | **100%** | **1,944** | **0.0004** | **0.007** |
| Haiku 5.5 | medium | 100% | 100% | 100% | 100% | 100% | 1,911 | 0.0004 | 0.007 |
| Sonnet 5.5 | low | 100% | 100% | 100% | 100% | 100% | 2,396 | 0.0085 | 0.15 |
| Opus 5.5 | low | 100% | 100% | 100% | 100% | 100% | 2,848 | 0.0168 | 0.30 |

### read_schedule — 24 cells (2 tiles per sheet)

| Model | Effort | Cells | ms / call | $ / call | $ / sheet |
|---|---|---|---|---|---|
| **Haiku 5.5** | **low** | **100%** | **6,452** | **0.0013** | **0.003** |
| Haiku 5.5 | medium | 100% | 7,992 | 0.0014 | 0.003 |
| Sonnet 5.5 | low | 100% | 8,651 | 0.029 | 0.058 |
| Opus 5.5 | low | 100% | 11,026 | 0.056 | 0.113 |

### read_legend — MP1.0, 4 tiles at ~220 dpi

| Model | Effort | Line types | Codes | Hallucinated systems | ms / call | Output tok / call | $ / call | $ / legend sheet |
|---|---|---|---|---|---|---|---|---|
| Haiku 5.5 | low | 84% | 70% | 0 | 28,199 | 7,718 | 0.004 | 0.017 |
| Haiku 5.5 | medium | 78% | 89% | 0 | 63,920 | 14,756 | 0.008 | 0.039 |
| Sonnet 5.5 | low | 82% | 65% | 0 | 13,219 | 2,390 | 0.039 | 0.157 |
| Sonnet 5.5 | medium | 84% | 70% | 0 | 18,031 | 3,422 | 0.041 | 0.164 |
| **Opus 5.5** | **low** | **98% / 90%** | **97% / 97%** | **0 / 0** | **24,346** | **3,518** | **0.101** | **0.40** |

### review_labels — 27 regions, 15 with corrupted parses (two runs each)

| Model | Effort | Verdicts | ms / call | $ / call | $ / 100 labels |
|---|---|---|---|---|---|
| Haiku 5.5 | low | 93% / 93% | 3,610 | 0.0005 | 0.008 |
| Haiku 5.5 | medium | 96% / 96% | 5,322 | 0.0007 | 0.010 |
| **Sonnet 5.5** | **low** | **100% / 100%** | **3,212** | **0.0085** | **0.13** |
| Sonnet 5.5 | medium | 96% / 96% | 2,864 | 0.0070 | 0.10 |
| Opus 5.5 | low | 100% / 100% | 4,500 | 0.017 | 0.25 |
| Opus 5.5 | medium | 100% | 4,681 | 0.015 | 0.22 |

### classify_symbols — 22 crops (two runs each)

| Model | Effort | Accuracy | ms / call | $ / call | $ / 100 crops |
|---|---|---|---|---|---|
| Haiku 5.5 | low | 82% / 82% | 3,437 | 0.0006 | 0.005 |
| Haiku 5.5 | medium | 82% / 82% | 4,004 | 0.0006 | 0.005 |
| Sonnet 5.5 | low | 91% / 91% | 2,504 | 0.012 | 0.11 |
| Sonnet 5.5 | medium | 91% / 91% | 2,990 | 0.012 | 0.11 |
| **Opus 5.5** | **low** | **100% / 100%** | **3,710** | **0.023** | **0.21** |
| Opus 5.5 | medium | 95% | 3,557 | 0.023 | 0.21 |

### describe_sheet_for_raster — recall of 25 verified labels on 3 plan sheets

| Model | Effort | Recall | ms / call | $ / call | $ / sheet |
|---|---|---|---|---|---|
| Haiku 5.5 | low | 44% / 68% | 10,500 | 0.0016 | 0.003 |
| **Haiku 5.5** | **medium** | **64% / 64% / 80%** | **14,594** | **0.0020** | **0.003** |
| Sonnet 5.5 | low | 40% | 8,037 | 0.019 | 0.032 |
| Opus 5.5 | low | 48% | 12,229 | 0.047 | 0.078 |

## What we learned

* **Low effort is enough.** Medium effort did not improve Sonnet or Opus on any task (one
  more legend row at most) and costs more; it only helped Haiku on reading-heavy work
  (review labels, raster labels).
* **Image preparation mattered more than the model for legends.** Tiles used to span the
  drawing frame, so a legend filling the right half of a sheet was sent as two half-blank
  tiles at 142 dpi. Trimming to the drawn content and upsampling legend sheets to ~220 dpi
  raised Opus-low line-type recall from 0% (it declined to read 5-px text) to 90-98% and
  Haiku-low from 53% to 84%; the legend route now costs $0.40 per legend sheet instead of
  the $0.73 Opus-medium cost under the old tiling. Without upsampling, Haiku also
  "corrected" codes from convention (reported `CHWS` / `CWS` where the sheet prints `CWS` /
  `CS`), which maps chilled-water lines to condenser water; at ~220 dpi it reads them as
  printed. Schedules and title blocks read perfectly without it.
* **Sonnet 5.5 is not a middle ground for long extractions.** On the legend it matched
  Haiku's recall (82-84%) at ten times Haiku's price, and before the tiling fix it returned
  only 7-18 of the 49 mapped rows at either effort despite the "every row" instruction. It
  is the best value for label review.
* **Drawn symbols need Opus.** All models read tag text in ovals; only Opus named the
  floor-drain grate, water-closet and lavatory outlines and the water-heater circle.
* **Haiku 5.5 supports everything the assists use** (image input, `output_config.format`
  structured outputs, `output_config.effort`); only server-side refusal fallbacks are
  missing, which escalation covers.

## Limits of this evaluation

* One project, scanned at half size: the hardest legibility case. Vector sets render text
  crisply at full size, so these routes should hold or improve there; confirm on the next
  client set before relying on cheaper legend routes.
* Small truth sets (24 cells, 27 labels, 22 symbols, 49 mapped line types): one item is
  4-5 points. Close calls were repeated; differences of one item are noise.
* `describe_sheet_for_raster` precision is not measured, and 64-80% recall is not good
  enough for automatic takeoff, so it is not used: scanned sheets are traced locally
  (`raster_extract.py`, local OCR) and every item on them goes to review (docs/SCANNED.md).
* Prices are list prices for prompts under 100K tokens (Haiku's higher rate card above
  that never applies to these requests).

## Re-running

```bash
cd backend
# truth file format: see the docstring of scripts/eval_llm_models.py (keep it in data/llm_eval/)
.venv/bin/python scripts/eval_llm_models.py --pdf ../samples/<set>.pdf --truth data/llm_eval/truth.json \
    --tasks classify,schedule,legend,review,symbols,raster --models haiku,sonnet,opus --efforts low,medium \
    --cap 8 --dry-run                                        # plan + cost estimate
.venv/bin/python scripts/eval_llm_models.py ... --cap 8      # appends to data/llm_eval/results.json, resumable
.venv/bin/python scripts/eval_llm_models.py --tasks project --routed   # shipped routing, cost per project
.venv/bin/python scripts/eval_llm_models.py --report         # tables
```

Then update `DEFAULT_ROUTES` in `backend/app/pipeline/llm.py` and this page.
