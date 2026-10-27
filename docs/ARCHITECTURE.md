# Architecture

AI-assisted quantity takeoff for plumbing & mechanical **piping** drawings.
Upload a PDF set → sheets are classified → pipes are traced, sized and classified by
system → fittings and fixtures are counted → the estimator reviews/corrects on the
drawing → takeoff is computed → export CSV / Excel / marked-up PDF.

Scope: **vector PDFs** (CAD exports) first. Raster (scanned / flattened) pages are traced
by a raster front-end (`raster_extract.py`) into the same `PageData` (segments, closed
shapes, OCR text), so everything downstream runs unchanged; their detections are flagged
for review. Manual takeoff tools (calibrate, draw pipe, count) work on every sheet.

## Stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (SQLite, or PostgreSQL via `DATABASE_URL`), PDFium via `pypdfium2` (page content, text, rendering) + `pikepdf` (PDF structure, writing), `ezdxf` + matplotlib (DXF / DWG intake; DWG converted by `tools/dwg2dxf`, .NET 10 + ACadSharp), numpy, scipy, shapely, opencv-headless, openpyxl — every dependency permissively licensed, see [Licensing](#licensing) |
| Local OCR | RapidOCR with the PP-OCR models bundled in its wheel, on onnxruntime; nothing leaves the server. Reads "Print to PDF" sheets whose text is drawn as outlines, and scanned sheets |
| Symbol detector | optional ONNX model run on onnxruntime (`symbol_detector.py`), off until a model file is installed; trained offline with PyTorch (`backend/detector`, training only) — see docs/DETECTOR.md |
| Vision LLM | Anthropic Claude (`anthropic` SDK), optional — enabled when `ANTHROPIC_API_KEY` is set |
| Jobs | In-process worker thread pool (`WORKERS` documents at once), job rows in DB, polled by the UI; OCR and scanned-page tracing on one shared pool of `OCR_WORKERS` processes; count-by-example over a project as a job of its own |
| Frontend | React 18 + TypeScript + Vite, Tailwind CSS, React Router, TanStack Query; SVG overlay viewer |
| Packaging | one Docker image (FastAPI serves the API and the built SPA on :8000) via `docker compose up`; `make dev` for development; production kit in `deploy/` + `docker-compose.prod.yml` (Caddy HTTPS, nightly backups, health checks) |
| Operations | JSON logs with request ids, deep health check (`GET /api/health?deep=1`), Prometheus metrics (`GET /api/metrics`, `app/metrics.py`), optional Sentry (`app/observability.py`, `services/health.py`); runbook docs/OPERATIONS.md |
| CI | GitHub Actions (`.github/workflows/ci.yml`): backend tests, accuracy gate against `backend/scripts/accuracy_baseline.json`, frontend checks and build, licence policy, Docker image + deploy kit validation; Dependabot update PRs |
| Access | single-user by default (answers only on `localhost`, published on `127.0.0.1`); a hosted install turns on user accounts (`AUTH_REQUIRED`; roles admin / estimator / viewer, server-side sessions in an HttpOnly cookie, Argon2id passwords), sets `ALLOWED_HOSTS` and runs behind an HTTPS proxy — see docs/DEPLOYMENT.md. The legacy shared `APP_PASSWORD` (HTTP Basic) applies only while no account exists |

## Coordinate convention (critical)

All geometry everywhere (pipeline, DB, API, UI) is in **display-space PDF points**: origin
top-left of the page as displayed (after `/Rotate`), y down, 1 unit = 1/72 inch. The PDF
engine (`pipeline/pdf_engine.py`) returns drawings/text in *unrotated* space (top-left of
the visible page box, y down) — `pipeline/pdf_extract.py` transforms every point by the
page's `rotation_matrix`. The rendered sheet PNG at `dpi` maps by `px = pt * dpi/72`.
The UI overlay is an `<svg viewBox="0 0 {width} {height}">` with the sheet image stretched
to the full viewBox, so items are drawn in points directly. Zoomed in past the image's
resolution (the viewer goes to 1600%), the viewer draws a sharp close-up of the visible part
over it: `GET /api/sheets/{id}/image/region?x&y&w&h&dpi` (200-1200 dpi, at most 16 MP) renders
that rectangle from `source.pdf` in a reader process (`services/sheet_region.py`,
`pipeline/sheet_render.py`; two at a time, recent ones kept in memory); `frontend/.../lib/closeUp.ts`
picks the rectangle and resolution.

Lengths: `length_ft = polyline_length_pt / pts_per_ft` where `pts_per_ft` comes from the
view's scale (e.g. `1/4" = 1'-0"` → 0.25 in × 72 = 18 pt per ft). NTS views (isometric
risers, details) have no length.

## Data flow

```
upload PDF ─► upload check (page count, password) in a short-lived child process
           ─► documents row + job ─► worker thread: orchestrator.analyze_document()
  1. pdf_extract.extract_document(..., keep_geometry=False, page_hook=…)
                                         runs in the job's reader process (app/sandbox.py
                                           Worker, PAGE_TIMEOUT_S per sheet, READER_MEMORY_MB);
                                           a sheet that crashes, hangs or floods it is shown
                                           blank with a warning and the reader restarts
                                         → geometry-free PageData stubs (+ PNG renders, the
                                           page cache cache/page_NNN.json.gz, PageData.warnings);
                                           sheet rows created at once. Every later step loads
                                           ONE page's geometry from the cache (load_page), so
                                           memory does not grow with the size of the set
     ocr_text.PageReader.hook            (the page hook) a vector page whose text is drawn as
                                           glyph outlines ("Print to PDF") gets its text back
                                           via local OCR (recover_drawn_text), one whose text is
                                           single-stroke SHX linework likewise
                                           (stroke_text.recover_stroked_text); a scanned page is
                                           traced (raster_extract.trace_raster_page). Pages are
                                           read on OCR_WORKERS worker processes (a sandbox
                                           WorkerPool, OCR_PAGE_TIMEOUT_S per sheet) while
                                           extraction goes on and written back to the page cache;
                                           the outlines / strokes it replaces leave the geometry
  2. sheet_meta.analyze_sheet_meta()     → sheet number / title / discipline / type
     (+ llm.classify_sheet only for scans / unreadable title blocks)
     notes.read_sheet_text()             → general / keyed notes + keyed-note markers, and on
                                           specification sheets the CSI sections and material
                                           rules (specs.parse_specs) → sheets.meta notes / specs
     risers.find_levels() / find_diagram_labels() → floor elevations, riser-diagram tag → label
  3. legend.build_legend() per page, merged → abbreviations, line types, symbols, schedule tags
     (+ llm.read_legend / llm.read_schedule ONLY on legend / schedule sheets the vector
      parser found nothing on; drawn schedule rows always win)
     fixtures.build_symbol_library(legend, pages) — once per document
  4. per analyzable sheet (vector, plumbing/mechanical plan / enlarged plan / riser):
       scale_views.detect_views()        → viewports with their own scale (plan 1/4", riser NTS…),
                                           cross-checked against dimension strings
       scale_views.primary_scale()       → sheet scale; no note at all → infer_scale_from_dimensions()
                                           (source "measured", with a warning)
       labels.find_pipe_labels()         → '2"V', '(E)4"S', '1/2"HWR' with positions
       fixtures.find_fixture_tags()      → '(WC)', '(FD)', 'P-1' tags
       pipe_network.detect_pipes()       → pipe polylines + system + size, fittings (+ existing),
                                           style stats
       fixtures.detect_fixtures(..., symbol_library=…) → fixtures (tags + legend symbols)
       materials.annotate_pipes()        → the material a pipe's own label names (pipe meta)
       schedule_check.check_connections() → labelled branches vs the fixture connection schedule;
                                           mismatches flagged for review (size kept)
       components.detect_components()    → valves / unions / strainers / P/T ports ON the pipes
                                           (fittings with the pipe's system and size)
       risers.find_riser_marks()         → riser fittings (UP / DN / VTR, tag, level)
     a scanned sheet goes through the same analyze_page() on raster_extract.as_vector(page),
     then raster_extract.add_detected_symbols() (only with a detector model installed) and
     raster_extract.adjust_analysis() (every item below the review bar)
  5. persist → sheets / pipes / fittings / fixtures rows (sheet by sheet; UI fills in live)
  6. services/label_check.apply_document() → the cross-sheet label check (pipeline.reconcile):
                                           each sheet's plan labels (system, size, load) against
                                           the existing (E) labels of the other sheets of the same
                                           area (grid intersection / matchline); a sheet copying
                                           existing work starts out of the takeoff, repeated runs
                                           go to review (also after a re-analysis)
UI review/edit ─► REST CRUD ─► services/takeoff.build: spec_materials.prepare_takeoff (materials)
              ─► takeoff.compute.build_takeoff() (+ takeoff.vertical: vertical pipe per riser,
                 couplings per material rule) ─► exports
```

Vision-LLM assists run only when `llm.is_available()` (API key set, `LLM_DISABLED` not 1,
key not rejected) and the project's `use_llm` setting is on, inside
`llm.document_budget(document_id)` and under the install-wide daily cap
(`LLM_MAX_CALLS_PER_DAY`, counted on disk). On a clean vector set no AI call is made at all;
see `docs/LLM.md` for models, cost and spend limits. `llm.unavailable_reason()` feeds
`Meta.llm_reason` without calling the API.

Scanned (raster) pages are traced from the image (`raster_extract`; `SCAN_DETECTION`):
a traced page keeps `is_raster` and gets `has_vector`, is analyzed through
`raster_extract.as_vector()`, every detection's confidence is capped below the review bar
(`adjust_analysis`) and the sheet says "Detected from a scanned image — check sizes and
runs". When a trained `symbol_detector` module is installed, its fixtures / inline
components are added (`add_detected_symbols`). A scan that cannot be traced is flagged
("This is an image-only (scanned) sheet …"), gets its sheet number / title from the LLM
when enabled, and stays **included** in the takeoff for manual work (unless known to be a
cover / legend / schedule / specs or non-piping discipline). A scanned page of a half-size format (11x17, 12x18, 15x21) starts
with a `scale.warning` asking for a calibration (`persistence.new_sheet_from_page`).

Every sheet warning and job message is a plain sentence for the estimator that says what to
do next; exception types and other technical detail go to the server log only (a failed
detector step becomes "Automatic analysis could not finish <step> on this sheet …").

**Abuse limits.** Uploads are refused above `MAX_UPLOAD_MB` (streamed, 413) and above
`MAX_PAGES` pages (page tree only, read at upload in a short-lived child process with
`UPLOAD_CHECK_TIMEOUT_S` / `UPLOAD_CHECK_MEMORY_MB`, 413; a file that crashes or hangs it is
refused with 422). Pages are
processed one at a time; a page with more than `MAX_DRAWINGS_PER_PAGE` drawing items or
`MAX_SEGMENTS_PER_PAGE` segments keeps no geometry and goes to the manual tools, a page with
more than `MAX_TEXTS_PER_PAGE` text spans keeps the first ones (both with a sheet warning),
and huge pages are rendered at a lower dpi (`MAX_RENDER_PIXELS`). None of these fails the job.

**Reader processes** (`app/sandbox.py`, docs/OPERATIONS.md › 4.10). The server process never
opens an uploaded PDF: PDFium, qpdf and the OCR run in spawned children with a wall-clock
limit, a resident-memory watch (`READER_MEMORY_MB`, at most 3/4 of the container's memory),
an address-space cap on Linux (`READER_ADDRESS_SPACE_MB`), no core dumps and
`oom_score_adj=1000`: `run_isolated` for one call (upload check), `Prestarted` for one call in a
child started ahead of it (marked-up PDF export with `EXPORT_PDF_TIMEOUT_S`), `Worker` for a job's page extraction, `WorkerPool` for the shared page
reading / OCR. Only plain data crosses the boundary (page geometry goes through the page
cache). The `MAX_FAILED_PAGES`-th failed sheet ends the job. Each job carries a `StopToken`:
`POST /jobs/{id}/cancel` (the Stop button) or `JOB_TIMEOUT_MIN` stops it at its next progress
report or wait on a child, and that child is killed. A DWG is converted by a separate program
under the same limits (`run_program`, see `dwg_convert.py`). Not isolated: the DXF analysis (`ezdxf`, pure Python)
and the detection steps on already-read pages, which run in the job thread.

PDFium is not thread-safe: inside each process every PDF engine call runs under
`pdf_extract.PDF_LOCK` (the re-entrant `pdf_engine.PDF_LOCK`).

## Module map

Public API per module. Pipeline modules are pure functions over `PageData` (no DB access);
the orchestrator is the only pipeline file that touches the database.

### `backend/app/pipeline/` (pure functions, no DB access)

| File | Public API |
|---|---|
| `types.py` (contract, fixed) | dataclasses; `to_json`, `page_from_json`, `legend_from_dict` |
| `pdf_extract.py` | Fills `PageData.warnings` with readable extraction problems. `extract_document(pdf_path: str, out_dir: str, render_dpi: int = 150, thumb_width: int = 480, progress: Callable[[float, str], None] \| None = None, *, keep_geometry: bool = True, page_hook: Callable[[PageData, int], None] \| None = None) -> list[PageData]` — renders `pages/page_{i:03d}.png`, `pages/thumb_{i:03d}.png`, caches `cache/page_{i:03d}.json.gz` (gzip, column-by-column JSON, `format` 2; paths in PageData are relative to `out_dir`); `keep_geometry=False` returns light stubs (no styles / paths / segments / texts / layers) for callers that process one page at a time; `page_hook(page, page_count)` may complete each page in place before it is cached (the orchestrator's OCR text recovery). `open_pdf(pdf_path: str) -> pdf_engine.PdfFile` (UI-friendly `ValueError`s; pages via `.load_page(i)`); `extract_page(page: pdf_engine.Page, index: int) -> PageData` (geometry only, no rendering). `load_page(out_dir: str, index: int) -> PageData` (reads the `.json.gz` cache, or a legacy `page_NNN.json`). `render_page(pdf_path, index, out_path, dpi)`. Per-page caps: `MAX_DRAWINGS_PER_PAGE`, `MAX_SEGMENTS_PER_PAGE`, `MAX_TEXTS_PER_PAGE`. |
| `pdf_engine.py` | The only module that talks to the PDF libraries: `PdfFile(source)` / `Page` (boxes, rotation matrices, `render(dpi, gray=, clip=)`), `line_art(page)`, `text_lines(page)`, `image_boxes(page)`, `annotations(file, index)`, `PDF_LOCK`. Reproduces the line-art / structured-text rules the pipeline was tuned on (see its docstring and [Licensing](#licensing)). |
| `dxf_extract.py` | CAD intake (ezdxf + matplotlib rendering). `extract_document(cad_path, out_dir, render_dpi=150, thumb_width=480, progress=None, *, keep_geometry=True) -> list[PageData]` — same artifacts and contract as `pdf_extract`, plus `out_dir/source.pdf` (one page per sheet in the same display space, used by the marked-up export and the file download); a `.dwg` is converted first (`dwg_convert.py`). One sheet per paper-space layout with viewports (model space through each VIEWPORT's transform, clip and frozen layers, plus the layout's own entities); otherwise model space fitted on a sheet. INSERTs exploded recursively (BYBLOCK / layer-0 inheritance, MINSERT, ATTRIBs); linetypes → `Style.dashes`, layers → `Style.layer`; TEXT / MTEXT / ATTRIB / dimension text → `TextSpan`. Exact view scales in `PageData.cad_views`; `with_cad_views(cad_views, detected_views)` merges them with the text-detected views (titles, NTS risers) in `orchestrator.analyze_page`. `sniff_format(head, filename)` |
| `dwg_convert.py` | DWG -> DXF before `dxf_extract`. `available() -> [Converter(kind, exe)]` in the order tried: `DWG_CONVERTER`, then `estimator-dwg2dxf` (PATH, `/usr/local/bin`, a `tools/dwg2dxf/out/<runtime>` build), ODA File Converter, LibreDWG `dwg2dxf`; `find()`; `convert(dwg, dest, *, timeout=300)` tries each in turn (a time-out or the memory limit ends at once), each run by `sandbox.run_program` with the readers' limits, an environment without secrets and, for the .NET converter, `DOTNET_GCHeapHardLimit` at 3/4 of `READER_MEMORY_MB` when that is set (none with 0; exit 5 = out of memory); raises `ValueError` with the estimator's sentence (`OLD_DWG` for R13 and older). `too_old(head)` (AC1012 and before), `readable(head)` (False when only the built-in converter is installed and the DWG is too old: `cad_intake` refuses it at upload). `to_dwg(dxf, dest, version)` (test twins), `self_check()` (`python -m app.pipeline.dwg_convert --self-check`, run by the image build). The converter itself: `tools/dwg2dxf/README.md` (ACAD_TABLE -> INSERT of its block, two-fit-point splines get AutoCAD's control points) |
| `ocr_text.py` | Text recovery for vector pages whose text is drawn as shapes, and the parallel page reader. `needs_ocr(page) -> bool` (many glyph-sized fill-only paths, little real text); `recover_drawn_text(pdf_path, page, *, enabled=True, dpi=300, workdir=None, cache_dir=None) -> int \| None` (in place: appends `TextSpan`s with `font="OCR"`, strips the glyph outlines they replace, adds a sheet warning; never raises); `read_page_image(gray, px_per_pt, glyphs=None) -> list[TextSpan]`; `read_page_image_cached(gray, px_per_pt, glyphs=None, cache_dir=None)` (keyed by the image itself, `$DATA_DIR/ocr_cache`); `read_glyph_lines(gray, px_per_pt, boxes, cap=0, cache_dir=None)`; `glyph_lines(boxes, max_ratio=None)` (glyph boxes -> text lines); `clean_text(raw) -> str`. `PageReader(pdf_path, out_dir, ReadOptions, workers=None, on_start=None, on_done=None)`: `.hook` for `extract_document`, `.finish(stubs)`, `.close()` — pages needing OCR or tracing (`page_work`) go to one shared pool of `default_workers()` spawned processes (`OCR_WORKERS`, default min(4, CPUs - 2) with CPUs = `cpu_budget()`, which counts a container's CPU quota; each keeps its engine with CPUs/workers onnxruntime threads; at most `workers` pages in flight; `shutdown_workers()` terminates them on server shutdown and a worker whose server died exits on its own) and are written back to the page cache; one worker or a one-page document reads in place. `complete_page(pdf_path, page, options)` does one page's work. Local RapidOCR (PP-OCR models bundled in the wheel, onnxruntime): two passes (0° and 90°) over full-width strips, plus direct recognition of glyph lines the detector missed; `python -m app.pipeline.ocr_text` is a self-check |
| `stroke_text.py` | Text recovery for vector pages whose text is drawn as single-stroke lines (AutoCAD SHX fonts exported without a text layer). `needs_stroke_ocr(page, glyphs=None) -> bool` (not a scan or an outlined page; at least `ocr_text.MIN_GLYPHS` stroke glyphs standing in text lines and more than `GLYPHS_PER_TEXT_CHAR` per real character); `recover_stroked_text(page, *, enabled=True, cache_dir=None) -> int | None` (in place, never raises; same warnings as the outlined case: `WARN_OCR_USED` / `WARN_OCR_OFF` / `WARN_OCR_FAILED`); `stroke_glyphs(page) -> StrokeGlyphs` (chains of solid unfilled segments joined end to end, frames around text and Bezier-curved chains left out, touching chains -> glyphs, `ocr_text.glyph_lines(..., max_ratio=)` -> text lines, punctuation judged against the line it stands in, lone glyphs: near the sheet's lettering height, or of any height beside a glyph of their size); `read_stroked_text(glyphs, cache_dir) -> (spans, consumes)` (text lines of similar height near each other -> regions, each drawn from its own strokes, thickened, at 20 px cap height, packed into one mosaic and read with `ocr_text.read_page_image_cached`, spans mapped back with box / size / angle; word spaces the OCR dropped put back from the letter gaps; a scale note's lost foot / inch marks and a sheet number's point read as a comma repaired (`repair_marks`); a read takes its strokes only at a lettering height the sheet's word-like reads use, a short one only in the sheet's lettering pens); `strip_text_strokes(page, glyphs, spans)`, `drop_segments(page, ids)` (read strokes leave the geometry; one-letter reads, frames, symbols and uncorroborated reads stay). Runs through `ocr_text.page_work` / `complete_page` (`WORK_OCR`) on the page-reading pool; needs no PDF render |
| `raster_extract.py` | Scanned pages -> the `PageData` contract. `trace_raster_page(pdf_path, page, *, enabled=True, ocr=None, glyph_ocr=None) -> TraceStats \| None` (in place; never raises; pages without a placed image are left alone); `trace_image(gray, width_pt, height_pt, *, dpi=None, ocr=None, glyph_ocr=None, spans=None) -> TraceResult`; `scan_info(pdf_path, index) -> (has_image, dpi)`; `load_page_image(pdf_path, page, *, dpi=None)`; `is_traced(page)`, `as_vector(page)`; `adjust_analysis(analysis)` (`drop_fragments`, then confidence cap `CONFIDENCE_CAP`, `WARN_RASTER_TRACED`); `drop_fragments(analysis) -> int` (short unlabelled solid runs joined to no pipe, and stubs under a foot, with their fittings); `add_detected_symbols(analysis, image_path, page, *, suggest=True) -> int` (optional `symbol_detector.detect_symbols(image_path, page) -> [{bbox_pt, type, score}]`; finds are review suggestions, `meta.suggestion = "detector"`, unless `suggest=False`); `tag_background(lines, shapes, texts, s, cap, w, h)`; `repair_label_text`, `repair_scale_text`. Native-resolution render, adaptive darkness / binarization, OCR at 2x below 250 dpi, text erased, closed shapes (tag circles / ovals / hexagons), deskew, oriented morphology for 0/90° and the 30/45/60° families, staircase removal, collinear merge, dash classes, per-page pen classes from the ink-width histogram (`PenClasses`), reading of labels in dashed-line breaks, background linework set aside by shape before the pen classes are used (non-pipe layer in the style key: `SCAN-GRID` grid lines from a bubble, `SCAN-WALL` double lines, `SCAN-DUCT` duct sides with a size callout, `SCAN-FIXT-OUTLINE` closed outlines, `SCAN-ANNO` title bars and leaders to tags, `SCAN-SYMB` closed shapes, `SCAN-REVS` scalloped revision-cloud edges; walls paired by pen (closest pen, grid-line faces, thick same-pen walls on enlarged plans); labelled runs protected: the nearest stroke beside a label, or where its leader lands); cells of dense linework (rings with more than two strokes leaving and no tag text centred in them) are not symbols; traced pieces that slope or bow across their length (curves, shallow leaders) are dropped, with tolerances in sheet units: a long gently bent piece (a wavy scan) is kept whole or judged part by part with its neighbours, and a slanted piece starting at a pipe label is kept as its leader on the annotation layer; small round holes are circles (riser marks); dashed chains crowded by other linework are set aside unless a pipe label names them; text centred inside a double line protects neither face; heavy solid runs on a grid axis are not grid; border pieces broken by a wavy scan count together; each direction thins only the box of ink its filter passed |
| `symbol_detector.py` | Learned symbol detector for drawing images (scanned sheets), inference only, numpy + onnxruntime: `available()`, `model_info()`, `default_model_path()` (`DETECTOR_MODEL`, then `$DATA_DIR/models/symbol_detector.onnx`, then `backend/models/symbol_detector.onnx`), `detect_symbols(image, page, threshold=None, *, classes=None, region=None) -> [{bbox_pt, type, score}]` (640 px tiles with 160 px overlap, per-class and class-agnostic NMS), `to_detected_fixtures(dets, views)`. No model installed → `[]`, nothing fails. The model is trained offline (`backend/detector`, below); none is installed by default (docs/DETECTOR.md) |
| `sheet_meta.py` | `analyze_sheet_meta(page: PageData) -> SheetMeta` (title-block parsing: sheet number like `P1.0A`, `P-101`, `M2.01`; title, grown over the title lines below it, double-spaced lines too when lettered alike and aligned; discipline from prefix+title; sheet type) |
| `scale_views.py` | `parse_scale_text(text: str) -> ScaleInfo \| None` (`1/4" = 1'-0"`, `1/8"=1'-0"`, `3/16" = 1'-0"`, `1" = 10'`, `1:50`, `NTS`, `SCALE: NONE`); `detect_views(page: PageData) -> list[View]`; `primary_scale(views, page) -> ScaleInfo`; `calibrate(p1, p2, distance_ft) -> float`; `half_size_format(w, h)`, `scanned_half_size_warning(w, h)`. View kinds from titles: RISER / ISOMETRIC / DIAGRAM → `riser`; a title with PLAN is a `plan` (`PLUMBING PLAN - SECTION A`, `FLOOR PLAN SECTION`) unless it ends in DETAIL; otherwise SECTION / DETAIL / ELEVATION → `detail`. Views without a title of their own are added too: an isometric riser drawn inside a plan's region (linework along both 30° and 150° axes) becomes an NTS `riser` view; an enlarged-plan callout (a closed dashed outline next to `1/P1.1` bubbles or holding `SEE ENLARGED PLAN 1/P1.1`) becomes a reference-only `plan` view per band of the outline (`View.reference = {"kind": "enlarged", "sheet": "P1.1", ...}`), its edges snapped onto the drawn outline. Two plans of the same rooms on one sheet (same texts at the same relative places) mark the second one `{"kind": "duplicate", "view": <id>, "items": "fixtures" \| "all", "tags": [...]}` - fixtures only when the titles name different systems (water vs waste & vent). The takeoff skips auto items of reference views (`app/schemas_views.py`, `takeoff.compute`; enlarged areas only while the enlarged sheet is included). Side-by-side views tied into one linework blob (a grid line) are split between their titles. Reduced prints: an 11x17-type page with no paper outline and no dimension strings whose lettering is far below 3/32" (cap height < 0.65 x 6.75 pt) has an unknown print size: half the noted scale provisionally, `source="inferred"`, confidence 0.3, `needs_calibration=True`, `printed_pts_per_ft` and `print_sizes` (`print_size_options(w, h)`: full, half, ARCH D / E1 / E, ANSI E and ISO A1 / A0 fitted to the page, sizes within 3 % of one listed left out) and a warning asking to calibrate or pick the print size (the same for the single view of a sheet without view titles, from the title block's scale note); door swings contradicting the outline's factor, or an outline between `FLUSH_EDGE_PT` (2 pt) and `FIT_EDGE_PT` (0.2 in) from the page edge that neither the lettering nor the doors confirm, keep the outline's factor but are flagged the same way. A scale note's inch marks read as `*` by OCR (`1/2* = 1'-0*`) parse as inches |
| `labels.py` | `parse_pipe_label(text: str, aliases: dict[str,str] \| None = None) -> PipeLabel \| None`; `find_pipe_labels(page: PageData, legend: Legend \| None = None) -> list[PipeLabel]` (merges adjacent spans, e.g. `2"` + `V`; a fraction glued to a system token with its inch mark lost by OCR, `1/2CW`, still reads, and so does a diameter sign read as `0` / `O` after the inch mark, `3/4"0 HW`; on a sheet with 6+ rectangular duct callouts a bare size of 5" or more is a duct size, not a label) |
| `legend.py` | `parse_legend_page(page: PageData) -> Legend`; `parse_schedule_page(page: PageData) -> dict[str, FixtureTagInfo]`; `build_legend(pages: list[PageData], metas: list[SheetMeta]) -> Legend`; `merge_legends(a: Legend, b: Legend) -> Legend` |
| `pipe_network.py` | `detect_pipes(page: PageData, labels: list[PipeLabel], views: list[View], legend: Legend \| None = None, settings: PipelineSettings \| None = None) -> PipeDetectionResult` (style classification, segment graph, gap bridging, label association (a label never names a stroke whose layer says it is not pipe, nor a scrap shorter than its text at its leader's tip; a riser note such as `4"S UP` within 6 text heights of a riser circle labels the pipe turning at that circle when that pipe's pen can carry the note's system, labels nothing when two circles are equally close, and its own leader drawn in a piping pen is not pipe), size propagation, runs, fitting inference). HVAC ductwork is taken out first (`pipe_styles.duct_segments`: double lines 3-40 pt apart with a `24x12` / `12"Ø` callout between or beside them, spread through the duct's own pen; a long single stroke stops it, so condensate / gas / refrigerant piping drawn with the same pen stays). Leader arrows that stop short of a pipe are extended to the arrowhead's point; a stroke running along the leader or a light-gray one is a worse target. Reference-view notes become sheet warnings. A run drawn across a reference-only view's boundary (an enlarged-plan callout) is emitted as one piece per side, cut exactly on the boundary, so the part outside counts and the part inside is reference only; fittings and fixtures go by where they sit. Pens whose strokes carry feet-inch dimension values (`28'-0"`) are dimension strings, not pipe, even with a pipe label written across them |
| `pipe_graph.py` | Geometry core of pipe detection, no system / size semantics: `cluster_lines`, `merge_collinear`, `bridge_gaps`, `bridge_dash_runs`, `build_graph` (clean planar graph from raw CAD segments), `bend_chains`, `find_circles`, `find_risers` |
| `pipe_styles.py` | Which pens draw pipe and which system each pen defaults to: `classify_styles(...)` (CAD layer, legend line type, dash pattern, weight, lightness), `classify_layer(layer)`, `style_stats(...)`, and the ductwork filter `duct_size_texts(page)` / `duct_segments(page, table, text)` |
| `fixtures.py` | `find_fixture_tags(page: PageData, legend: Legend \| None = None) -> list[FixtureTag]`; `detect_fixtures(page: PageData, tags: list[FixtureTag], legend: Legend \| None, views: list[View]) -> list[DetectedFixture]` (tags inside `riser`/`detail` views are NOT returned — iso diagrams repeat plan tags; HVAC equipment / air-device tags such as `RTU-1`, `SD-1`, `EF-2` are never fixtures, nor a lone letter unless it names a fixture type; legend symbols smaller than 6 pt or 1.25x the lettering, or flat, are not matched, and symbol hits inside a block of text such as a consultant's logo are ignored); `find_similar(page: PageData, bbox: BBox, threshold: float = 0.8, image_path: str \| None = None, target_page: PageData \| None = None, target_image_path: str \| None = None) -> list[BBox]` (count-by-example: the example is cut from `page`/`image_path` at `bbox`; matches are searched on the target page if given, else on the same page; vector signature match, raster template-match fallback; the example's own bbox is included in same-page results) |
| `components.py` | `detect_components(page, pipes, fixtures, views, legend=None, symbol_library=None) -> ComponentResult` (in-line valves and specialties ON the traced pipes, from the linework in each run's own frame: bow-tie gate / ball / check / balancing valves, unions, Y-strainers, P/T ports; legend valve symbols and valve tags fold in, so a valve counts once; each takes its pipe's system and size; in-line cleanouts stay fixtures and get the pipe's system and `meta.size_in`); `type_from_words(label)` |
| `risers.py` | `find_riser_marks(page, views, pipes, meta) -> list[DetectedFitting]` (type `riser`: a riser circle with an UP / DN / VTR note and its tag, `meta.riser` = note, direction, turn / pass, level of the plan, roof); `find_levels(page)` (`LEVEL 2 FF EL 14'-0"` -> name + elevation); `find_diagram_labels(page)` (riser diagram: tag -> label, e.g. `WS-1` -> `4"S CI`); `resolve_levels(...)`, `riser_runs(marks, levels)` (group marks per riser by tag / place, bottom and top level, floor-to-floor length, plain warnings); `level_name(text)` canonical level names |
| `llm.py` | Claude vision helpers, all optional, cached and budgeted (per document and per UTC day): `is_available() -> bool`; `unavailable_reason() -> "no_key" \| "disabled_by_server" \| "key_rejected" \| None`; `daily_calls_used() -> int`; `classify_sheet(image_path) -> SheetMeta \| None`; `read_legend(image_path) -> Legend \| None`; `read_schedule(image_path) -> dict[str, FixtureTagInfo]`; `classify_symbols(crops: list[bytes], candidates: list[str]) -> list[str \| None]`; `review_labels(image_path, region: BBox, labels: list[PipeLabel]) -> list[PipeLabel]` |
| `materials.py` | Pipe material vocabulary and resolution: `MATERIALS` (code → name, family, stick ft: `CI_NOHUB` 10, `PVC_SCH40` 20, `CU_L` 20, `STEEL_SCH40` 21 …), `parse_label_material(text)` (`'4"S PVC'` → `PVC`, `'2" CW TYPE L'` → `CU_L`, `'4" SAN NH'` → `CI_NOHUB`), `parse_material_phrase(text)` (spec prose, first family named), `material_name(code, system)`, `material_code(name)`, `stick_length_ft(code)`, `level_of(title)`, `pipe_location(system, titles, lowest_rank)` (sanitary / storm on the lowest floor plan → below grade), `annotate_pipes(pipes, page)` (label text via `DetectedPipe.label_ids` → `DetectedPipe.meta` `material_label` / `material_text`), `resolve_material(system, size, location, label_code, label_text, spec_rules, default_material) -> Resolved` (label > spec rule > catalog) |
| `specs.py` | Specification sheets: `page_lines(spans)`, `reading_order(lines)` (columns, title block left out), `parse_specs(page, sheet, *, use_llm=False) -> {sections, rules, unstructured}` (CSI `SECTION 22 13 16 - TITLE` / `221316`, PART, nested `2.1` / `A.` / `1.` paragraphs; rules per system / location / size range from each clause's lead-in, parent lead-ins, the section title or CSI number), `rules_from_section(...)`, `systems_in(text)`, `size_range_in(text)`, `structure_with_llm(...)` (optional Claude Haiku assist for piping sections the parser cannot structure; cached, budgeted, off without the AI) |
| `notes.py` | `extract_notes(page) -> {blocks, markers}` (headed note blocks, numbered items; keyed-note numbers in hexagons / circles / diamonds from closed paths or polygonized strokes, mapped to the keyed block's item; grid bubbles, revision triangles and detail bubbles left out); `read_sheet_text(page, sheet_number, sheet_type, *, use_llm=False)` (notes + specs for `sheets.meta`) |
| `schedule_check.py` | `check_connections(pipes, fixtures, legend, views, sheet=None, page=None, risers=()) -> list[Check]` (labelled branch ending within 3.5 ft of a scheduled fixture tag vs its schedule size; riser / detail / reference views skipped, and so are pipe ends at a riser mark: a stack's end is not a fixture branch), `flag_pipes(pipes, checks)` (confidence capped at 0.55, reason in notes / meta; size never changed), `warning_for(n)` |
| `reconcile.py` | Cross-sheet label reconciliation (Track A2): `label_key(system, size_in, extra)` (`("GAS", '1"', "84.5 CFH")`), `sheet_digest(page, views, labels, meta)` (plan-view labels with existing / demolition flags, grid bubbles, matchline sheets, floor level; JSON kept in `sheets.meta.label_digest`), `same_area(a, b)`, `reconcile(digests)` (whole-sheet rule: >= 5 loaded new labels, >= 80 % repeating existing labels of the area, none repeating new work; held when the repeats are on an EXISTING-titled or removal-noted plan, the sheet letters "(E)" itself, a title names a PHASE / ALTERNATE, or the sheet is ENLARGED / PARTIAL), `runs_to_review(pipes, digest, result)` (per-run rule; not on sheets that mark existing pipe themselves). Demolition views / titles, "(D)" labels and labels beside TO BE REMOVED are left out. The DB side is `services/label_check.py` |
| `orchestrator.py` | `analyze_document(document_id: str, progress: Callable[[float,str],None]) -> None`; `reanalyze_sheet(sheet_id: str, overrides: dict, keep_reviewed: bool, progress) -> None`; `analyze_page(page, meta, legend, settings, *, symbol_library=None, progress=None) -> SheetAnalysis`; `build_project_legend(pages, metas, doc_dir, use_llm) -> Legend` — the only pipeline file that touches the DB. Pipeline modules are plain imports (a broken module fails loudly); tests swap them by patching the orchestrator's module attributes |

### `backend/app/` (service)

| File | Purpose |
|---|---|
| `config.py` | `Settings` (pydantic-settings): `DATA_DIR`, `DATABASE_URL`, `ANTHROPIC_API_KEY`, `LLM_MODEL` (empty = per-task routing, see `docs/LLM.md`), `RENDER_DPI` (150), `OCR_ENABLED` (1), `OCR_DPI` (300), `OCR_WORKERS` (0 = automatic), `SCAN_DETECTION` (1), `DETECTOR_MODEL` (empty = automatic), `DETECTOR_AUTO_COUNT` (0: detector finds are review suggestions, not counted until accepted), `MAX_UPLOAD_MB` (200), `MAX_PAGES` (500), `CORS_ORIGINS` (empty), `PUBLIC_ORIGIN`, `CONTENT_SECURITY_POLICY`, `WORKERS` (2), the reader-process limits (`UPLOAD_CHECK_TIMEOUT_S` 60, `UPLOAD_CHECK_MEMORY_MB` 2048, `PAGE_TIMEOUT_S` 300, `OCR_PAGE_TIMEOUT_S` 1800, `READER_MEMORY_MB` 6144 and `reader_memory_mb` capped at 3/4 of the container, `READER_ADDRESS_SPACE_MB` 24576, `MAX_FAILED_PAGES` 5, `JOB_TIMEOUT_MIN` 240, `EXPORT_PDF_TIMEOUT_S` 600, `EXPORT_PDF_PRESTART` 1), `AUTH_REQUIRED` / `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `SESSION_DAYS` / `SESSION_MAX_DAYS` / `PASSWORD_MIN_LENGTH` / `PASSWORD_CHECK_COMMON` / `PASSWORD_BLOCKED_WORDS` / `SESSION_COOKIE_SECURE` / `LOGIN_MAX_FAILURES` / `LOGIN_LOCKOUT_MINUTES` (accounts, docs/DEPLOYMENT.md), `APP_PASSWORD` (legacy HTTP Basic while no account exists), `ALLOWED_HOSTS` (Host header allow-list), `API_DOCS` (1), `FRONTEND_DIST`. The other `LLM_*` settings are read by `llm.py` (docs/LLM.md), the monitoring ones by `observability.OpsSettings`; see [Settings reference](#settings-reference) |
| `metrics.py` | `RequestMetricsMiddleware` (request counts by method and status class, `/api` answer-time histogram) and `render()`: the Prometheus page of `GET /api/metrics` (those counters, the health checks' numbers and statuses, jobs finished in 24 h and their run times, projects, accounts) |
| `observability.py` | `OpsSettings` (`LOG_FORMAT`, `LOG_LEVEL`, `LOG_REQUESTS`, `SENTRY_*`, `HEALTH_TOKEN`, `BACKUP_DIR`, disk and queue thresholds), `setup(app)`: JSON logging (`JsonFormatter`), `RequestLogMiddleware` (one line per request, `X-Request-ID`), optional Sentry (`init_sentry`; no request bodies, cookies or emails) |
| `services/health.py`, `schemas_ops.py` | deep health check `report(details=)` for `GET /api/health?deep=1`: `database`, `disk`, `ocr`, `jobs`, `backups`, `ai` checks (ok / warn / fail, 503 on fail); `schemas_ops.py` also holds the count-by-example job models |
| `schemas_views.py` | reference-only views (`ViewOut.reference`: enlarged-plan areas, a second plan of the same rooms) and the takeoff rule for them (`reference_view_ids`, `fixture_repeats`) |
| `schemas_risers.py`, `services/risers.py`, `api/risers.py` | floor levels and riser-diagram labels on `sheets.meta`, riser / component fields on fittings, the project riser report (`GET /projects/{pid}/risers`) |
| `services/find_similar.py`, `api/find_similar.py` | count-by-example on one sheet (synchronous) or across the project as a `find_similar` job on `FIND_SIMILAR_WORKERS` (default 3) threads |
| `services/cad_intake.py` | DXF / DWG recognition at upload (first bytes), the DWG converter check and the refusal sentences |
| `services/project_settings.py`, `fitting_sync.py`, `scales.py`, `items.py`, `persistence.py`, `takeoff.py`, `stats.py`, `validation.py`, `serializers.py` | project settings JSON; detected fittings kept in step with their pipes; scale changes and length recomputation; item CRUD; persisting `SheetAnalysis` (detector output treated as untrusted); takeoff / export assembly; grouped project stats; vocabulary validation; ORM → schema |
| `db.py`, `models.py` | SQLAlchemy engine/session, ORM tables: projects, documents, sheets, pipes, fittings, fixtures, jobs (project settings are JSON on `projects`). Schema versioned with Alembic (`backend/alembic/versions`, baseline `0001`): `init_db()` applies pending revisions at start-up in one locked transaction (idempotent; adopts databases created by the pre-Alembic `create_all` code); `python -m app.db upgrade / current / check` |
| `services/` | ORM → schema serializers (`sheet_out`, `pipe_out`, …), persistence of `SheetAnalysis`, length recomputation |
| `schemas_specs.py`, `services/spec_materials.py`, `api/specs.py` | notes and specifications: `store_sheet_text(sheet, data)`, `derived_rules` / `rules_out` / `effective_rules` (every sheet's specification rules + `ProjectSettings.spec_rule_edits`), `update_rule` / `reset_rule`, `prepare_takeoff(session, project, settings, pipes, sheets)` (called by `services/takeoff.build`: each pipe's drawing-derived material + basis + location, and the rule list with those materials' stick lengths), `sheet_notes(session, sheet)`; routes `GET /sheets/{sid}/notes`, `GET/PATCH/DELETE /projects/{pid}/material-rules` |
| `models_audit.py`, `schemas_audit.py` | history and approval tables (`audit_events`, `audit_event_items`, `takeoff_approvals`) and their API models (`AuditEventOut`, `ApprovalInfo`, `ItemRef`, `ApproveRequest`, `ApproveResult`) |
| `services/audit.py` | `record(session, …)` adds one history event to the caller's transaction (never raises); actor from `request.state.user` (bound to the request's session by `api/deps.get_request_db`), `System` for jobs; item snapshots, diffs and the plain-English summaries. Item events come from `services/items.py`, `find_similar.py` and `scales.py`; sheets, documents, jobs, projects and settings from `services/history_events.py`; the Excel template, manual takeoffs and user accounts (install-wide, `project_id` NULL) from `services/history_admin.py` |
| `services/approval.py` | `takeoff_hash(takeoff)`, `approve`, `withdraw`, `info` (stale = current hash ≠ approved hash), `takeoff_totals` (the project list's measured pipe, vertical pipe and items to review, from the default takeoff) |
| `services/takeoff_cache.py` | Cache of each project's default-takeoff facts: memory (LRU) and `takeoff_facts.json` next to the project's drawings, both keyed by the project's data version (newest history event, sheets, finished jobs, project row and settings) and, on disk, by a digest of the app's code. A background warmer (started with the app) rebuilds a project after any commit that changed it (`project_activity` reports the projects after the commit; edits within 0.4 s are coalesced, at most 2 s late), when an analysis job ends, and at startup for projects without a saved entry (a saved entry whose data and code digests match is reused however long the server was down); it starts no build while a request is building. Entries past `TTL_S` (300 s, counted from when this process built or loaded them) are still served and rebuilt in the background; without the warmer they are rebuilt first |
| `schemas_exports.py`, `services/exports.py`, `api/exports.py` | client Excel template (`ExportTemplate` on `ProjectSettings.export_template`, `ExportTemplateInfo`, `ExportTemplateUpdate`); `services/exports.py`: `export_csv(..., detail="lines"\|"items", comments=True)`, `export_xlsx(..., template=False)`, `attach_approval(...)` (the takeoff route's approval, for exports), template upload / describe / update / delete. `services/takeoff.build` blanks every cost unless `ProjectSettings.show_pricing` |
| `models_benchmark.py`, `schemas_benchmark.py`, `services/benchmarks.py`, `api/benchmarks.py` | validation against an estimator's manual takeoff (`benchmarks` table: file name, column `mapping`, lines read, `settings`); upload, mapping edits (the stored file is read again), comparison with the current takeoff, correction effort (`audit_events` when present, else item status), comparison report (with per-sheet text statistics from the page cache, cached in `benchmarks/sheet_text.json`) and comparison workbook — see `docs/API.md` and `docs/ACCEPTANCE.md` |
| `storage.py` | file layout helpers (below) |
| `jobs.py` | worker pool: `submit(job_id, fn)`, progress updates, crash-safe status; `cancel(job_id)` (the Stop button) and the `JOB_TIMEOUT_MIN` deadline through a `sandbox.StopToken`; a stopped job ends as failed with message `Stopped` |
| `sandbox.py`, `pipeline/upload_check.py` | child processes for work on uploaded files: `run_isolated`, `Worker`, `WorkerPool`, `run_program` (an external program, the DWG converter, with the same limits applied by a small launcher before it starts, its process group killed on time-out, memory or Stop), `Limits`, `StopToken` / `stop_scope`; `SandboxError` subclasses carry a reason for the estimator (see Reader processes above) |
| `security_headers.py` | Content-Security-Policy (`CONTENT_SECURITY_POLICY`), Permissions-Policy, COOP, nosniff, Referrer-Policy and X-Frame-Options on every response (docs/DEPLOYMENT.md › Browser security headers) |
| `services/history_admin.py` | install-wide history events with no project: Excel template and manual-takeoff changes, account changes, sign-ins / sign-outs / failed sign-ins / lockouts, deleted projects (`GET /users/history?kind=accounts,sign_ins,projects`) |
| `api/*.py` | routers per resource (see `docs/API.md`) |
| `main.py` | app factory, routers, CORS, sign-in (`auth.middleware.AuthMiddleware`), trusted hosts, gzip for responses over 1 KB, optional API docs, SPA fallback in prod |
| `auth/` | user accounts: `models` (`users`, `auth_sessions`), `passwords` (Argon2id; the password rules and the bundled common-password list `data/common_passwords.txt.gz`), `service` (sign-in mode, lockout, sliding and absolute session lifetime, the password-rule check at sign-in, user management), `middleware` (sets `request.state.user` = `AuthUser(id, email, name, role)` or None on every request; sign-in, CSRF origin check, an account on a temporary password reaches only the sign-in endpoints until it sets its own, viewers read-only), `quotas` (per-account request rate and daily upload limits), `schemas`, `cli` (`python -m app.auth.cli` account recovery); routers `api/auth.py`, `api/users.py` |
| `systems.py` (contract) | system / fixture / fitting / size vocabularies |
| `pdfdraw.py` | vector drawing + standard-font text on PDF pages with pikepdf (`Shape`, `text_width`); used by the marked-up PDF export and the synthetic test drawings |
| `schemas.py` (contract) | API models |

### `backend/app/takeoff/`

Pure functions over API schema objects — no DB access. `api/takeoff.py` (service) queries
the DB, converts rows to `SheetOut`/`PipeOut`/… and calls these.

| File | Public API |
|---|---|
| `catalog.py` | `default_materials() -> list[MaterialRule]`; `material_for(system: str, size_in: float \| None, rules: list[MaterialRule]) -> MaterialRule \| None`; `find_rule_by_material(material, rules, system)` (a material the catalog does not list but `pipeline.materials` knows gets its standard stick length, unpriced) |
| `compute.py` | `build_takeoff(project_id: str, sheets: list[SheetOut], pipes: list[PipeOut], fittings: list[FittingOut], fixtures: list[FixtureOut], settings: ProjectSettings, include_existing: bool \| None = None, *, filenames: Mapping[str, str] \| None = None) -> Takeoff` — only `included` sheets count; auto-detected pipe, fittings and fixtures in `riser`/`detail` views are ignored (hand-drawn ones count); pipes with `length_ft is None` are excluded with a warning; sheets sharing a number are labelled with their file name (`sheet_labels`); warnings list what the estimator still has to check (flagged items, unreviewed sheets, fittings off their pipe) |
| `vertical.py` | Called by `compute`: `riser_lines(...)` (vertical pipe per riser floor to floor as pipe lines with `item_type="riser"` and a `basis`; elevations from the project settings first, then the drawings, then the typical floor height; untagged marks in riser / reference views left out; material from the riser diagram's label family or the above-grade plan pipe), `coupling_lines(...)` (per material / system / size of new work: `ceil(LF / stick)` plus one per fitting end for no-hub rules; `item_type="coupling"` with the derivation in `basis`), `riser_report(...)` (`GET /projects/{pid}/risers`) |
| `export.py` | `to_csv(t: Takeoff, *, pricing: bool = True, comment_lines: Sequence[str] = ()) -> bytes`; `to_xlsx(t: Takeoff, project_name: str, sheets: list[SheetOut], filenames=None, *, pricing: bool = True, item_rows=None, approval=None) -> bytes` (no cost columns without pricing; approval stamp on Summary row 3; Items tab when `item_rows` is given); `add_items_tab(wb, rows, title="Items")`; `@dataclass MarkedPage(pdf_path: str, page_index: int, sheet: SheetOut, pipes: list[PipeOut], fittings: list[FittingOut], fixtures: list[FixtureOut])`; `to_marked_pdf(pages: list[MarkedPage], takeoff: Takeoff, project_name: str) -> bytes` (summary page + original pages with colored overlays and a legend; overlays are display-space → converted to unrotated page space before drawing; pages are copied with pikepdf and marked up through `app/pdfdraw.py`; `services/takeoff.py` runs it in a child process with `EXPORT_PDF_TIMEOUT_S`, started ahead of the export (`sandbox.Prestarted`, `EXPORT_PDF_PRESTART`)). XLSX tabs: Summary, Pipe, Fittings, Valves & Specialties, Fixtures, Hangers, By Sheet (per-sheet quantities from `TakeoffLine.by_sheet`), Sheets (index), Items (source references) |
| `export_items.py` | `item_rows(t, sheets, pipes, fittings, fixtures, settings, include_existing=None, filenames=None) -> list[ItemRow]` — every counted drawing item with its takeoff line (from `TakeoffLine.item_refs`, else derived with the engine's own rules), sheet, location (ft from the sheet's top-left with its scale, else points), view, status, confidence, source; `items_csv(rows, comment_lines)`; `write_items_sheet(...)` |
| `export_template.py` | client Excel templates: `load_template(bytes)` (refuses .xls / macros / non-workbooks, lists what is not kept), `detect_layout(wb)` / `detect_columns(headers)` (fuzzy header matching), `data_block(ws, start_row)` (rows before the totals / footer), `fill_template(bytes, ExportTemplate, Takeoff, FillContext, extra_sheets=None) -> bytes` (inserts rows above the footer keeping formulas, merges, names, validation, conditional formats, drawings, tables and print setup consistent), `preview_rows(...)` |
| `report.py` | `approval_stamp(approval) -> ApprovalStamp` (`APPROVED by … on …` / `DRAFT — not approved` / `CHANGED SINCE APPROVAL — …`), `without_pricing(t)`, `is_priced(t)` |

### `backend/app/benchmark/` (validation against a manual takeoff; pure, no DB access)

| File | Public API |
|---|---|
| `parse.py` | `read_file(data, filename) -> (list[Grid], warnings)` (.xlsx / .xlsm / .csv; `ParseError` with a sentence for unreadable files); `detect_mapping(grid) -> WorksheetMapping` (header row by known column names, contents check, inference without a header); `detect_mappings(grids)` (also leaves out summaries, worksheets repeating earlier ones and worksheets with nothing comparable); `read_lines(grids, mappings) -> list[ManualLine]` (heading / worksheet context, subtotals, sizes, systems, materials, fittings, valves, fixtures, units, existing, reasons for lines not compared); `parse_quantity`, `size_from_cell`, `sizes_in_text`, `previews`, `stats` |
| `vocab.py` | estimator vocabulary: system names and abbreviations, materials, fixture names and tags, fitting and valve names, out-of-scope words (insulation, hangers, labor, ductwork, sprinklers, electrical, site work), units, subtotal rows |
| `compare.py` | `compare(lines, takeoff, settings, *, include_existing, benchmark_id, project_id) -> Comparison` (rows keyed by category / system / item type / size / existing; fittings and valves across systems when the manual takeoff names none; hangers not compared); `status_of`, `system_totals`, `category_totals`, `agreement`; `acceptance(comparison, settings, correction, flagged_items) -> list[AcceptanceCheck]` |
| `report.py` | `build(ReportInput) -> (title, blocks)` (the comparison report, "Comparison report — <project>"; the Phase 1 feasibility deliverable), `to_markdown`, `to_html` (standalone, escaped, no scripts), `text_kind(sheet, SheetText)` (text layer / outlined / SHX / image only) |
| `workbook.py` | `to_xlsx(comparison, lines, project_name, benchmark_name) -> bytes` (Summary, Comparison, Manual lines, Correction effort) |

### `backend/detector/` (symbol detector training; PyTorch, never loaded by the server)

| File | Purpose |
|---|---|
| `classes.py` | class vocabulary: fixture types plus in-line component types (shared with `app.pipeline.components`) |
| `symbols.py`, `synth.py` | symbol library as vector primitives and synthetic training tiles (uses the synthetic drawing generator in `tests/fixtures/synth`) |
| `export.py` | reviewed projects → COCO-style training tiles (`scripts/export_training_data.py`); verified / edited / hand-drawn items on reviewed sheets only |
| `dataset.py`, `model.py`, `train.py`, `metrics.py`, `configs/` | tile datasets, the CenterNet-style network (own implementation, no pretrained weights), training + ONNX export (`scripts/train_detector.py`), mAP@0.5 |

### `backend/scripts/`

| Script | Purpose |
|---|---|
| `evaluate.py` | full-stack accuracy report on the synthetic sets (`--write` → docs/ACCURACY.md; `make eval`) |
| `check_accuracy.py` | CI gate: runs `evaluate.py` and fails on a regression against `accuracy_baseline.json` (`--update` accepts new numbers) |
| `eval_pipes.py`, `eval_risers.py`, `eval_specs.py` | pipe engine alone; risers / valves / couplings; materials, specifications, notes and schedule checks (`set_extended`) |
| `eval_llm_models.py` | picks the cheapest Claude model per AI task (docs/LLM.md) |
| `generate_samples.py` | regenerates the synthetic sets and their truth in `tests/fixtures/generated/` |
| `backup.py` | `backup --out <dir> --keep N`, `verify`, `restore` (database snapshot + `DATA_DIR` files; SQLite or PostgreSQL) |
| `export_training_data.py`, `train_detector.py` | detector training data from reviewed projects; training and ONNX export (docs/DETECTOR.md) |

Repository root: `scripts/generate_licenses.py` writes `THIRD_PARTY_LICENSES.md` (`--check` is the CI policy check).

### Storage layout

```
$DATA_DIR/app.db
$DATA_DIR/llm_cache/{key[:2]}/{key}.json                AI answers (shared by all projects)
$DATA_DIR/llm_cache/usage/calls_YYYY-MM-DD.txt          AI requests made that UTC day
$DATA_DIR/projects/{project_id}/documents/{document_id}/source.pdf   (CAD upload: source.dxf / .dwg + the sheets' PDF)
                                                     /pages/page_000.png, thumb_000.png
                                                     /cache/page_000.json.gz, legend.json
$DATA_DIR/projects/{project_id}/export_template.xlsx     the client's Excel form (mapping in project settings)
$DATA_DIR/projects/{project_id}/takeoff_facts.json       cached project-list figures of the default takeoff (services/takeoff_cache.py; safe to delete)
$DATA_DIR/projects/{project_id}/benchmarks/{benchmark_id}/source.xlsx | source.csv   manual takeoffs for validation
$DATA_DIR/projects/{project_id}/benchmarks/sheet_text.json   text statistics per page (comparison report)
$DATA_DIR/ocr_cache/                                     OCR readings keyed by the page image (re-reading a set costs a render, not an OCR run)
$DATA_DIR/models/symbol_detector.onnx (+ .json)          optional symbol detector model (DETECTOR_MODEL; not in git)
/backups/estimator-backup-<UTC>.tar.gz, last-run.json    production backups (backup container, BACKUP_DIR; read by the health check)
```

`cache/page_NNN.json.gz` is the extracted page (`PageData`), gzip-compressed and stored
column by column (`format` 2); legacy row-by-row `page_NNN.json` files are still read.

## Settings reference

Environment variables, read from the process environment or `backend/.env` (production:
`deploy/.env`, see `deploy/env.example`). Defaults in brackets.

| Group | Variables |
|---|---|
| Storage and database | `DATA_DIR` [`backend/data`], `DATABASE_URL` [SQLite in `DATA_DIR`; `postgresql+psycopg://…` with `requirements-postgres.txt`] |
| Limits and workers | `MAX_UPLOAD_MB` [200], `MAX_PAGES` [500], `WORKERS` [2] documents analyzed at once, `RENDER_DPI` [150], `FIND_SIMILAR_WORKERS` [3] threads for project-wide count-by-example |
| Text recovery and scans | `OCR_ENABLED` [1], `OCR_DPI` [300], `OCR_WORKERS` [0 = min(4, CPUs - 2)] page-reading processes, `OCR_THREADS` [0 = CPUs / workers] onnxruntime threads per process (CPUs = `ocr_text.cpu_budget()`: the host's cores narrowed by the container's CPU quota), `SCAN_DETECTION` [1] trace scanned sheets (0 = scans left for manual takeoff) |
| Symbol detector | `DETECTOR_MODEL` [empty = `$DATA_DIR/models/symbol_detector.onnx`, then `backend/models/symbol_detector.onnx`]; no model = detector off. An installed model's detections (score ≥ 0.5) are added to scanned sheets as review suggestions (source `detector`), left out of the takeoff until accepted; `DETECTOR_AUTO_COUNT` [false] counts them right away (docs/DETECTOR.md) |
| Reader processes (docs/OPERATIONS.md › 4.10) | `UPLOAD_CHECK_TIMEOUT_S` [60], `UPLOAD_CHECK_MEMORY_MB` [2048], `PAGE_TIMEOUT_S` [300], `OCR_PAGE_TIMEOUT_S` [1800], `READER_MEMORY_MB` [6144; at most 3/4 of the container's memory], `READER_ADDRESS_SPACE_MB` [24576; Linux], `MAX_FAILED_PAGES` [5], `JOB_TIMEOUT_MIN` [240; 0 = none], `EXPORT_PDF_TIMEOUT_S` [600], `EXPORT_PDF_PRESTART` [1] |
| CAD | `DWG_CONVERTER` [empty: the built-in `estimator-dwg2dxf`; a path or command name is tried first: ODA File Converter or LibreDWG `dwg2dxf`] |
| Access | `AUTH_REQUIRED` [auto], `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME`, `SESSION_DAYS` [14], `SESSION_MAX_DAYS` [30], `PASSWORD_MIN_LENGTH` [12], `PASSWORD_CHECK_COMMON` [1], `PASSWORD_BLOCKED_WORDS` [empty], `API_READS_PER_MINUTE` [3000], `API_WRITES_PER_MINUTE` [3000], `UPLOADS_PER_USER_PER_DAY` [200], `UPLOAD_MB_PER_USER_PER_DAY` [10000], `SESSION_COOKIE_SECURE` [auto], `LOGIN_MAX_FAILURES` [5], `LOGIN_LOCKOUT_MINUTES` [15], `APP_PASSWORD` (legacy), `ALLOWED_HOSTS` [`localhost,127.0.0.1,[::1]`], `PUBLIC_ORIGIN`, `CORS_ORIGINS` [empty], `CONTENT_SECURITY_POLICY` [built-in, `app/security_headers.py`], `API_DOCS` [1] |
| AI assists | `ANTHROPIC_API_KEY`, `LLM_DISABLED`, `LLM_MAX_CALLS_PER_DOC` [40], `LLM_MAX_CALLS_PER_DAY` [300], `LLM_MODEL_<TASK>` / `LLM_EFFORT_<TASK>` and the operational `LLM_*` settings (docs/LLM.md) |
| Monitoring | `LOG_FORMAT` [`text`; production `json`], `LOG_LEVEL` [INFO], `LOG_REQUESTS`, `SENTRY_DSN` [off], `SENTRY_ENVIRONMENT`, `SENTRY_TRACES_SAMPLE_RATE` [0], `HEALTH_TOKEN`, `BACKUP_DIR`, `BACKUP_MAX_AGE_HOURS` [26], `DISK_WARN_FREE_PCT` / `DISK_FAIL_FREE_PCT` / `DISK_WARN_FREE_GB` / `DISK_FAIL_FREE_GB`, `QUEUE_WAIT_WARN_MINUTES` [15], `JOB_STUCK_MINUTES` [120] (docs/OPERATIONS.md) |
| Production kit only (`deploy/.env`) | `DOMAIN`, `ACME_EMAIL` (Caddy HTTPS), `MAX_REQUEST_BODY`, `APP_CPUS`, `APP_MEMORY`, `BACKUP_TIME`, `BACKUP_KEEP`, `RCLONE_REMOTE` + `RCLONE_CONFIG_*`, `OFFSITE_KEEP_DAYS`, `BACKUP_HEARTBEAT_URL`, `COMPOSE_PROFILES=postgres` / `POSTGRES_PASSWORD`, `ESTIMATOR_IMAGE`, `ESTIMATOR_PREVIOUS_IMAGE` (deploy/README.md) |

Per-project settings are not environment variables: they are edited in the app's **Settings**
tab and stored as JSON on the project (`ProjectSettings`): waste factor, include existing work,
hanger spacing, the material catalog, AI on/off, pricing, the client Excel template, material
rules from the specifications (`spec_rule_edits`), floor levels (`levels`, win over the
drawings) and `typical_floor_height_ft` for vertical pipe, and `couplings` / `coupling_rules`
(empty = defaults: no-hub cast iron 10 ft sticks plus one per fitting end; copper, steel and
plastic one per stick).

## Deployment, operations and CI

* **Local:** `make install && make dev` (API on :8000 with reload, web app on :5173), or
  `docker compose up --build` (one container on `127.0.0.1:8000`, data in the
  `estimator-data` volume).
* **Production kit** (`deploy/`, `docker-compose.prod.yml`; deploy/README.md, docs/DEPLOYMENT.md):
  `deploy/bootstrap.sh` installs Docker and starts the app container (JSON logs, CPU / memory
  limits, health check), Caddy in front (automatic HTTPS for `DOMAIN`, HSTS, request-size limit)
  and a backup container (`deploy/backup/backup-loop.sh`: nightly `scripts/backup.py`, verified
  archives, optional rclone off-site copy, heartbeat URL, `last-run.json` for the health check);
  PostgreSQL is an optional compose profile. `deploy/ctl.sh` covers `up` (applies settings;
  refuses code the image was not built from), status, logs, backup / backups / offsite / fetch,
  restore, `releases`, `upgrade [<tag>]` (release tags) and `rollback` (image and code).
* **Monitoring** (docs/OPERATIONS.md): `GET /api/health` for uptime pingers, `?deep=1` for the
  per-check report (503 on `fail`; details for admins, loopback callers or `X-Health-Token`),
  structured logs with request ids, optional Sentry.
* **Database schema** (docs/DEPLOYMENT.md › Database migrations): Alembic revisions in
  `backend/alembic/versions`, applied by the app at start-up (lock: SQLite `BEGIN IMMEDIATE`,
  PostgreSQL advisory lock) or `python -m app.db upgrade`; databases from before migrations
  are adopted (missing tables/columns/indexes added, `audit_events.project_id` made nullable)
  and stamped `0001`. Every model change ships with a revision; `tests/test_migrations.py`
  fails when the migrated schema and the models differ.
* **CI** (`.github/workflows/ci.yml`, pull requests, nightly when `main` changed, by hand; the same jobs locally with `make ci`; no secrets): backend tests
  (`LLM_DISABLED=1`; real-set tests skip because `samples/` is not in the repository),
  migrations / accounts / history tests on PostgreSQL 17 (`tests.postgres_plugin`),
  `check_accuracy.py` against the committed baseline, frontend typecheck / lint / tests / build,
  `generate_licenses.py --check`, the dependency audit (`pip-audit` on the Python requirements,
  `npm audit --omit=dev --audit-level=high` on the web app; `scripts/ci_local.sh audit`), Docker image build plus a smoke test (health, deep health,
  `python -m app.db check`, one backup) and validation of the compose files, Caddyfile and shell scripts.
  `.github/dependabot.yml` opens weekly pip / npm and monthly Actions / Docker update PRs.

## Licensing

The product may be sold closed-source, so every runtime dependency is permissively
licensed (no GPL / AGPL): PDFium (`pypdfium2`, BSD-3-Clause + Apache-2.0) parses and
renders PDFs, `pikepdf` (MPL-2.0, on qpdf: Apache-2.0) reads PDF structure and writes the
marked-up PDF, `reportlab` (BSD) supplies the standard Helvetica metrics, `fontTools`
(MIT) reads embedded font tables. The other runtime dependencies are permissive too
(CAD intake: `ezdxf` MIT, `matplotlib` PSF-based; OCR: `rapidocr` Apache-2.0 with the
PP-OCR models (Apache-2.0) in its wheel, `onnxruntime` MIT, which also runs the optional symbol
detector; `argon2-cffi` MIT, `pillow` MIT-CMU; the web app's Inter typeface is OFL-1.1).
MPL-2.0 is file-level copyleft: using pikepdf unmodified places no obligation on this code.
Training the symbol detector uses PyTorch (BSD-3-Clause), ONNX (Apache-2.0) and onnxscript
(MIT) on a training machine only (`requirements-train.txt`); they are never shipped. The
detector is our own implementation trained from scratch (no Ultralytics / AGPL code, no
pretrained weights). DWG is converted by `tools/dwg2dxf`, a small .NET 10 program (MIT) on
ACadSharp (MIT; it includes CSUtilities, MIT), shipped as one self-contained file with its
notices in `/usr/share/doc/estimator-dwg2dxf/`. Weak copyleft (MPL-2.0, LGPL as separate shared
libraries, the GCC runtime under its exception) is allowed once reviewed; a dependency is not
replaced merely to get MIT. Every component and its licence: `THIRD_PARTY_LICENSES.md`,
regenerated by `scripts/generate_licenses.py` (`--check` in CI, `--check-image` for the Debian
libraries the product loads in the Docker image).

PyMuPDF (AGPL-3.0) was used until October 2026 and replaced by PDFium + pikepdf without
changing what the pipeline sees: `pdf_engine.py` reproduces its line-art and text rules,
the synthetic drawings regenerate to files that extract to identical `PageData` (except
`plan_outlined`, whose glyph outlines now come from PDFium's standard-font substitutes),
and `scripts/evaluate.py` scores are unchanged. Known small differences on real files: an
explicit closing line followed by `h` is reported like `re` (segment order of such
4-gons), text printed exactly on top of itself is reported once, word spacing (`Tw`) is
not visible to the space-run recovery, and spacings exactly at a line/space threshold can
fall either way. Sheet images and OCR input are PDFium renders, whose anti-aliasing differs
slightly from MuPDF's (on `plan_outlined` one label OCRs as `1CW` instead of `1"CW`; the
takeoff is unchanged).

## Style keys

`Style.key` format (built by `pdf_extract.py`, relied on by everyone):
- stroked paths: `f"w{width:.2f}|{color}|{dashes}|{layer}"` e.g. `w1.40|#000000|6 3|P-SANR-PIPE`
- fill-only paths (no stroke): `f"fill|{fill_color}|{layer}"` — their outline is still emitted as
  segments (useful for symbols) but pipe detection must ignore styles starting with `fill|`.

## Vocabularies

`app/systems.py`: system codes `SAN VENT STORM CW HW HWR GAS CD HHW CHW CNDW RL UNKNOWN`,
fixture types (`water_closet`, `lavatory`, `floor_drain`, `cleanout`, …), fitting types
(`elbow_90`, `elbow_45`, `tee`, `wye`, `cross`, `reducer`, `cap`, …), nominal sizes.

## Drawing conventions the pipeline must handle (from the client's real set)

- Pipe labels written inline next to / breaking the pipe: `2"V`, `3"W`, `4"S`, `(E)4"S`,
  `1 1/4"CD`, `(E)1"G`, `1/2"CW`, `3/4"HW`, `1/2"HWR`, `1/2"T` (trap primer), `3/4"CW/HW`,
  also `2" V`, `4" SAN`, `1-1/2"`, `1½"`. `(E)` = existing (excluded from purchase totals by default).
  Gas labels may carry load: `(E)1"G (84.5 CFH)`. Condensate: `(E)3/4"CD (7.5 TON)`.
- Fixture/equipment tags in ovals/circles/hexagons: `WC LV FD WCO EWC SINK JS WH ET HU RP TS TMV DCV`.
- Vent lines dashed; water lines solid; architectural background thinner/lighter.
- Keyed notes (numbers in circles/hexagons), revision clouds and delta triangles — not pipes.
- Sheets carry several views: plans with `SCALE: 1/4" = 1'-0"` and isometric riser diagrams
  `SCALE: NONE` (no lengths measured from NTS views).
- Sets may be printed half-size (11x17 page of a 22x34 sheet) → scale text is then off by 2×.
  When dimension strings are present the measured scale is used (`source: "measured"`) with a
  warning. Without dimensions or a paper outline, lettering far below 3/32" on an 11x17-type
  page means the print size is unknown: the view's scale is marked `needs_calibration` (half
  the noted scale provisionally) and the viewer asks the estimator to calibrate or pick the
  print size (`ScaleSet.print_factor`); its lengths show as provisional until then.
- Two partial plans of the same rooms (water / waste & vent), enlarged-plan callouts over a main
  plan, untitled isometric risers inside a plan, HVAC ductwork on mechanical sheets: see
  `scale_views.py` (reference-only views) and `pipe_styles.duct_segments`.

## Testing

`backend/tests/fixtures/synth/` generates vector plumbing sheets with exact ground truth
(LF per system/size, fittings, fixtures, scale); variants cover rotation, CAD layers, exploded
linework, one pen for all systems, half-size prints, SHX text (`plan_shx`, stroked letters read
back with OCR), text drawn as glyph outlines (`plan_outlined`, read back with OCR) and a ~170 dpi
scanned copy (`set_raster`).
`set_extended` (with outlined-text and scanned copies) adds a two-level building: risers with
UP / DN / VTR and floor elevations, in-line valves and components, materials in labels, a
specification sheet, keyed notes, an enlarged-plan callout and one schedule mismatch; it backs
`test_synth_extended.py`, `scripts/eval_risers.py` and `scripts/eval_specs.py`.

Tests on the client's drawings (`test_realset*.py`) read `samples/*.pdf` and **skip** when the
folder is absent (it is git-ignored and never committed; the expected numbers are counts in
`tests/fixtures/realset/`). `test_realacc.py` reproduces each real-set convention (partial
plans, callouts, untitled isometrics, reduced prints, ductwork) with made-up geometry, so it
runs everywhere. Backend run: `cd backend && LLM_DISABLED=1 .venv/bin/pytest -o addopts="" -q`.
`pytest` runs unit tests per module, API tests against fake detectors (`tests/api_helpers.py`)
and **end-to-end tests of the real pipeline through the API** (`tests/test_e2e.py`, thresholds:
total LF within 3 % with the detected scale, ≥ 95 % LF on the right system, ≥ 90 % right size,
fittings within 10 % per type, fixtures ≥ 95 % precision/recall, overlays on rotated pages).
`scripts/evaluate.py` (`make eval`) writes the full-stack report `docs/ACCURACY.md`, and
`scripts/check_accuracy.py` (CI) fails when a variant regresses against
`scripts/accuracy_baseline.json`; `scripts/eval_pipes.py` evaluates the pipe engine alone.

`backend/tests/fixtures/manual_takeoffs/` holds three estimator-style manual takeoffs of
`set_basic.pdf` generated from its ground truth by `make_manual_takeoffs.py` (one worksheet
with headings, subtotals and pricing; a markup-software CSV with feet-inch lengths and no
system on fittings; a tab-per-system workbook with a Summary tab), each with three deliberate
human differences (a missed fixture, an extra valve, a size typo) and the expected comparison
in `expected.json`. `tests/test_benchmark_compare.py` checks each against a perfect takeoff;
`tests/test_benchmark_e2e.py` runs the real pipeline and the comparison API, and reads the
takeoff's own Excel / CSV export back as a manual takeoff (every row must match).
