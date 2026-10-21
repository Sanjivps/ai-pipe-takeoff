# HTTP API

Base path `/api`. JSON unless noted. Models are in `backend/app/schemas.py`
(mirrored in `frontend/src/api/types.ts`). IDs are UUID4 hex strings.
Errors: `{"detail": "..."}` with 4xx/5xx.

## Meta
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | | `{"status":"ok","llm_available":bool,"version":str}` |
| GET | `/meta` | | `systems.meta_payload()` + `{"llm_available": bool, "max_upload_mb": int}` |

## Projects & settings
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/projects` | | `ProjectOut[]` (newest first, with stats) |
| POST | `/projects` | `ProjectCreate` | `ProjectOut` (201) |
| GET | `/projects/{pid}` | | `ProjectOut` |
| PATCH | `/projects/{pid}` | `ProjectUpdate` | `ProjectOut` |
| DELETE | `/projects/{pid}` | | 204 (removes files too) |
| GET | `/projects/{pid}/settings` | | `ProjectSettings` (materials filled with defaults when empty) |
| PUT | `/projects/{pid}/settings` | `ProjectSettings` | `ProjectSettings` |

## Documents & jobs
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/projects/{pid}/documents` | multipart `file` (PDF) | `UploadResult` (201) — starts `analyze_document` job |
| GET | `/projects/{pid}/documents` | | `DocumentOut[]` |
| DELETE | `/documents/{did}` | | 204 (removes its sheets/items/files) |
| GET | `/documents/{did}/file` | | original PDF (`application/pdf`) |
| GET | `/jobs/{jid}` | | `JobOut` |
| GET | `/projects/{pid}/jobs?active=true` | | `JobOut[]` |

## Sheets
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/sheets` | | `SheetOut[]` ordered by document, page |
| GET | `/sheets/{sid}` | | `SheetDetail` (sheet + pipes + fittings + fixtures + style_stats) |
| PATCH | `/sheets/{sid}` | `SheetUpdate` | `SheetOut` — `""` (or blank) clears `sheet_number` / `title`; edited fields survive re-analysis |
| GET | `/sheets/{sid}/image` | | PNG (rendered at `image_dpi`) |
| GET | `/sheets/{sid}/thumb` | | PNG |
| POST | `/sheets/{sid}/scale` | `ScaleSet` | `SheetOut` (pipe `length_ft` recomputed) |
| POST | `/sheets/{sid}/reanalyze` | `ReanalyzeRequest` | `JobOut` (202) |

## Takeoff items
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/sheets/{sid}/pipes` | `PipeCreate` | `PipeOut` (201, source=manual) |
| PATCH | `/pipes/{id}` | `PipeUpdate` | `PipeOut` (status→edited unless status given) |
| DELETE | `/pipes/{id}` | | 204 |
| POST | `/sheets/{sid}/fittings` | `FittingCreate` | `FittingOut` |
| PATCH | `/fittings/{id}` | `FittingUpdate` | `FittingOut` |
| DELETE | `/fittings/{id}` | | 204 |
| POST | `/sheets/{sid}/fixtures` | `FixtureCreate` | `FixtureOut` |
| PATCH | `/fixtures/{id}` | `FixtureUpdate` | `FixtureOut` |
| DELETE | `/fixtures/{id}` | | 204 |
| POST | `/sheets/{sid}/items/bulk` | `BulkItems` | `SheetDetail` |
| POST | `/sheets/{sid}/fixtures/find-similar` | `FindSimilarRequest` | `FindSimilarResult` |

## Takeoff & export
| Method | Path | Query | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/takeoff` | `include_existing`, `sheet_ids` (comma list) | `Takeoff` |
| GET | `/projects/{pid}/export.csv` | same | `text/csv` attachment |
| GET | `/projects/{pid}/export.xlsx` | same | xlsx attachment (Summary, Pipe, Fittings, Fixtures, Hangers, By Sheet, Sheets) |
| GET | `/projects/{pid}/export.pdf` | | marked-up drawings PDF attachment |

Static: `/files/...` is NOT exposed; images are only served via the sheet endpoints.
In production the backend also serves the built SPA from `frontend/dist` with an
`index.html` fallback for client-side routes.

## Field notes

* **Scale** (`ScaleOut.source`): `text` (scale note), `measured` (from dimension strings —
  e.g. a half-size print whose note says 1/4" but whose dimensions measure 1/8"; comes with
  a `warning`), `calibrated` (set by the estimator), `llm`, `default`, `none`.
* **Existing work**: `PipeOut.existing` and `FittingOut.existing` (a fitting is existing when
  every pipe it joins is). `FittingCreate.existing` / `FittingUpdate.existing` are optional
  (`null` = new / unchanged); `BulkItems.existing` applies to pipes and fittings. The
  takeoff's `include_existing` (default: project setting) applies to both; included existing
  items are separate lines flagged `existing` with an `(E)` description.
* **Takeoff lines**: `TakeoffLine.by_sheet` maps sheet number → quantity before waste (LF or
  EA; hangers are apportioned by pipe length so they add up exactly, a sheet may round to 0
  and be omitted); fixture lines carry `tag` (e.g. `"WC-1"`).
* **Project stats**: `ProjectStats.total_pipe_ft` = measured NEW pipe on included sheets;
  `existing_pipe_ft` = measured existing pipe on included sheets.
* **Sheet warnings** include extraction problems reported by the PDF reader
  (`PageData.warnings`, e.g. damaged content), scale warnings, and why detection was skipped.
* **Jobs**: `JobOut.message` is written for the estimator ("Reading page 3 of 18",
  "Analyzing P1.0A (sheet 2 of 4)", "Done — 4 of 7 sheets analyzed: …").

Interactive OpenAPI docs: `/api/docs` (schema at `/api/openapi.json`).
