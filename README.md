# Estimator — AI Pipe Takeoff

Quantity takeoff for **plumbing and mechanical piping drawings**. Upload a PDF drawing set;
Estimator sorts the sheets, traces every pipe run, reads its size and system, counts fittings
and fixtures, and gives the estimator a drawing-first review screen to confirm or correct
anything before exporting the takeoff to CSV, Excel or a marked-up PDF.

## How it works for the estimator

1. **Create a project and upload the drawing set** (PDF, up to 200 MB by default).
2. **Sheets are classified automatically**: sheet number, title, discipline and type are
   read from each title block. Plumbing and mechanical plans are analyzed; covers, legends,
   schedules and other trades are listed but skipped.
3. **Pipes are traced, sized and classified** from the drawing's own labels (`2"V`, `(E)4"S`,
   `1 1/4"CD`, `3/4"HW` …), line styles, CAD layers and the project legend. Fittings (elbows,
   tees, wyes, reducers, crosses) and fixtures (tagged `WC`, `LV`, `FD` … and legend symbols)
   are counted. Existing `(E)` work is kept apart from new work.
4. **Review on the drawing**: every item is drawn over the sheet, colored by system. Verify,
   edit, delete, draw a missing pipe, calibrate a scale, or box one symbol and let
   *count-by-example* find the rest. Re-analyze a sheet after reclassifying a line style.
5. **Takeoff and export**: pipe length by system, size and material (with waste and stick
   counts), fittings, fixtures and hangers, per sheet and in total — as CSV, a formatted
   Excel workbook, or the original drawings marked up with the takeoff.

## Screenshots

_Screenshots of the project list, sheet review and takeoff screens will be added here._

## Quick start

Requirements: Python 3.12, Node 22 (or Docker).

```bash
make install     # backend venv + Python deps, frontend npm ci, backend/.env from the example
make dev         # API on http://localhost:8000, web app on http://localhost:5173 (Ctrl-C stops both)
```

Or run everything in one container:

```bash
docker compose up --build    # http://localhost:8000  (data persists in the estimator-data volume)
```

Other targets: `make test` (all test suites), `make eval` (accuracy report), `make build`
(production web build), `make docker` (image only), `make help`.

## Configuration

Settings come from environment variables or `backend/.env` (copy of `backend/.env.example`;
never committed). `docker compose` reads the same file if it exists.

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | Enables the optional vision-AI assists (see below). Without it everything else works. |
| `LLM_DISABLED` | `0` | `1` turns all AI assists off even when a key is set. |
| `LLM_MODEL_<TASK>`, `LLM_EFFORT_<TASK>` | measured per task | Model / effort per AI task (`CLASSIFY`, `LEGEND`, `SCHEDULE`, `SYMBOLS`, `REVIEW`, `RASTER`). Defaults are the cheapest models that met the accuracy bar — see [docs/LLM.md](docs/LLM.md). |
| `LLM_MODEL` | unset | Forces one model for every task (overrides the per-task routing; normally leave unset). |
| `LLM_MAX_CALLS_PER_DOC` | `40` | Cap on AI requests per uploaded document (cached answers are free). |
| `DATA_DIR` | `backend/data` | Database, uploaded PDFs, sheet images, AI response cache. |
| `RENDER_DPI` | `150` | Resolution of the sheet images shown in the viewer. |
| `MAX_UPLOAD_MB` | `200` | Upload size limit. |
| `WORKERS` | `2` | Documents analyzed in parallel. |
| `CORS_ORIGINS` | `http://localhost:5173` | Allowed browser origins in development. |

Per-project options (waste factor, include existing work, hanger spacing, material catalog
and unit prices, AI on/off) are edited in the app's **Settings** tab.

**AI spend is kept to what geometry cannot do.** On a vector (CAD-exported) set the analysis
is purely geometric and makes no AI calls. The assists are used only to read the title block
of scanned or unreadable sheets and legend / schedule sheets the vector parser could not
read; answers are cached, budgeted per document, and never override what is drawn.

## How it works (pipeline)

```
PDF ─► extract linework, text, layers per page (PyMuPDF) + render sheet images
    ─► title blocks → sheet number / title / discipline / type
    ─► project legend: abbreviations, line types, symbols, fixture schedules
    ─► per plan sheet: views and scales (checked against dimension strings)
                       pipe labels · fixture tags
                       pipe network: line styles → graph → runs with system / size → fittings
                       fixtures: tags + legend symbols (riser diagrams not double counted)
    ─► review & edit in the browser ─► takeoff engine ─► CSV / Excel / marked-up PDF
```

All geometry is kept in PDF points in the page's displayed orientation, so detections,
manual edits and exports line up on rotated and cropped pages. Details:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Accuracy

On the synthetic test sets (drawn like the client's set, with exact ground truth) the full
stack — upload through export — measures pipe length within 0.1 % with the detected scale,
puts 100 % of pipe length on the right system and > 99 % on the right size, counts fittings
within 1 % and finds fixtures with 100 % precision and recall, including rotated pages,
layer-only systems, exploded CAD linework, a single pen for all systems and half-size
prints. A 7-sheet set analyzes in about 2 seconds. Full table and method:
[docs/ACCURACY.md](docs/ACCURACY.md).

## Current limitations and roadmap

- **Vector PDFs only for automatic detection.** Scanned / flattened sheets are recognized and
  flagged; the AI can already read their title blocks (sheet number and title), and all manual
  tools work on them (calibrate, draw pipe, count, count-by-example). Automatic detection on
  scans is the next milestone.
- Sheet text drawn as stroked lines (SHX fonts exported without text) cannot be read without
  the AI assist; pipes are still traced and the sheet asks for a scale calibration.
- Piping only — ductwork is out of scope.
- Validated on synthetic sets; real-world CAD exports vary, so the review step is part of the
  workflow by design.

## Project structure

```
backend/                FastAPI service (Python 3.12)
  app/pipeline/         PDF extraction and detection modules, orchestrator, AI assists
  app/takeoff/          takeoff engine, material catalog, CSV / Excel / PDF exports
  app/api/, services/   REST endpoints, persistence, validation
  tests/                unit, API and end-to-end tests; synthetic drawing generator (fixtures/synth)
  scripts/              evaluate.py (accuracy report), eval_pipes.py, eval_llm_models.py
frontend/               React + TypeScript web app (Vite, Tailwind, TanStack Query)
docs/                   ARCHITECTURE.md, API.md, ACCURACY.md, LLM.md
Dockerfile, docker-compose.yml, Makefile
```

## API

REST API under `/api`, documented in [docs/API.md](docs/API.md); interactive OpenAPI docs at
`http://localhost:8000/api/docs` while the server runs.
