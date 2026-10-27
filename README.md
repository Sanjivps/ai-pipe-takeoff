# Estimator — AI Pipe Takeoff

Quantity takeoff for **plumbing and mechanical piping drawings**, built for Client Fire
Protection. Add a drawing set; Estimator sorts the sheets, traces every pipe, reads its
size, system and material, counts fittings, valves and fixtures, and gives the estimator a
drawing-first review screen to confirm or correct anything before exporting the takeoff to
Excel, CSV or a marked-up PDF.

## What it does

- **Reads the set.** PDF (CAD exports, "Print to PDF" sets whose text is drawn as outlines —
  read back with local OCR — and scans), DXF, and DWG (converted on the server by the
  built-in converter). Sheet number, title,
  discipline and type come from each title block; legends, schedules and abbreviations from
  the set; views and scales from the drawing, checked against dimensions. A sheet printed to
  fit smaller paper is read at its true reduction from its paper outline (half size, flagged,
  when there is none). Sheets stamped for reference only, or noted or drawn as landlord /
  by-others work, start out of the takeoff with the reason.
- **Traces the piping.** Pipe with its system and size from the drawing's labels, line styles
  and CAD layers, with grid lines, equipment outlines and other non-pipe linework set aside;
  fittings with drainage names and the pipe's material, in-line valves and components,
  fixtures and specialties; vertical pipe floor to floor from riser marks, or on one-storey
  jobs from the isometric riser diagrams at heights from Settings (flagged *height assumed*
  until entered); couplings and hangers per material rule; the pipe material from labels, the
  specification sheets and the legend's below-floor line type. Existing work (`(E)` labels or
  the existing-work line weight) is kept apart; reference-only views (enlarged-plan callouts,
  the strip beyond a matchline, a second plan of the same rooms, isometric risers) are not
  counted twice.
- **Scanned sheets** are traced from the image and every item goes to review. At the client's
  ~170 dpi they are a starting point, not a takeoff (see [Accuracy and limits](#accuracy-and-limits)).
- **Review on the drawing.** Every item is drawn over the sheet, coloured by system: verify,
  edit, delete, draw a missing pipe, calibrate a scale, or box one symbol and let
  count-by-example find the rest. Notes and keyed notes are shown on the plan; branch sizes that
  differ from the fixture schedule are marked *Needs review*. A pipe with no system shows as
  *No system*.
- **Takeoff and exports.** Measured pipe by system, size and material with waste and sticks, fittings,
  couplings, a Valves & Specialties list, fixtures (named from the schedule; equipment and
  by-others connections marked) and hangers, per sheet and in total, with confirmed and
  *needs data* quantities apart — as a formatted Excel workbook, the company's own Excel
  template, CSV, or the drawings marked up. Pricing is off unless a project turns it on.
- **Approval and history.** Approve the takeoff (it says *Changed since approval* as soon as a
  quantity moves); every change is recorded with who, when, before and after; every line opens
  on the drawing.
- **Validation.** The Compare tab reads an estimator's own manual takeoff (Excel or CSV, any
  layout), compares it line by line (pipe by system and size, fittings, valves, fixtures) and
  exports a comparison report with an acceptance checklist.
- **Accounts** for admins, estimators and view-only users (role *View only*); only admins
  delete projects, and the Users page's *Activity* keeps account changes, sign-ins, failed
  sign-ins, lockouts and deleted projects. Optional vision-AI assists (Anthropic Claude) only
  where geometry cannot read the sheet, cached and capped; what they send is listed in
  [docs/LLM.md](docs/LLM.md#what-leaves-the-server).
- **Hardened for a hosted install.** Every upload is checked, and PDFs are read, drawn and
  OCR'd, in separate processes with time and memory limits, so a damaged or hostile PDF fails
  its own sheet, analysis or export and never the server; an estimator can **Stop** a running analysis, and every analysis has a
  time limit. A strict Content-Security-Policy, changes accepted only from the site's own
  address (`PUBLIC_ORIGIN`, no cross-site access unless `CORS_ORIGINS` lists it), and a
  dependency vulnerability audit in `make ci` and CI.

![Sheet viewer](docs/screenshots/viewer.png)

![Takeoff](docs/screenshots/takeoff.png)

Screenshots are of the synthetic demo set; more in the [user guide](docs/USER_GUIDE.md).

## Quick start

Requirements: Python 3.12 and Node 22 (or Docker).

```bash
make install     # backend venv + Python deps, frontend npm ci, backend/.env from the example
make dev         # API on http://localhost:8000, web app on http://localhost:5173 (Ctrl-C stops both)
```

Open **http://localhost:5173**, create a project and add a drawing set (try
`backend/tests/fixtures/generated/set_basic.pdf`, a one-storey store whose vertical pipe comes
from its riser diagrams; `set_extended.pdf` for two floors of risers, valves and
specifications; `set_landlord.pdf` for a landlord sheet that starts out of the takeoff). If `python3.12` is not on your PATH: `make install PYTHON=/path/to/python3.12`.
Other ports: `make dev API_PORT=8100 WEB_PORT=5180`. The AI assists are optional: put
`ANTHROPIC_API_KEY` in `backend/.env`, or `LLM_DISABLED=1` to keep them off.

Or in one container, on `127.0.0.1:8000` only, data in the `estimator-data` volume:

```bash
docker compose up --build
```

Checks: `make ci` runs every CI job on this machine (backend, PostgreSQL migrations and accounts,
accuracy, frontend, licences, dependency audit, Docker image; the PostgreSQL and Docker jobs need
Docker running) —
run it before pushing. GitHub Actions runs the same jobs on pull requests, once a night when `main`
changed, and by hand (Actions › CI › Run workflow), so the private repository stays inside the free
Actions minutes. The jobs one by one:

```bash
cd backend && LLM_DISABLED=1 .venv/bin/pytest -o addopts="" -q     # backend tests
backend/.venv/bin/python backend/scripts/check_accuracy.py        # accuracy vs the committed baseline
backend/.venv/bin/python backend/scripts/evaluate.py --write      # accuracy report -> docs/ACCURACY.md (make eval)
cd frontend && npm run typecheck && npm run lint && npm run test && npm run build
python3.12 scripts/generate_licenses.py --check                   # licence policy
scripts/ci_local.sh audit                                         # known vulnerabilities (pip-audit, npm audit)
```

`make help` lists the other targets (`ci`, `test`, `eval`, `build`, `docker`, `up`, `clean`).

## Configuration

Settings come from environment variables or `backend/.env` (a copy of `backend/.env.example`;
never committed). The ones most installs touch:

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY`, `LLM_DISABLED` | empty, `0` | Optional vision-AI assists (docs/LLM.md); capped by `LLM_MAX_CALLS_PER_DOC` (40) and `LLM_MAX_CALLS_PER_DAY` (300) |
| `DATA_DIR`, `DATABASE_URL` | `backend/data`, SQLite | Where drawings, renders and the database live; PostgreSQL optional |
| `MAX_UPLOAD_MB`, `MAX_PAGES`, `WORKERS` | 200, 500, 2 | Upload limits; documents analyzed at once |
| `OCR_WORKERS`, `OCR_THREADS` | auto | Processes that read / trace pages in parallel (min(4, cores − 2)) and threads per process |
| `SCAN_DETECTION` | `1` | Trace scanned sheets; `0` leaves them for manual takeoff |
| `DETECTOR_MODEL` | empty | Symbol detector model for scans; none is installed by default (docs/DETECTOR.md) |
| `AUTH_REQUIRED`, `ALLOWED_HOSTS`, `API_DOCS` | auto, localhost, `1` | Sign-in, host names served, API explorer — set for any shared install |
| `PUBLIC_ORIGIN`, `CORS_ORIGINS`, `CONTENT_SECURITY_POLICY` | empty | The site's own address (changes accepted from it), other sites allowed to call the API (none), browser security policy (built-in) |
| `PAGE_TIMEOUT_S`, `OCR_PAGE_TIMEOUT_S`, `READER_MEMORY_MB`, `JOB_TIMEOUT_MIN` | 300, 1800, 6144, 240 | Limits of the processes that read uploaded files, and of one analysis (docs/OPERATIONS.md › 4.10) |
| `LOG_FORMAT`, `SENTRY_DSN`, `HEALTH_TOKEN` | text, off, empty | Monitoring (docs/OPERATIONS.md) |

Every variable, with the production-only ones (`DOMAIN`, backups, off-site copy): the
[settings reference](docs/ARCHITECTURE.md#settings-reference) and `deploy/env.example`.
Per-project options — waste, existing work, materials and specification rules, floor levels
and typical floor height, single-storey heights and rough-ins, coupling rules, hanger spacing
per material, AI on/off, the Excel template, pricing — are in each project's **Settings** tab.

## Deploying

Out of the box the app has no sign-in and answers only on `localhost`. For a team, use the
production kit: `sudo deploy/bootstrap.sh --domain takeoff.example.com --email ops@example.com
--admin you@example.com` installs Docker and runs the app behind Caddy (automatic HTTPS) with
nightly verified backups, an optional off-site copy, health checks and JSON logs;
`deploy/ctl.sh` handles status, backups, restore, upgrade and rollback. Read
[deploy/README.md](deploy/README.md) first, then [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
(accounts, HTTPS behind your own proxy, PostgreSQL) and the runbook
[docs/OPERATIONS.md](docs/OPERATIONS.md).

## Accuracy and limits

- **Synthetic sets** with exact ground truth (vector, rotated, layer-only, exploded, one pen,
  half-size, outlined text, stroked SHX text): pipe length within 0.1 %, 100 % of length on the
  right system, > 99 % right size, fittings within 1 %, fixtures 100 % precision and recall
  ([docs/ACCURACY.md](docs/ACCURACY.md); CI fails on a regression).
- **Scans**: half-size synthetic scans at ~170–200 dpi measure +0.7 % / +7.2 % LF with 95–98 %
  of pipe found and 3–12 % false pipe; at 300 dpi −1.4 %. On the client's 170 dpi scan pipe
  length is 0.7–1.3x our vector reading of the same sheets with about half of it covered, so
  there detection is a starting point for review. Sheet numbers, titles, scales and
  enlarged-plan fixtures are dependable
  ([docs/SCANNED.md](docs/SCANNED.md)). The symbol detector is parked until it is retrained on
  reviewed client sheets ([docs/DETECTOR.md](docs/DETECTOR.md)).
- **Reduced prints** are read at their true reduction when the paper outline is drawn;
  without one, half size is assumed at low confidence. Either way the sheet says so and the
  estimator confirms the scale against a dimension.
- **Vertical pipe on one-storey jobs** depends on heights the drawings rarely print; until the
  job's heights are entered in Settings those lines are marked *height assumed*.
- **Not yet measured against an estimator's manual takeoff** of the client's drawings; that
  comparison is the real acceptance test ([docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)).
- Piping only; ductwork is excluded. Text drawn as stroked SHX lines or glyph outlines is read
  with local OCR and flagged on the sheet (check sizes and tags).

Status, open items and what is needed from the client:
[docs/REMAINING_WORK.md](docs/REMAINING_WORK.md).

## Documentation

| For | Document |
|---|---|
| Estimators | [User guide](docs/USER_GUIDE.md) · [Training session](docs/TRAINING.md) (60–90 min, exercises, checklist) |
| Taking over the system | [Handover](HANDOVER.md) (what is delivered, how to run and develop it, what is open, the transfer checklist) · [Changelog](CHANGELOG.md) |
| Administrators | [Admin guide](docs/ADMIN_GUIDE.md) · [Production install](deploy/README.md) · [Deployment](docs/DEPLOYMENT.md) · [Operations runbook](docs/OPERATIONS.md) |
| Developers | [Architecture](docs/ARCHITECTURE.md) (pipeline, module map, settings, CI) · [HTTP API](docs/API.md) · [Frontend](frontend/README.md) · [AI assists and cost](docs/LLM.md) · [Symbol detector](docs/DETECTOR.md) |
| Results | [Accuracy](docs/ACCURACY.md) · [Scanned drawings](docs/SCANNED.md) · [Acceptance checklist](docs/ACCEPTANCE.md) · [Status and remaining work](docs/REMAINING_WORK.md) |
| Legal | [Third-party licences](THIRD_PARTY_LICENSES.md) |

The REST API lives under `/api`; interactive docs at `http://localhost:8000/api/docs` while
`API_DOCS=1`.

## Repository layout

```
backend/app/pipeline/   drawing analysis: PDF / DXF extraction, OCR, scan tracing, views and
                        scales, labels, pipes, fittings, fixtures, components, risers, notes,
                        specifications, symbol detector (inference), AI assists
backend/app/takeoff/    takeoff engine (incl. vertical pipe, couplings) and CSV / Excel / PDF exports
backend/app/benchmark/  manual-takeoff reading, comparison, comparison report
backend/app/            API routers, services, accounts, history, health and logging
backend/alembic/        database migrations (applied at start-up; `python -m app.db upgrade`)
backend/detector/       symbol detector training (PyTorch, training only)
backend/scripts/        evaluate / check_accuracy, eval_*, backup, training-data export, training
backend/tests/          unit, API and end-to-end tests; synthetic drawing generator
frontend/               React + TypeScript web app
tools/dwg2dxf/          DWG to DXF converter (.NET, ACadSharp), built into the Docker image
deploy/                 production kit (bootstrap.sh, ctl.sh, Caddyfile, backup loop)
docs/                   guides, references and measured results
scripts/                generate_licenses.py
.github/                CI workflow and Dependabot
```

## Licensing

Estimator's own code is proprietary. Every runtime dependency is permissively licensed or
weak-copyleft used unmodified (PDFium via `pypdfium2`, `pikepdf`, `reportlab`, RapidOCR with
the PP-OCR models, onnxruntime, the DWG converter on ACadSharp and .NET; no GPL / AGPL), so the
product can be delivered closed-source. What the few weak-copyleft components (MPL, LGPL) ask is
explained in plain English at the top of the licence list.
PyTorch, ONNX and onnxscript are used only to train the symbol detector and are never shipped.
The full list is [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md), regenerated with
`python3.12 scripts/generate_licenses.py` (`--image <tag>` adds the Docker image's Debian
packages); CI checks the policy.
