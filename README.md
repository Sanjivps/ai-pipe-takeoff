# Estimator — AI Pipe Takeoff

Quantity takeoff for **plumbing and mechanical piping drawings**. Upload a PDF drawing set;
Estimator sorts the sheets, traces every pipe run, reads its size and system, counts fittings
and fixtures, and gives the estimator a drawing-first review screen to confirm or correct
anything before exporting the takeoff to CSV, Excel or a marked-up PDF.

## How it works for the estimator

1. **Create a project and upload the drawing set** (PDF, up to 200 MB and 500 pages by
   default — or the CAD file itself: DXF, or DWG when the ODA File Converter or LibreDWG's
   `dwg2dxf` is installed; each layout becomes a sheet with its exact viewport scale). Uploading the same file to a project twice is caught (it would count every
   sheet twice); a file whose analysis failed or was interrupted can be re-analyzed from the
   project page.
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
   Excel workbook, the company's own Excel takeoff form (uploaded once in Settings; columns
   matched automatically), or the original drawings marked up with the takeoff. Every
   export carries the approval status, and the Excel *Items* tab (or the per-item CSV) lists
   each counted pipe, fitting and fixture with its sheet and location. Pricing is not part
   of the takeoff, so cost columns appear only when a project turns them on.
6. **Approve and trace**: approve the takeoff to record who signed off and when (it says
   *Changed since approval* as soon as a quantity changes); every takeoff line has *Show on
   drawing*, and the **Activity** tab (and each item's and sheet's History in the viewer)
   lists every change — who, what, when, before → after.
7. **Validate against a manual takeoff**: on the **Compare** tab, upload an estimator's own
   takeoff (Excel or CSV, any layout — the header row and columns are found automatically
   and can be corrected). Pipe length by system and size, fittings, valves and fixtures are
   compared row by row (*Match*, *Over*, *Under*, *Missing in ours*, *Not in manual*), each row
   opens on the drawing, and the comparison exports as a workbook or a **feasibility report**
   (drawing characteristics, discrepancies, limitations and a proposed acceptance checklist —
   see [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)).

Step by step, with screenshots: the [user guide](docs/USER_GUIDE.md) for estimators, the
[administrator guide](docs/ADMIN_GUIDE.md) (users and roles, backups, updates, AI spend,
DWG, troubleshooting) and a 60–90 minute [training session](docs/TRAINING.md) with hands-on
exercises on the demo set and a competency checklist.

## Screenshots

Taken on the synthetic test set (no client data).

**Projects** — every bid with its sheet count, review progress and measured pipe.

![Project list](docs/screenshots/projects.png)

**Sheets** — the uploaded set, sorted and classified from the title blocks; plans are
analyzed, covers, legends and schedules are listed but skipped.

![Sheets of a project](docs/screenshots/sheets.png)

**Viewer** — every detected pipe, fitting and fixture drawn over the sheet, colored by system.

![Sheet viewer](docs/screenshots/viewer.png)

**Review** — step through the items that need a look (inferred sizes, unidentified systems,
low confidence), fix them in the inspector and mark them verified.

![Reviewing flagged items](docs/screenshots/viewer-review.png)

**Takeoff** — pipe by system, size and material with waste and sticks, fittings, fixtures
and hangers, the list of things to check before exporting, and the exports.

![Takeoff](docs/screenshots/takeoff.png)

## Quick start

Requirements: Python 3.12, Node 22 (or Docker).

```bash
make install     # backend venv + Python deps, frontend npm ci, backend/.env from the example
make dev         # API on http://localhost:8000, web app on http://localhost:5173 (Ctrl-C stops both)
```

Open **http://localhost:5173**, create a project and upload a PDF set (try
`backend/tests/fixtures/generated/set_basic.pdf`). If `python3.12` is not on your PATH, run
`make install PYTHON=/path/to/python3.12`. The AI assists are optional: put
`ANTHROPIC_API_KEY` in `backend/.env` to enable them.

Or run everything in one container:

```bash
docker compose up --build    # http://localhost:8000  (data persists in the estimator-data volume)
```

The container is published on `127.0.0.1` only. Before anyone else can reach it, read
[Deploying](#deploying).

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
| `LLM_MAX_CALLS_PER_DAY` | `300` | Cap on AI requests per UTC day for the whole install, counted on disk (about $4 a day at the measured worst case). `-1` = no daily cap. |
| `DATA_DIR` | `backend/data` | Database, uploaded PDFs, sheet images, AI response cache. |
| `RENDER_DPI` | `150` | Resolution of the sheet images shown in the viewer. |
| `OCR_ENABLED` | `1` | Read the text back (local OCR, nothing is sent anywhere) on vector sheets whose text is drawn as shapes, e.g. sets printed with "Microsoft Print to PDF". Adds about 15 s per such sheet. |
| `OCR_DPI` | `300` | Resolution those sheets are read at. |
| `OCR_WORKERS` | `0` | Worker processes that read (OCR) and trace pages in parallel; `0` = min(4, CPU cores - 2). Each holds one sheet at a time and peaks at about 1-3.5 GB on an 11x17 sheet read at 300-340 dpi. |
| `SCAN_DETECTION` | `1` | Trace scanned (image-only) sheets into pipes, labels and tags. Every item found on a scan is flagged for review. `0` = scans are left for manual takeoff. |
| `MAX_UPLOAD_MB` | `200` | Upload size limit. |
| `MAX_PAGES` | `500` | Page limit per uploaded PDF (checked before any analysis starts). |
| `WORKERS` | `2` | Documents analyzed in parallel. |
| `CORS_ORIGINS` | `http://localhost:5173` | Allowed browser origins in development. |
| `AUTH_REQUIRED` | empty (auto) | User accounts: sign-in is required as soon as one account exists; `true` also before the first one (the app shows first-run setup). See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | empty | Create the first admin at start-up when no account exists (headless deploys). |
| `SESSION_DAYS` | `14` | Sign-in sessions end after this many days without use. |
| `DATABASE_URL` | SQLite in `DATA_DIR` | Optional PostgreSQL: `postgresql+psycopg://…` (install `backend/requirements-postgres.txt`). |
| `APP_PASSWORD` | empty | Legacy shared password (browser prompt, any user name). Ignored once any user account exists. |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Host names the server answers to (comma-separated); blocks DNS-rebinding attacks on a laptop install. |
| `API_DOCS` | `1` | Serve the interactive API docs at `/api/docs`; set `0` on a hosted install. |

Per-project options (waste factor, include existing work, hanger spacing, material catalog,
AI on/off, the client Excel template and, optionally, unit prices) are edited in the app's
**Settings** tab.

**AI spend is kept to what geometry cannot do.** On a vector (CAD-exported) set the analysis
is purely geometric and makes no AI calls. The assists are used only to read the title block
of scanned or unreadable sheets and legend / schedule sheets the vector parser could not
read; answers are cached, budgeted per document and per day, and never override what is
drawn. The Settings tab says why the AI is off when it is (no key, turned off on the server,
or key rejected).

## Deploying

**On a server, use the production kit:** `sudo deploy/bootstrap.sh --domain takeoff.example.com
--email ops@example.com --admin you@example.com` installs Docker and runs the app behind
Caddy (automatic HTTPS, HSTS) with nightly verified backups (optional off-site copy), health
checks and JSON logs, from `docker-compose.prod.yml`; `deploy/ctl.sh` handles status,
backups, restore, upgrade and rollback. See [deploy/README.md](deploy/README.md) and the
runbook [docs/OPERATIONS.md](docs/OPERATIONS.md) (monitoring with `GET /api/health?deep=1`,
alerts, logs, scaling, key rotation). The steps below are what it does for you.

Out of the box the app has no sign-in and answers only on `localhost`: right for one
estimator on their own machine (`make dev` and `docker compose` both bind to `127.0.0.1`,
and requests for any other host name are refused). Before putting it where others can reach
it (details, backups and PostgreSQL in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)):

1. **Turn on user accounts and set your host name** in `backend/.env` (or the container
   environment): `AUTH_REQUIRED=true` and `ALLOWED_HOSTS=takeoff.example.com`. The first
   visit shows a setup page that creates the admin account (or set `ADMIN_EMAIL` /
   `ADMIN_PASSWORD` for a headless start); the admin then adds the team from **Manage users**
   as admins, estimators or view-only viewers. `/api/health` stays open for health checks.
   `ALLOWED_HOSTS` lists every name the app is reached by; anything else gets a 400.
2. **Run it behind an HTTPS reverse proxy** (Caddy, nginx, a cloud load balancer). Uvicorn
   already trusts the proxy's forwarded headers (`--proxy-headers`), so the session cookie
   is marked `Secure`. Set the proxy's body limit a little above `MAX_UPLOAD_MB` (e.g. nginx
   `client_max_body_size 201m`).
3. **Only then open the port**: `docker-compose.yml` binds `127.0.0.1:8000`; change it (or
   point the proxy at it on the same host) only when the app sits behind that proxy.
4. **Turn off the API explorer**: `API_DOCS=0`.
5. **Back up nightly**: `backend/scripts/backup.py backup --out <dir> --keep 14` (database
   snapshot plus uploaded drawings; safe while the server runs) and copy the archives off the
   machine. `restore` puts one back.
6. **Size the upload limits for your sets**: `MAX_UPLOAD_MB` (default 200) and `MAX_PAGES`
   (default 500) refuse oversized files at upload with a plain message. Each page is
   processed on its own, and a page with an unreasonable amount of linework or text is kept
   for manual takeoff instead of being analyzed, so one bad file cannot exhaust the server.

AI spend is capped per document (`LLM_MAX_CALLS_PER_DOC`) and per day for the whole install
(`LLM_MAX_CALLS_PER_DAY`); with sign-in in place only your team can upload, so only your
team can spend. Installs that used the shared `APP_PASSWORD` keep working until the first
account is created (**Set up sign-in** in the top bar); accounts then replace it.

## How it works (pipeline)

```
PDF ─► extract linework, text, layers per page (PDFium) + render sheet images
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

- **Scanned sheets are an AI draft.** Scanned / flattened sheets are traced from the image
  (lines, dashes and line weights, tag circles, local OCR of labels, tags, scale notes and
  title blocks) and analyzed like vector sheets, but every item is flagged for review and the
  sheet says "Detected from a scanned image — check sizes and runs". At ~170 dpi labels are
  about 5 px tall: most runs get a size, but pens that differ only by color merge, and the
  scale note of a half-size print must be checked by calibrating. Measured results are in
  [docs/SCANNED.md](docs/SCANNED.md); the CAD-exported PDF always gives better results. All
  manual tools work on scans (calibrate, draw pipe, count, count-by-example).
- Sheet text drawn as filled glyph outlines (sets printed with "Microsoft Print to PDF" and
  similar) is read back with local OCR, about 15 s per sheet; each such sheet says so, so the
  estimator checks sizes and tags. Text drawn as stroked lines (SHX fonts exported without
  text) is not OCR'd yet: pipes are still traced and the sheet asks for a scale calibration.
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
docs/                   USER_GUIDE.md, ADMIN_GUIDE.md, TRAINING.md, ARCHITECTURE.md, API.md, ACCURACY.md, LLM.md, ACCEPTANCE.md
deploy/                 production kit: bootstrap.sh, ctl.sh, Caddyfile, backup loop (docker-compose.prod.yml)
scripts/                generate_licenses.py (THIRD_PARTY_LICENSES.md)
.github/workflows/      CI: backend tests, accuracy gate, frontend checks, licence policy, Docker build
Dockerfile, docker-compose.yml, docker-compose.prod.yml, Makefile
```

All runtime dependencies are permissively licensed (PDFium via `pypdfium2`, `pikepdf`,
`reportlab`; no GPL/AGPL), so the product can be sold closed-source; see
[docs/ARCHITECTURE.md › Licensing](docs/ARCHITECTURE.md#licensing). Every third-party
component and its licence is listed in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)
(regenerate with `python3 scripts/generate_licenses.py`; CI checks the policy).

## API

REST API under `/api`, documented in [docs/API.md](docs/API.md); interactive OpenAPI docs at
`http://localhost:8000/api/docs` while the server runs (unless `API_DOCS=0`). With
`APP_PASSWORD` set every route but `/api/health` needs HTTP Basic auth; responses over 1 KB
are gzip-compressed. Highlights: `POST /api/projects/{id}/documents` refuses a file already
in the project with 409 (`?allow_duplicate=true` uploads it anyway) and oversized files with
413; `POST /api/documents/{id}/reanalyze` re-runs a failed or interrupted document;
count-by-example (`POST /api/sheets/{id}/fixtures/find-similar`) returns the new fixtures
and the matches already counted (`already_counted`); `GET /api/meta` reports the upload
limits and why the AI is off (`llm_reason`).
