# HTTP API

Base path `/api`. JSON unless noted. Models are in `backend/app/schemas.py`
(mirrored in `frontend/src/api/types.ts`). IDs are UUID4 hex strings.
Errors: `{"detail": "..."}` with 4xx/5xx; `detail` is a sentence written for the estimator.
Quotas per signed-in account (`app/auth/quotas.py`): more than `API_READS_PER_MINUTE` (3000)
reads or `API_WRITES_PER_MINUTE` (3000) changes in a minute get 429 with `Retry-After` (the
`/auth/*` endpoints and `/health` are not counted). The web app's client waits `Retry-After`
(at most 60 s) and retries a change that got 429, up to 3 times (`frontend/src/api/client.ts`).

**Access.** Requests whose `Host` is not in `ALLOWED_HOSTS` get 400. Responses over 1 KB are
gzip-compressed when the client accepts it. `/api/docs` and `/api/openapi.json` exist only
while `API_DOCS` is on. Sign-in (see *Accounts* below and docs/DEPLOYMENT.md):

- **No account yet** (a local install): every route is open, unless `AUTH_REQUIRED=true`
  (then everything but `/health` and the public auth endpoints answers 401 *"Create the first
  admin account to start."*) or the legacy `APP_PASSWORD` is set (then every route except
  `/health` needs HTTP Basic auth: any user name, that password; 401 with
  `WWW-Authenticate: Basic` otherwise).
- **Once an account exists**: every `/api` route except `/health`, `/metrics` and `/auth/status|login|setup|logout`
  needs the session cookie `estimator_session` (HttpOnly, SameSite=Lax, Secure over HTTPS),
  401 `{"detail":"Sign in required"}` otherwise (no `WWW-Authenticate`, so browsers don't
  prompt). `APP_PASSWORD` is then ignored. The built web app's files stay public.
- **CSRF:** a POST/PUT/PATCH/DELETE sent with a session (or Basic credentials), and any
  sign-in/setup request, gets 403 when its `Origin` (or `Referer`) is another site: it must
  match the request's `Host` (or `X-Forwarded-Host`, only while `PUBLIC_ORIGIN` is not set), `PUBLIC_ORIGIN`, an entry of `CORS_ORIGINS`
  (empty by default: no cross-site access), or be loopback-to-loopback. Requests with neither header (scripts) are allowed.
- **Temporary password:** a signed-in account with `must_change_password` (new account, or
  reset by an admin) gets 403 `{"detail":"Choose your own password before continuing."}` for
  every `/api` route (reads included) except `/health` and `/auth/status|me|password|logout|login`,
  until it has set its own password with `POST /auth/password`.
- **Roles:** `viewer` accounts get 403 `{"detail":"View-only accounts can't make changes."}`
  for every non-GET/HEAD/OPTIONS request except `/auth/logout` and `/auth/password`;
  `/users` needs `admin` (403 *"Only admins can do this."*).
- Handlers read the signed-in user from `request.state.user`: an object with `id`, `email`,
  `name`, `role` (`admin`|`estimator`|`viewer`), or `None` (no one signed in, e.g. a local
  install without accounts). Dependencies: `app.auth.CurrentUser`, `SignedInUser`, `AdminUser`.

## Meta
| Method | Path | Body | Returns |
|---|---|---|---|
| GET, HEAD | `/health` | | `{"status":"ok","llm_available":bool,"version":str}` (HEAD: same status, no body) |
| GET | `/metrics` | | Prometheus text format 0.0.4 (`app/metrics.py`): request counts and times, the analysis queue and run times, every health check's status, disk, backups, AI calls, projects and accounts. Same access as the deep report's details (admin session, loopback, `X-Health-Token` or `Authorization: Bearer $HEALTH_TOKEN`); others get 403. Never needs a session. See docs/OPERATIONS.md › Metrics |
| GET, HEAD | `/health?deep=1` | | `HealthReport` (`app/schemas_ops.py`): `status` ok/warn/fail, `version`, `uptime_s`, `checks` (`database`, `disk`, `ocr`, `jobs`, `backups`, `ai`, `auth`, each `{status, detail, data}`) and `alerts`; **503 when any check fails**. `detail`/`data`/`alerts` only for signed-in admins (the session cookie is read, never required), loopback callers and header `X-Health-Token: $HEALTH_TOKEN` (others get statuses only). See docs/OPERATIONS.md |
| GET | `/meta` | | `systems.meta_payload()` + `{"llm_available": bool, "llm_reason": "no_key" \| "disabled_by_server" \| "key_rejected" \| null, "max_upload_mb": int, "max_pages": int}` |

## Accounts
Models in `backend/app/auth/schemas.py`. Passwords: at least `PASSWORD_MIN_LENGTH` (12) characters, not common or leaked, not a keyboard run (docs/DEPLOYMENT.md > How sign-in works); `GET /api/auth/status` returns `password_min_length`, and a user's `password_change_reason` (`temporary` or `policy`) says why `must_change_password` is set.

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/auth/status` | | `AuthStatus` `{"mode": "open"\|"password"\|"setup"\|"accounts", "auth_required": bool, "setup_required": bool, "user": AuthUserOut\|null}` — public; what the web app shows first |
| GET | `/auth/me` | | `AuthUserOut` `{id, email, name, role, must_change_password}`; 401 when not signed in (403 on an install without accounts) |
| POST | `/auth/login` | `{"email", "password"}` | `AuthUserOut` + session cookie. 401 *"Email or password is incorrect."* (same for unknown emails and deactivated accounts); 429 with `Retry-After` after `LOGIN_MAX_FAILURES` failures for an account (locked `LOGIN_LOCKOUT_MINUTES`) or 30 failures from one address in 15 min; 401 while no account exists |
| POST | `/auth/logout` | | 204, clears the cookie and ends the session (idempotent) |
| POST | `/auth/password` | `{"current_password", "new_password"}` | 204; signs out the user's other sessions. 422 wrong current password / weak or unchanged new password |
| POST | `/auth/setup` | `{"email", "name", "password"}` | `AuthUserOut` (201) + session cookie: creates the first account (an admin). 409 once any account exists |
| GET | `/users` | | `UserOut[]` `{id, email, name, role, active, must_change_password, locked_until, created_at, last_login_at}` (admins) |
| POST | `/users` | `{"email", "name", "role"="estimator", "password"?}` | `UserResult` `{"user": UserOut, "temporary_password": str\|null}` (201). Without `password` a temporary one is generated and returned once; the user must choose their own at first sign-in. 409 email taken |
| GET | `/users/history` | `limit` (1–200, default 50), `before` (event id), `kind` (comma-separated `accounts`, `sign_ins`, `projects`; default all) | `AuditEventOut[]` (admins), newest first, every install-wide event (`project_id` null): account changes (`entity_type` `user`; actions `create`, `update` (name, role, password reset), `deactivate`, `reactivate`), sign-in activity (`user`; `sign_in`, `sign_out`, `sign_in_failed` (an existing account: wrong password or deactivated; `after` has `ip`, `user_agent`, `reason`), `lock` (the attempt that locked the account); unknown emails and attempts refused while locked are only logged) and deleted projects (`entity_type` `project`, `action` `delete`, `entity_id` the old project id; `before` has `name`, `client`, `created_at` and the counts `drawing_sets`, `sheets`, `pipes`, `fittings`, `fixtures`, `manual_takeoffs`, `history_events`). Never holds a password. A database created before install-wide events cannot hold them until upgraded (`audit_events.project_id` NOT NULL): they are then skipped and logged |
| GET | `/users/{uid}` | | `UserOut` |
| PATCH | `/users/{uid}` | `{"name"?, "role"?, "active"?, "reset_password"?: bool, "password"?}` | `UserResult`. A reset (generated or given password) unlocks the account and signs it out everywhere. Admins can't demote, deactivate or reset themselves (403); the last active admin can't be removed (409) |
| DELETE | `/users/{uid}` | | 204 — deactivates (signs out everywhere, blocks sign-in; the account is kept for history). `PATCH {"active": true}` restores it |

## Projects & settings
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/projects` | | `ProjectOut[]` (newest first, with stats; the figures from each project's takeoff — `measured_pipe_ft`, `vertical_pipe_ft`, `items_to_review`, the approval's `stale` — are cached and rebuilt in the background after every change, see `services/takeoff_cache.py`) |
| POST | `/projects` | `ProjectCreate` | `ProjectOut` (201) |
| GET | `/projects/{pid}` | | `ProjectOut` |
| PATCH | `/projects/{pid}` | `ProjectUpdate` | `ProjectOut` |
| DELETE | `/projects/{pid}` | | 204 (removes files and the project's own history too). **Admins only** once user accounts exist (403 *"Only an admin can delete a project. Ask an admin to delete it."* for estimators; 401 signed out); anyone on an install without accounts. Records an install-wide `project` / `delete` event (see `/users/history`) that outlives the project |
| GET | `/projects/{pid}/settings` | | `ProjectSettings` (materials filled with defaults when empty) |
| PUT | `/projects/{pid}/settings` | `ProjectSettings` | `ProjectSettings` (the stored `export_template` and `spec_rule_edits` are always kept; they are managed by `/export-template` and `/material-rules`) |
| GET | `/projects/{pid}/material-rules` | | `SpecMaterialRulesOut` (`app/schemas_specs.py`): `rules` — pipe material rules read from the project's specification sheets, specific first (location / size-limited before general): `key` (`section\|paragraph\|system\|location\|min-max`), `system`, `location` (`above_grade` / `below_grade` / null = any), `min_size_in` / `max_size_in`, `material` (edited), `material_code` (`CI_NOHUB`, `PVC_SCH40`, `CU_L` …), `stick_length_ft`, `enabled`, `edited`, `derived_material` / `derived_stick_length_ft` (as read), `source` {`sheet_id`, `sheet_number`, `section`, `section_title`, `paragraph`, `text`, `bbox`, `read_by` `parser`/`ai`}; `sections` — every CSI section found (number, title, paragraphs, sheet); `unstructured` — piping sections that name a material but could not be read as rules |
| PATCH | `/projects/{pid}/material-rules/{key}` | `SpecRuleUpdate` (`material?`, `stick_length_ft?` 0–100, `enabled?`) | `SpecMaterialRuleOut`; stored as an edit in `ProjectSettings.spec_rule_edits` and recorded in the history. 404 unknown key (URL-encode the key) |
| DELETE | `/projects/{pid}/material-rules/{key}` | | `SpecMaterialRuleOut` back as the specification says (or `null` when the rule is gone) |
| POST | `/projects/{pid}/export-template` | multipart `file` (.xlsx / .xltx, up to 10 MB) | `ExportTemplateInfo` (201). Stores the client's Excel form (replacing an earlier one) and detects the worksheet, header row, first data row and the column of each takeoff field from the header names (fuzzy: `Desc.`, `Qty`, `U/M`, `Pipe Size`, `Qty w/ Waste`, `Dwg Ref` …; pricing columns are never matched). Nothing recognizable: kept with no columns for manual mapping. 415 not a workbook name; 413 too large; 422 old `.xls`, macro-enabled, damaged or not a workbook |
| GET | `/projects/{pid}/export-template` | | `ExportTemplateInfo`: `template` (the `ExportTemplate` mapping), `sheets`, `columns` (header row: letter, header text, mapped field), `fields` (what can be mapped), `rows_available` / `footer_row` (blank rows before the form's totals or footer; `null` = no limit), `line_count`, `preview` (first 5 rows as written: letter -> value), `warnings` (plain sentences: unmapped description or quantity, shapes or header pictures that are not kept). 404 when none |
| PUT | `/projects/{pid}/export-template` | `ExportTemplateUpdate` (`sheet?`, `header_row?`, `start_row?`, `columns?` field -> letter, `categories?`, `add_items_sheet?`) | `ExportTemplateInfo`. A new `sheet` / `header_row` without `columns` re-detects the columns there. 422: a column used twice, a bad letter, an unknown field, an unknown sheet, `start_row` not below `header_row`, no categories |
| DELETE | `/projects/{pid}/export-template` | | 204 (removes the file and the mapping; 404 when none) |
| GET | `/projects/{pid}/export-template/sources` | | `ExportTemplateSource[]`: other projects with a template on file (`project_id`, `project_name`, `filename`, `uploaded_at`), most recently updated first, to reuse a company form |
| POST | `/projects/{pid}/export-template/copy` | `{source_project_id}` | `ExportTemplateInfo` (201). Copies the other project's template file and its mapping (replacing any template here; the two stay independent). 404 unknown project or the source has no template; 422 the project itself |

## Documents & jobs
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/projects/{pid}/documents` | multipart `file` (PDF, DXF or DWG — recognized from the file's first bytes); query `allow_duplicate` (default false) | `UploadResult` (201) — starts `analyze_document` job. 409 when the same bytes are already in the project (unless `allow_duplicate=true`; the message names the earlier upload); 413 over `MAX_UPLOAD_MB` (checked from `Content-Length` and while a chunked body streams) or over `MAX_PAGES` pages (sheets for a DXF); 429 with `Retry-After` when the account has uploaded `UPLOADS_PER_USER_PER_DAY` files or would pass `UPLOAD_MB_PER_USER_PER_DAY` MB in the last 24 hours; 415 not a PDF / DXF / DWG, a DWG while no converter is installed ("DWG files need conversion — save as DXF or PDF from AutoCAD/Revit, or ask your administrator to install the ODA File Converter."), or an IFC model ("IFC models are not supported yet; export sheets as PDF or DXF."); 422 damaged, password-protected or empty PDF, unreadable or empty DXF. `DocumentOut.source_format` is `pdf`, `dxf` or `dwg`; a DXF's `page_count` is its sheet count (0 for a DWG, or a DXF over 40 MB, until the analysis has read it) |
| GET | `/projects/{pid}/documents` | | `DocumentOut[]` |
| POST | `/documents/{did}/reanalyze` | | `JobOut` (202) — analyzes a file again from scratch, rebuilding its sheets. Only for a document with status `error` (failed or interrupted by a restart; 409 otherwise, and 409 while a job for it is active); 404 when the uploaded file is gone |
| DELETE | `/documents/{did}` | | 204 (removes its sheets/items/files) |
| GET | `/documents/{did}/file` | | original PDF (`application/pdf`); for a DXF / DWG, the PDF of its sheets written by the analysis (`<name>.pdf`) |
| GET | `/jobs/{jid}` | | `JobOut` |
| POST | `/jobs/{jid}/cancel` | | `JobOut` — stops a queued or running job (the web app's **Stop** on an analysis): it ends with status `error`, message `Stopped` and error *"<name> stopped the analysis."*, and the processes reading its file are killed (usually within a second). A stopped document analysis can be run again (`POST /documents/{did}/reanalyze`). 409 *"This analysis has already finished."*; 403 for view-only accounts |
| GET | `/projects/{pid}/jobs?active=true` | | `JobOut[]` (with `active=true`: analysis jobs only; count-by-example jobs are followed with the endpoint below) |
| GET | `/jobs/{jid}/find-similar` | | `{"job": JobOut, "result": FindSimilarResult \| null}` for a `find_similar` job (`result` once `done`); 404 for other job kinds |

## Sheets
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/sheets` | | `SheetOut[]` ordered by document, page |
| GET | `/sheets/{sid}` | | `SheetDetail` (sheet + pipes + fittings + fixtures + style_stats) |
| PATCH | `/sheets/{sid}` | `SheetUpdate` | `SheetOut` — `""` (or blank) clears `sheet_number` / `title`; edited fields survive re-analysis |
| GET | `/sheets/{sid}/image` | | PNG (rendered at `image_dpi`) |
| GET | `/sheets/{sid}/thumb` | | PNG |
| GET | `/sheets/{sid}/notes` | | `SheetNotesOut`: `blocks` (general / keyed notes as printed: `heading`, `kind`, `bbox`, `items[{number, text, bbox, markers}]`), `markers` (keyed-note numbers found on the drawing in a hexagon / circle / diamond: `number`, `bbox`, `shape`, `block`, `item`), `specifications` (CSI sections on this sheet), `schedule_flags` (branches whose drawn size differs from the fixture connection schedule: `pipe_id`, `fixture_tag`, `system`, `schedule_size_in`, `drawn_size_in`, `reason`, `resolved` once the pipe is verified / edited), `read` (false: analyzed before notes were read — re-analyze) |
| POST | `/sheets/{sid}/scale` | `ScaleSet` | `SheetOut` (pipe `length_ft` recomputed). With `view_id` only that view changes. Without it the sheet scale changes, and so do the views that follow it; a view with its own different scale keeps it, NTS risers/details stay NTS unless every view is NTS (then the scale overrides the note); `NTS` makes every view NTS. Scales outside 0.01–10,000 pt/ft are refused (422). The new scale is recorded as `source: calibrated` ("Set by you") and clears the scale warnings it settles. `print_factor` (0.1–1, instead of a scale) picks the print size: every view whose scale has a `printed_pts_per_ft` (only `view_id` when given) takes printed × factor, keeps `printed_pts_per_ft` / `print_sizes` so another size can be picked, and the history says "Set the print size of P1.0A to Half size (22 × 34): lengths use 1/8" = 1'-0""; 422 when nothing on the sheet depends on the print size |
| POST | `/sheets/{sid}/scale/restore` | `ScaleRestore` (`scale`, `views: [{id, scale}]`, `warnings`, as an earlier `SheetOut` showed them) | `SheetOut` (undo of a scale change: the sheet's and the listed views' scales back exactly as they were — source, text, confidence, warning — and the scale warnings the change cleared; other warning text is ignored; pipe `length_ft` recomputed; history action `scale`, summary ending "(undo)", worded after what changed back: the sheet scale, or when only one view's scale changed that view ('Set view "WATER RISER" on P1.0 back to not to scale (undo)', `view_id` in `before`/`after`); 409 when a listed view no longer exists) |
| POST | `/sheets/{sid}/reanalyze` | `ReanalyzeRequest` | `JobOut` (202). A scale the estimator set (sheet or view, `source: calibrated`) is kept, and every pipe — kept reviewed and manual ones too — is re-measured with the final scale |

## Takeoff items
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/sheets/{sid}/pipes` | `PipeCreate` | `PipeOut` (201, source=manual) |
| PATCH | `/pipes/{id}` | `PipeUpdate` | `PipeOut` (status→edited unless status given; `status: verified` needs a size and a system, after this request's changes, else 422 "Set a size before you verify this pipe.") |
| DELETE | `/pipes/{id}` | | 204 |
| POST | `/sheets/{sid}/fittings` | `FittingCreate` | `FittingOut` |
| PATCH | `/fittings/{id}` | `FittingUpdate` | `FittingOut` (`status: verified` needs a system, else 422) |
| DELETE | `/fittings/{id}` | | 204 |
| POST | `/sheets/{sid}/fixtures` | `FixtureCreate` | `FixtureOut` |
| PATCH | `/fixtures/{id}` | `FixtureUpdate` | `FixtureOut` |
| DELETE | `/fixtures/{id}` | | 204 |
| POST | `/sheets/{sid}/items/bulk` | `BulkItems` | `SheetDetail` (`op: verify` is refused as a whole, 422 "2 pipes need a size first.", when a selected pipe has no size or system or a fitting no system) |
| POST | `/sheets/{sid}/items/restore` | `ItemsRestore` (`pipes`, `fittings`, `fixtures` as returned before the delete) | `SheetDetail` (undo of a delete: the items back with the same ids, source, confidence and status; only items the history shows deleted from this sheet and whose id is free; history action `restore`, which cancels the deletion in the correction effort) |
| POST | `/sheets/{sid}/fixtures/find-similar` | `FindSimilarRequest` | `FindSimilarResult` — `created` (new manual fixtures) and `already_counted` (matches an existing fixture already stands for: same box, or a detected fixture placed at its tag next to the symbol) |
| POST | `/sheets/{sid}/fixtures/find-similar/jobs` | `FindSimilarRequest` | `JobOut` (202, kind `find_similar`) — the same search as a background job with progress (the web app uses it for `scope: "project"`); poll `GET /jobs/{jid}/find-similar`. Bad input is refused up front (422); 409 while another count-by-example runs in the project. The history event names the person who started it |

## Takeoff & export
| Method | Path | Query | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/takeoff` | `include_existing`, `sheet_ids` (comma list) | `Takeoff` — `sheet_ids` limits the items counted; project-level facts still come from every sheet (floor elevations and riser-diagram labels for the vertical pipe, the lowest floor for below / above-grade materials). Same for the CSV / XLSX / PDF exports |
| GET | `/projects/{pid}/risers` | `include_existing` | `RiserReport` (`app/schemas_risers.py`): `levels` (name, elevation_ft, source `drawing` / `settings` / `typical`, sheet), `runs` (one per riser: tag, system, size, material, bottom / top level and elevation, `vertical_ft` (null when it cannot be measured, with `problem`: `no level`, `no elevation`, `no top`, `no bottom`, `one level`), `basis`, `mark_ids` (its riser fittings), `counted`), plain `warnings`, `total_vertical_ft`; on a single-storey job also `diagram_vertical_ft` (the vertical pipe read from the riser diagrams), `diagram_pieces` and `diagram_heights_assumed` (any piece on a default height). Same rules as the takeoff's vertical pipe lines |
| GET | `/projects/{pid}/export.csv` | same, plus `detail` (`lines` default, or `items`) and `comments` (default true) | `text/csv` attachment. Starts with `# <project> — piping takeoff, generated …` and `# Status: APPROVED by … on …` / `DRAFT — not approved` / `CHANGED SINCE APPROVAL — …` (+ `# Approval note: …`) lines; `comments=false` leaves them out for imports. `lines`: one row per takeoff line with `Category, System, System Code, Description, Item Type, Tag, Size, Size 2, Material, Quantity, Unit, Waste %, Quantity w/ Waste, Sticks, [Unit Cost, Extended Cost,] Existing, Sheets` (Category in words such as `Pipe`, System the name, System Code the short code, as in the workbook). `items`: one row per counted drawing item (same columns as the Excel Items tab), file name `…-takeoff-items-….csv` |
| GET | `/projects/{pid}/export.xlsx` | same, plus `template` (default false) | xlsx attachment (Summary, Pipe, Fittings, Valves & Specialties, Fixtures, Hangers, By Sheet, Sheets, Items). Summary row 3 is the approval stamp. Every tab carries the line's system code and name, size(s), material, type code and existing flag. The Sheets tab lists each sheet's takeoff quantities next to what was detected on it: `Detected Pipe Runs`, `Detected New Pipe LF`, `Detected Existing Pipe LF`, fittings, fixtures. The Items tab has one row per counted pipe, fitting and fixture: takeoff line, classification, quantity (LF / 1 EA; the rows of a line add up to it), sheet, view, X / Y from the sheet's top-left (ft with the sheet scale, else PDF points), status (`Detected`, `Edited`, `Verified`, `Added by hand`), confidence, source (`automatic` / `manual`) and item id (symbol-detector suggestions not yet accepted are not counted, so not listed). `template=1`: the project's client template filled in instead (404 without one, 422 when no column is mapped), file name `…-takeoff-template-….xlsx` |
| GET | `/projects/{pid}/export.pdf` | same | marked-up drawings PDF attachment; the summary page shows the approval stamp. Drawn in a child process (`EXPORT_PDF_TIMEOUT_S`; started ahead of the export with `EXPORT_PDF_PRESTART`, otherwise about 2 s to start): a drawing set it cannot open gives 422 *"The marked-up PDF couldn’t be made (…)"*. Each page's footer gives the pipe the takeoff counts on it; existing pipe is shown as `Existing N LF not counted`, or as `incl. N LF existing` when existing work is included |

## History & approval
| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/history` | `sheet_id`, `entity_id`, `entity_type` (comma list of `pipe fitting fixture sheet scale project settings document approval benchmark`), `actor` (id or name), `limit` (1–200, default 50), `before` (event id) | `AuditEventOut[]`, newest first; page with `before` = the last id received. `sheet_id` / `entity_id` also match bulk and count-by-example events that touched items there |
| GET | `/projects/{pid}/history/people` | | `HistoryPerson[]` (everyone who changed the project, most active first) |
| GET | `/sheets/{sid}/history` | `entity_id`, `limit`, `before` | `AuditEventOut[]` for the sheet (or one item on it) |
| POST | `/projects/{pid}/approve` | `ApproveRequest` (`note?`) | `ApproveResult` (`approval`, `warnings`: sheets not marked reviewed, items still flagged — approving is allowed anyway). Replaces an earlier approval. 403 when the signed-in user is not an `admin` or `estimator` |
| DELETE | `/projects/{pid}/approve` | | 204 (withdraws the current approval; no-op when there is none). Same role rule |

## Validation against a manual takeoff
Models in `backend/app/schemas_benchmark.py` (mirrored in `frontend/src/features/compare/types.ts`).
A *benchmark* is an estimator-completed manual takeoff uploaded to compare with the project's takeoff.

| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/projects/{pid}/benchmarks` | | `BenchmarkOut[]` newest first (name, file, `stats`, `warnings`) |
| POST | `/projects/{pid}/benchmarks` | multipart `file` (.xlsx / .xlsm / .csv / .tsv / .txt, ≤ 20 MB), optional form field `name` | `BenchmarkDetail` (201): the column `mapping` found per worksheet, every `lines` row as read (`ManualLine`: category `pipe`/`fitting`/`valve`/`fixture`/`other`, system, size, item type, quantity in LF or EA, `compared`, `reason` when not, `notes` on how it was read), `previews` (first rows of each worksheet), `settings`. 413 over 20 MB; 415 `.xls`, PDF or another format; 422 empty / unreadable file |
| GET | `/benchmarks/{bid}` | | `BenchmarkDetail` |
| PATCH | `/benchmarks/{bid}` | `BenchmarkUpdate` (`name?`, `mapping?` = `WorksheetMapping[]` → the file is read again, `settings?` = `BenchmarkSettings`, `redetect?`) | `BenchmarkDetail`. 422 for an unknown worksheet, a column or header row outside the sheet, an unknown role |
| DELETE | `/benchmarks/{bid}` | | 204 (removes the stored file too) |
| GET | `/benchmarks/{bid}/file` | | the uploaded spreadsheet |
| GET | `/benchmarks/{bid}/comparison` | | `Comparison`: `rows` keyed `category\|system\|item type\|size\|N/E` with `ours`, `theirs`, `difference`, `difference_pct`, `status` (`match` within tolerance, `over`, `under`, `missing` = only in the manual takeoff, `extra` = only in ours), `our_sheets` / `our_by_sheet` / `our_items` (drawing items, for *Show on drawing*) and `manual_refs` (worksheet rows); `systems` (pipe LF per system) and `categories` totals; `status_counts`; `pipe_agreement_pct` / `count_agreement_pct` (Σ min / Σ max); `not_compared` lines with reasons; `granularity` (fittings / valves per system, or `all` when the manual takeoff does not name systems); `correction` (from the change history, else from item status); `acceptance` checks (docs/ACCEPTANCE.md). Always computed from the current takeoff |
| GET | `/benchmarks/{bid}/comparison.xlsx` | | workbook attachment: Summary (totals, pipe by system, acceptance checklist), Comparison, Manual lines, Correction effort |
| GET | `/benchmarks/{bid}/report` | `format` (`html` default, or `md`), `download` | Comparison report ("Comparison report — <project>"; the Phase 1 feasibility deliverable): drawing characteristics per sheet (vector / scanned / outlined text, scale), what was detected, comparison tables, discrepancies (missed items, possible false positives, ambiguous labels, repeated details, lines not compared), correction effort, limitations, proposed acceptance checklist. HTML is a standalone page served with a restrictive CSP (no scripts); `md` and `download=true` are attachments |

Reading a manual takeoff: the header row is the row whose cells best match known column
names (Description, Size, Dia., System / Service, Material, Qty / Quantity, Takeoff Qty,
Length / LF, Count / EA, Unit / U/M, Category / Section, Sheet / Page Label, Tag …; pricing and
numbering columns are recognized and never read); without one the columns are guessed from
their contents. Heading rows (`DOMESTIC COLD WATER`, `FITTINGS`) and worksheet names give
the system / category of the rows below; subtotal rows are skipped; worksheets that look like
summaries, repeat the quantities of earlier worksheets or hold nothing comparable are left
out (with a note). Descriptions are read with the label grammar (`2" CW TYPE L COPPER` → CW
2"; `4" NH CI SANITARY` → SAN 4"; `3/4" BALL VALVE` → valve 3/4"; `WATER CLOSET WC-1` →
water closet; `2"V` → vent 2"). Drainage fittings are read by flow as the takeoff names them:
a *combination wye & 1/8 bend*, *combo wye*, *combination wye* or *wye & 1/8 bend* is the
takeoff's tee on a drainage branch, a plain *wye* or *lateral* stays a wye. Insulation,
hangers, labor, ductwork, sprinklers, electrical and site work are kept as lines *not
compared* with the reason.

Static: `/files/...` is NOT exposed; images are only served via the sheet endpoints.
In production the backend also serves the built SPA from `frontend/dist` with an
`index.html` fallback for client-side routes.

## Field notes

* **CAD uploads** (DXF; DWG R14-2018 through the built-in `estimator-dwg2dxf`, or a converter
  `DWG_CONVERTER` names, tried first: ODA File Converter or LibreDWG's `dwg2dxf`): each paper-space layout with a viewport is a sheet (model
  space alone is fitted on an ARCH D sheet at a standard scale, with a warning). View scales
  come from the viewports exactly (`source: "text"`, confidence 1); everything else (sheets,
  pipes, review, exports) works as for a PDF.

* **Scale** (`ScaleOut.source`): `text` (scale note), `measured` (from dimension strings —
  e.g. a half-size print whose note says 1/4" but whose dimensions measure 1/8"; comes with
  a `warning`), `inferred` (estimated from the lettering height: a half-size print with no
  dimensions to measure gets half the noted scale; low confidence and a `warning` asking for a
  calibration), `calibrated` (set by the estimator), `llm`, `default`, `none`.
  `needs_calibration: true` marks a scale whose print size is not known (that half-size guess,
  door swings contradicting the paper outline, or an outline just inside the page edge that the
  lettering and doors don't confirm): `pts_per_ft` is provisional, `printed_pts_per_ft` is the
  note's value at full size and `print_sizes` (`[{label, factor}]`, largest first: full size,
  half size, large sheets fitted to the page) are the sizes to pick from.
* **Coordinates** of created/edited items must lie on the sheet (a margin of a quarter of
  the sheet's long side is allowed); anything else is a 422.
* **Fittings follow their pipes**: changing a pipe's size, system, existing flag or
  geometry, or creating / deleting a pipe, re-derives the untouched detected fittings it
  joins (status `auto`) with the detector's rules: system, sizes (run × branch for tees) and
  existing. Fittings placed, edited or verified by the estimator never change, and neither do
  riser marks (their size and system come from the riser note; edit them in the inspector).
  Item edits racing a re-analysis that replaced the item return 404.
* **Bulk update** (`BulkItems.op: "update"`) sets `edited` only on the items it actually
  changed (a verified item that already has the value stays verified) and never accepts a
  symbol-detector suggestion: the fields change but its status stays `auto`, so it is still
  left out of the takeoff until a bulk `verify` or a status `PATCH` accepts it.
* **Existing work**: `PipeOut.existing` and `FittingOut.existing` (a fitting is existing when
  every pipe it joins is). `FittingCreate.existing` / `FittingUpdate.existing` are optional
  (`null` = new / unchanged); `BulkItems.existing` applies to pipes and fittings. The
  takeoff's `include_existing` (default: project setting) applies to both; included existing
  items are separate lines flagged `existing` with an `(E)` description.
* **Sheet labels** in `by_sheet`, `sheets` and `sheets_included` are the sheet number (or
  `Page N`); when two included sheets share a number, each gets its file name — `P1.0A
  (Set rev A.pdf)` — or `(file 2)` / `#2`, and a warning says the sheet is counted twice.
* **Takeoff warnings** (`Takeoff.warnings`, also printed in the Excel and PDF review notes),
  most important first: sheets included twice, items still flagged for review (same rule as
  the viewer's review queue), sheets with items not marked reviewed, detected fittings that
  no longer match their pipe, then per-sheet notes (scans, missing scale, unmeasured pipe,
  riser/detail pipe left out, scale doubts). Auto-detected pipe, fittings and fixtures in
  riser/detail views are not counted (they repeat the plans); hand-drawn ones are. The same goes for
  reference-only views (`ViewOut.reference`): an enlarged-plan area of a main plan while the enlarged
  plan's sheet is included, and the second plan of the same rooms (only the fixtures in `tags` when
  `items` is `fixtures`).
* **Pricing** is outside the takeoff scope and off by default (`ProjectSettings.show_pricing`
  false): `TakeoffLine.unit_cost` / `extended_cost` and `TakeoffSummary.total_cost` are `null`
  (the fields stay) and CSV / Excel / PDF exports have no cost columns or totals. With it on,
  costs come from the material rules (`unit_cost_per_ft`) and `fitting_unit_cost` /
  `fixture_unit_cost`.
* **Client Excel template** (`ProjectSettings.export_template`, file
  `$DATA_DIR/projects/{pid}/export_template.xlsx`): `export.xlsx?template=1` writes one row per
  takeoff line (of the chosen `categories`) from `start_row` into the mapped columns of `sheet`;
  everything outside those cells is kept (styles, formulas, merged cells, pictures, charts,
  conditional formats, data validation, tables, defined names, print setup). When the form has
  fewer blank rows than lines, rows are inserted above its totals / footer and everything below
  moves consistently (`=SUM(H6:H10)` ending at the last blank row grows with the block,
  references from other sheets follow). New rows take the first data row's style and its
  per-row formulas in unmapped columns. `{{project}}`, `{{client}}`, `{{date}}`, `{{status}}`,
  `{{approved_by}}`, `{{approved_on}}` placeholders anywhere, and empty cells right of
  `Project:`, `Client:`, `Date:`, `Status:` labels above the header, are filled in. With
  `add_items_sheet` a "Takeoff Items" tab (the Items tab) is appended. Text boxes, shapes and
  header/footer pictures are not kept (`warnings` says so).
* **Pipe materials** (`app/pipeline/materials.py`, `app/services/spec_materials.py`): the
  takeoff gives each pipe the first of — the estimator's own `material`; a material named in
  the pipe's label (`PipeOut.material_label`, e.g. `4"S PVC`, `2" CW TYPE L`; a family-only
  `CU` / `CI` / `PVC` takes the specification's or the catalog's member of that family); the
  first enabled specification rule for its system, location and size; the Materials table.
  Location: sanitary and storm piping on the project's lowest floor plan (LEVEL 1 / FIRST
  FLOOR, or the basement) is below grade, a plan titled UNDERGROUND / UNDER SLAB / BELOW GRADE
  puts everything below grade, everything else is above grade. Takeoff pipes carry
  `material_source` (`Estimator`, `Label "4"S PVC"`, `Spec 22 13 16 2.2 (P3.0)`, `Default
  catalog`) and `location`; drawing-derived materials get their standard stick length
  (no-hub cast iron 10 ft, steel 21 ft, PVC / copper 20 ft) unless the project's rules list them.
* **Fixture schedule cross-check**: a labelled branch ending at a tagged fixture whose size
  differs from the fixture connection schedule keeps its drawn size; it is flagged for review
  (confidence below 0.6, `notes` says `Fixture schedule: WC CW 1"; drawn 3/4". Check the branch
  size.`) and the sheet gets one warning with the count. Never a silent change.
* **Takeoff lines**: `TakeoffLine.by_sheet` maps sheet label → quantity before waste (LF or
  EA; hangers are apportioned by pipe length so they add up exactly, a sheet may round to 0
  and be omitted); fixture lines carry `tag` (e.g. `"WC-1"`). `TakeoffLine.item_refs` lists
  the drawing items counted in the line (`sheet_id`, `sheet_label`, `kind`, `id`); hanger lines
  list the pipes they were counted from.
* **History** (`AuditEventOut`, `backend/app/schemas_audit.py`): every change is recorded in
  the same transaction as the change itself, with a plain sentence (`summary`, e.g.
  `Changed 2" Vent pipe to 3"`), compact field diffs (`before` / `after`: changed fields only;
  a bulk edit's `before` is `{item id: {field: old value}}`), the items a bulk or
  count-by-example event touched (`item_ids`, `item_count`) and who did it (`actor_name` from
  the signed-in user; `Unknown user` without accounts, `System` for automatic analysis; a
  re-analysis is attributed to whoever asked for it). Recording never blocks the change. History
  outlives deleted sheets and items; deleting the project deletes it (an install-wide event
  recording the deletion is kept). Besides drawing items,
  sheets, scales, files, settings and approvals it records the Excel template (`settings`:
  `upload` new or replaced, `update` remap, `delete`) and manual takeoffs on the Compare tab
  (`benchmark`: `upload`, `update` name / column mapping / tolerances, `delete`), one event per
  request (`app/services/history_admin.py`). Account administration, sign-in activity and
  project deletions are install-wide (`project_id` null) and listed only by `GET /users/history`.
* **Approval** (`ProjectOut.approval`, `Takeoff.approval`; `null` = not approved): who
  approved, when, the note and a SHA-256 fingerprint of the project's default takeoff (every
  sheet, the project's include-existing setting): lines, quantities with waste, sticks and
  per-sheet quantities, never item ids or prices. `stale` is true when the current takeoff's
  fingerprint differs ("changed since approval"); changes that keep every quantity (verifying,
  marking a sheet reviewed, a re-analysis that finds the same quantities) keep it valid, and
  so does LF that moves only by rounding noise (every line and sheet within 0.05 LF of the
  approved quantities, e.g. kept pipes re-measured on a re-analysis). The fingerprint's rows
  record how lines were told apart (`rows_version`, now 3: fittings and hangers carry their
  material, fixture lines split by size code, riser-only fittings carry the material of their
  vertical pipe); an approval is compared in the version it was made with, so a release that
  only regroups lines does not void it.
* **Project stats** (`ProjectStats`): `total_pipe_ft` = measured NEW plan pipe on included
  sheets that the takeoff counts ("Plan pipe": auto pipe in reference-only views, riser
  diagrams and details is left out, as in the takeoff, and summed in `reference_pipe_ft`; the
  takeoff's measured total is higher by its computed vertical riser LF);
  `existing_pipe_ft` = counted existing pipe on included sheets; `sheets_included` = sheets
  counted in the takeoff and `sheets_included_reviewed` = those of them marked reviewed (the
  review progress); `sheets_reviewed` = every reviewed sheet, included or not.
* **Sheet counts** (`SheetOut.counts`, `SheetCounts`): `pipes`, `fittings`, `fixtures` count
  every item on the sheet; `pipe_ft` is the measured NEW pipe the takeoff counts on the sheet
  (`by_sheet`, without computed risers), `reference_pipe_ft` the new auto pipe it skips
  (reference-only views whose rule applies, riser diagrams, details; one rule,
  `app.schemas_views.uncounted_pipe_view_ids`) and `existing_pipe_ft` the counted existing
  "(E)" pipe.
* **AI status**: `Meta.llm_reason` is `null` while the assists are available, else why not:
  `no_key` (no `ANTHROPIC_API_KEY`), `disabled_by_server` (`LLM_DISABLED=1`) or
  `key_rejected` (the API answered 401/403 to this key since the server started). `/meta`
  never calls the AI API. Spend caps: docs/LLM.md > Spend limits.
* **Sheet warnings** are plain sentences that say what to do next: extraction problems
  reported by the PDF reader (`PageData.warnings`, e.g. damaged content, too much linework or
  text to analyze), scale warnings, why detection was skipped, and detector steps that failed
  ("Automatic analysis could not finish tracing the pipes on this sheet …"). Exception types
  and other technical detail go to the server log only. A scanned sheet of a half-size format
  (11x17, 12x18, 15x21) starts with `scale.warning` (also in `warnings`) asking for a
  calibration; setting the sheet's scale clears it, and so does calibrating views one by one
  once every measured view is calibrated. Until then the takeoff keeps one scale warning per
  view still on a guessed scale ("P1.1 (LEVEL 2 PLAN): …").
* **Scanned sheets** (`SheetOut.is_raster`; `DocumentOut.kind` `vector` / `raster` / `mixed`):
  with `SCAN_DETECTION` on, a scan is traced from the image and analyzed like a vector sheet
  (`has_vector` true once traced). Every item found on it has `confidence` capped at 0.55, below
  the review bar (0.6), so it appears in the review queue, and the sheet warns "Detected from a
  scanned image — check sizes and runs". A scan that cannot be traced keeps no items and asks
  for manual takeoff. With a symbol detector model installed (`DETECTOR_MODEL`,
  docs/DETECTOR.md), its detections arrive as **suggestions**: fixtures and in-line component
  fittings (on the pipe they sit on) with `source: "detector"`, `status: "auto"`, the detector's
  score in `meta.score` and a `confidence` capped below the review bar. A suggestion is always
  flagged for review and is **left out of the takeoff** (and its exports) until accepted; the
  takeoff warns "N fixture suggestions from the symbol detector are not counted until
  accepted". There is no separate suggestions API: accepting one is `PATCH` with
  `status: "verified"` (or any single-item edit, which sets `edited`; a bulk update does not
  accept it), dismissing it is `DELETE`, both
  recorded in the history. `DETECTOR_AUTO_COUNT=true` stores the detections as ordinary
  low-confidence items instead (fixtures `source: "auto"`, `meta.detector: "symbol"`), counted
  right away; verified, edited and hand-drawn symbols on reviewed sheets become training data
  (docs/DETECTOR.md). No model is installed by default.
* **Jobs**: `JobOut.message` is written for the estimator ("Reading page 3 of 18",
  "Analyzing P1.0A (sheet 2 of 4)", "Done — 4 of 7 sheets analyzed: …"); `JobOut.error` and
  `DocumentOut.error` are sentences too ("The PDF could not be read (the file may be
  damaged). …", "The server restarted before the analysis finished.").

Interactive OpenAPI docs: `/api/docs` (schema at `/api/openapi.json`).

## Risers, valves and couplings

- **Fittings** carry `tag` (in-line components: the plan tag, e.g. `BV-1`; risers: the riser tag `WS-1`) and,
  for type `riser`, `riser` (`RiserInfo`: `note`, `direction` up / down / both, `kind` turn / pass, `level`,
  `roof`, `material`, and the estimator's overrides `bottom_level`, `top_level`, `length_ft`). Both are
  accepted by `POST /sheets/{sid}/fittings` and `PATCH /fittings/{id}` (`riser` replaces the stored facts).
  Component fitting types: `gate_valve`, `ball_valve`, `check_valve`, `balancing_valve`, `butterfly_valve`,
  `union`, `strainer`, `pt_port` (and `valve`); `riser` marks a pipe turning vertical.
- **Sheets** carry `levels` (floor elevations printed on the sheet) and `riser_labels` (riser diagram: tag ->
  pipe label).
- **Project settings**: `levels` (`[{name, elevation_ft}]`, win over the drawings), `typical_floor_height_ft`,
  `vertical_heights` for a single-storey job (`VerticalHeights`: `piping_elevation_ft`, `roof_deck_ft`,
  `below_slab_ft`, `vtr_above_roof_ft`, `drop_end_ft` and `rough_in` = `[RoughIn {fixture_type, supply_ft,
  drain_ft, rim_ft}]`, `rim_ft` being where a condensate or indirect drain ends above a receptor; empty =
  the built-in defaults, flagged *height assumed*), `couplings` (default true) and `coupling_rules` (`[{name, match, stick_length_ft, per_stick,
  per_fitting_end, enabled}]`; empty = defaults: no-hub cast iron 10 ft sticks + one per fitting end;
  copper, steel, plastic one per stick).
- **Takeoff lines**: vertical pipe is `category: pipe, item_type: riser`; couplings `category: fitting,
  item_type: coupling`; both carry `basis` (how the number was worked out) and are left out of the Items
  rows and of `summary.fittings`; computed couplings are totalled in `summary.couplings` instead, so the
  fitting lines add up to `fittings + couplings` (Excel: "Couplings, computed (EA)" on Summary and a
  "Takeoff Couplings" column on Sheets; PDF: a COUPLINGS KPI and "N EA + M computed couplings" on the
  fittings header). Valves and in-line components are fitting lines of their own type.
