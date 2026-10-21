# Architecture

AI-assisted quantity takeoff for plumbing & mechanical **piping** drawings.
Upload a PDF set → sheets are classified → pipes are traced, sized and classified by
system → fittings and fixtures are counted → the estimator reviews/corrects on the
drawing → takeoff is computed → export CSV / Excel / marked-up PDF.

Scope of the MVP: **vector PDFs** (CAD exports). Raster (scanned / flattened) pages are
detected and flagged; manual takeoff tools (calibrate, draw pipe, count) still work on
them. A raster front-end can later produce the same `PageData` (segments + text) and
reuse everything downstream.

## Stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (SQLite), PyMuPDF 2.x (`import pymupdf`, never `fitz`), numpy, shapely, networkx, opencv-headless |
| Vision LLM | Anthropic Claude (`anthropic` SDK), optional — enabled when `ANTHROPIC_API_KEY` is set |
| Jobs | In-process worker thread pool, job rows in DB, polled by the UI |
| Frontend | React 18 + TypeScript + Vite, Tailwind CSS, React Router, TanStack Query; SVG overlay viewer |
| Packaging | one Docker image (FastAPI serves the API and the built SPA on :8000) via `docker compose up`; `make dev` for development |
| Access | single-user by default (answers only on `localhost`, published on `127.0.0.1`); a hosted install sets `APP_PASSWORD` (HTTP Basic), `ALLOWED_HOSTS` and runs behind an HTTPS proxy — see README > Deploying |

## Coordinate convention (critical)

All geometry everywhere (pipeline, DB, API, UI) is in **display-space PDF points**: origin
top-left of the page as displayed (after `/Rotate`), y down, 1 unit = 1/72 inch. PyMuPDF
returns drawings/text in *unrotated* space — `pipeline/pdf_extract.py` transforms every
point by `page.rotation_matrix`. The rendered sheet PNG at `dpi` maps by `px = pt * dpi/72`.
The UI overlay is an `<svg viewBox="0 0 {width} {height}">` with the sheet image stretched
to the full viewBox, so items are drawn in points directly.

Lengths: `length_ft = polyline_length_pt / pts_per_ft` where `pts_per_ft` comes from the
view's scale (e.g. `1/4" = 1'-0"` → 0.25 in × 72 = 18 pt per ft). NTS views (isometric
risers, details) have no length.

## Data flow

```
upload PDF ─► documents row + job ─► worker: orchestrator.analyze_document()
  1. pdf_extract.extract_document()      → PageData per page (+ PNG renders, JSON cache,
                                           PageData.warnings); sheet rows created at once
  2. sheet_meta.analyze_sheet_meta()     → sheet number / title / discipline / type
     (+ llm.classify_sheet only for scans / unreadable title blocks)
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
  5. persist → sheets / pipes / fittings / fixtures rows (sheet by sheet; UI fills in live)
UI review/edit ─► REST CRUD ─► takeoff.compute.build_takeoff() ─► exports
```

Vision-LLM assists run only when `llm.is_available()` (API key set, `LLM_DISABLED` not 1)
and the project's `use_llm` setting is on, inside `llm.document_budget(document_id)`.
On a clean vector set no AI call is made at all; see `docs/LLM.md` for models and cost.

Scanned (raster) pages are flagged ("Image-only sheet …"), get their sheet number / title
from the LLM when enabled, stay **included** in the takeoff for manual work (unless known to
be a cover / legend / schedule / specs or non-piping discipline), and are never auto-detected.

MuPDF is not thread-safe: every PyMuPDF call (extraction, upload inspection, marked-PDF
export) runs under `pdf_extract.MUPDF_LOCK`.

## Module map & ownership

Every module below is owned by exactly one builder. Don't edit files you don't own;
if you need a change in someone else's module, note it in your final report.

### `backend/app/pipeline/` (pure functions, no DB access)

| File | Public API |
|---|---|
| `types.py` (contract, fixed) | dataclasses; `to_json`, `page_from_json`, `legend_from_dict` |
| `pdf_extract.py` | Fills `PageData.warnings` with readable extraction problems. `extract_document(pdf_path: str, out_dir: str, render_dpi: int = 150, thumb_width: int = 480, progress: Callable[[float, str], None] \| None = None) -> list[PageData]` — renders `pages/page_{i:03d}.png`, `pages/thumb_{i:03d}.png`, caches `cache/page_{i:03d}.json` (paths in PageData are relative to `out_dir`). `extract_page(page: pymupdf.Page, index: int) -> PageData` (geometry only, no rendering). `load_page(out_dir: str, index: int) -> PageData`. `render_page(pdf_path, index, out_path, dpi)`. |
| `sheet_meta.py` | `analyze_sheet_meta(page: PageData) -> SheetMeta` (title-block parsing: sheet number like `P1.0A`, `P-101`, `M2.01`; title; discipline from prefix+title; sheet type) |
| `scale_views.py` | `parse_scale_text(text: str) -> ScaleInfo \| None` (`1/4" = 1'-0"`, `1/8"=1'-0"`, `3/16" = 1'-0"`, `1" = 10'`, `1:50`, `NTS`, `SCALE: NONE`); `detect_views(page: PageData) -> list[View]`; `primary_scale(views, page) -> ScaleInfo`; `calibrate(p1, p2, distance_ft) -> float` |
| `labels.py` | `parse_pipe_label(text: str, aliases: dict[str,str] \| None = None) -> PipeLabel \| None`; `find_pipe_labels(page: PageData, legend: Legend \| None = None) -> list[PipeLabel]` (merges adjacent spans, e.g. `2"` + `V`) |
| `legend.py` | `parse_legend_page(page: PageData) -> Legend`; `parse_schedule_page(page: PageData) -> dict[str, FixtureTagInfo]`; `build_legend(pages: list[PageData], metas: list[SheetMeta]) -> Legend`; `merge_legends(a: Legend, b: Legend) -> Legend` |
| `pipe_network.py` | `detect_pipes(page: PageData, labels: list[PipeLabel], views: list[View], legend: Legend \| None = None, settings: PipelineSettings \| None = None) -> PipeDetectionResult` (style classification, segment graph, gap bridging, label association, size propagation, runs, fitting inference) |
| `fixtures.py` | `find_fixture_tags(page: PageData, legend: Legend \| None = None) -> list[FixtureTag]`; `detect_fixtures(page: PageData, tags: list[FixtureTag], legend: Legend \| None, views: list[View]) -> list[DetectedFixture]` (tags inside `riser`/`detail` views are NOT returned — iso diagrams repeat plan tags); `find_similar(page: PageData, bbox: BBox, threshold: float = 0.8, image_path: str \| None = None, target_page: PageData \| None = None, target_image_path: str \| None = None) -> list[BBox]` (count-by-example: the example is cut from `page`/`image_path` at `bbox`; matches are searched on the target page if given, else on the same page; vector signature match, raster template-match fallback; the example's own bbox is included in same-page results) |
| `llm.py` | Claude vision helpers, all optional & cached: `is_available() -> bool`; `classify_sheet(image_path) -> SheetMeta \| None`; `read_legend(image_path) -> Legend \| None`; `read_schedule(image_path) -> dict[str, FixtureTagInfo]`; `classify_symbols(crops: list[bytes], candidates: list[str]) -> list[str \| None]`; `review_labels(image_path, region: BBox, labels: list[PipeLabel]) -> list[PipeLabel]` |
| `orchestrator.py` | `analyze_document(document_id: str, progress: Callable[[float,str],None]) -> None`; `reanalyze_sheet(sheet_id: str, overrides: dict, keep_reviewed: bool, progress) -> None`; `analyze_page(page, meta, legend, settings, *, symbol_library=None, progress=None) -> SheetAnalysis`; `build_project_legend(pages, metas, doc_dir, use_llm) -> Legend` — the only pipeline file that touches the DB. Pipeline modules are plain imports (a broken module fails loudly); tests swap them by patching the orchestrator's module attributes |

### `backend/app/` (service)

| File | Purpose |
|---|---|
| `config.py` | `Settings` (pydantic-settings): `DATA_DIR`, `DATABASE_URL`, `ANTHROPIC_API_KEY`, `LLM_MODEL` (empty = per-task routing, see `docs/LLM.md`), `RENDER_DPI` (150), `MAX_UPLOAD_MB` (200), `CORS_ORIGINS`, `WORKERS` (2), `FRONTEND_DIST` |
| `db.py`, `models.py` | SQLAlchemy engine/session, ORM tables: projects, documents, sheets, pipes, fittings, fixtures, jobs (project settings are JSON on `projects`). `init_db()` creates tables and adds columns introduced later (`_ADDED_COLUMNS`, e.g. `fittings.existing`) to older databases |
| `services/` | ORM → schema serializers (`sheet_out`, `pipe_out`, …), persistence of `SheetAnalysis`, length recomputation |
| `storage.py` | file layout helpers (below) |
| `jobs.py` | worker pool: `submit(job_id, fn)`, progress updates, crash-safe status |
| `api/*.py` | routers per resource (see `docs/API.md`) |
| `main.py` | app factory, routers, CORS, static file serving for page images, SPA fallback in prod |
| `systems.py` (contract) | system / fixture / fitting / size vocabularies |
| `schemas.py` (contract) | API models |

### `backend/app/takeoff/`

| File | Public API |
|---|---|
Pure functions over API schema objects — no DB access. `api/takeoff.py` (service) queries
the DB, converts rows to `SheetOut`/`PipeOut`/… and calls these.

| File | Public API |
|---|---|
| `catalog.py` | `default_materials() -> list[MaterialRule]`; `material_for(system: str, size_in: float \| None, rules: list[MaterialRule]) -> MaterialRule \| None` |
| `compute.py` | `build_takeoff(project_id: str, sheets: list[SheetOut], pipes: list[PipeOut], fittings: list[FittingOut], fixtures: list[FixtureOut], settings: ProjectSettings, include_existing: bool \| None = None, *, filenames: Mapping[str, str] \| None = None) -> Takeoff` — only `included` sheets count; auto-detected pipe, fittings and fixtures in `riser`/`detail` views are ignored (hand-drawn ones count); pipes with `length_ft is None` are excluded with a warning; sheets sharing a number are labelled with their file name (`sheet_labels`); warnings list what the estimator still has to check (flagged items, unreviewed sheets, fittings off their pipe) |
| `export.py` | `to_csv(t: Takeoff) -> bytes`; `to_xlsx(t: Takeoff, project_name: str, sheets: list[SheetOut]) -> bytes`; `@dataclass MarkedPage(pdf_path: str, page_index: int, sheet: SheetOut, pipes: list[PipeOut], fittings: list[FittingOut], fixtures: list[FixtureOut])`; `to_marked_pdf(pages: list[MarkedPage], takeoff: Takeoff, project_name: str) -> bytes` (summary page + original pages with colored overlays and a legend; overlays are display-space → convert with `page.derotation_matrix` before drawing). XLSX tabs: Summary, Pipe, Fittings, Fixtures, Hangers, By Sheet (per-sheet quantities from `TakeoffLine.by_sheet`), Sheets (index) |

### Storage layout

```
$DATA_DIR/app.db
$DATA_DIR/projects/{project_id}/documents/{document_id}/source.pdf
                                                     /pages/page_000.png, thumb_000.png
                                                     /cache/page_000.json, legend.json, llm/…
```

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
  warning; otherwise the sheet is flagged and the estimator calibrates.

## Testing

`backend/tests/fixtures/synth/` generates vector plumbing sheets with exact ground truth
(LF per system/size, fittings, fixtures, scale); variants cover rotation, CAD layers, exploded
linework, one pen for all systems, half-size prints, SHX text and a scanned copy.
`pytest` runs unit tests per module, API tests against fake detectors (`tests/api_helpers.py`)
and **end-to-end tests of the real pipeline through the API** (`tests/test_e2e.py`, thresholds:
total LF within 3 % with the detected scale, ≥ 95 % LF on the right system, ≥ 90 % right size,
fittings within 10 % per type, fixtures ≥ 95 % precision/recall, overlays on rotated pages).
`scripts/evaluate.py` (`make eval`) writes the full-stack report `docs/ACCURACY.md`;
`scripts/eval_pipes.py` evaluates the pipe engine alone.
