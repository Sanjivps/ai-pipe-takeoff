# Changelog

All notable changes to Estimator are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/): a release is a git tag `vMAJOR.MINOR.PATCH`, and
`deploy/ctl.sh upgrade` installs the latest one (see [`deploy/README.md`](deploy/README.md) ›
Upgrade). The running version is shown by `deploy/ctl.sh status`, the health check and the foot
of the account menu.

When you change something users or administrators notice, add a line under **Unreleased** in the
same change. When you release, rename Unreleased to the new version and date, set
`RELEASE_VERSION` in `backend/app/config.py` and `version` in `frontend/package.json` to match, and
tag the merge commit (`make ci` fails when a release tag on the commit and `RELEASE_VERSION` differ).

## [Unreleased]

## [1.1.0] - 2026-10-27

The changes since the handover release: DWG uploads without extra software, scales the app is
not sure of left for the estimator to settle, a review queue that covers every inferred size and
riser-diagram item, trap-primer tubing in the takeoff, stronger passwords and quotas, encrypted
and more frequent backups, metrics, rollback across a database migration, and the fixes from the
post-release QA pass. Accuracy on the client's set is in [`docs/HANDOFF.md`](docs/HANDOFF.md) and
[`docs/SCANNED.md`](docs/SCANNED.md); what is left is in [`docs/BACKLOG.md`](docs/BACKLOG.md).

### Added
- DWG uploads work out of the box: Estimator's own converter (`estimator-dwg2dxf`, built on the
  MIT-licensed ACadSharp) is part of the Docker image and reads DWG R14 to 2018 (the format
  AutoCAD has saved since 2018); R13 and older are refused at upload with a message. A DWG reads
  like the DXF of the same drawing. The conversion runs in a separate process with the readers'
  time and memory limits and the Stop button. The ODA File Converter or LibreDWG can still be
  used through `DWG_CONVERTER`; the built-in converter takes over when they fail.
- `scripts/generate_licenses.py` lists the DWG converter's .NET packages and, with `--image` /
  `--check-image`, every Debian package in the Docker image, and checks that the product loads
  only reviewed system libraries.
- `GET /api/metrics`: Prometheus metrics (requests, the analysis queue and run times, every
  health check, disk, backups, AI calls), protected like the deep health check (health token,
  admin session or a call from the server itself). See docs/OPERATIONS.md › Metrics.
- Sharp close-ups in the viewer: zoomed in past the sheet image's resolution, the visible part is
  redrawn from the drawing at up to 1200 dpi a moment after the view settles
  (`GET /api/sheets/{id}/image/region`, rendered in a reader process). Zoom now stops at 1600%.
- Line-style changes in the viewer can be undone (Cmd/Ctrl+Z or Undo re-runs the sheet with the
  old reading); a style you changed stays in the short list, marked *Edited*.
- `deploy/ctl.sh rollback` across a database migration migrates the database back with the newer
  image (every migration has a downgrade, so the data is kept) before it starts the previous
  version; `python -m app.db downgrade --to <rev>` and `python -m app.db head`.
- Admin Activity records the first admin account (first-run page or `ADMIN_EMAIL`), its first
  sign-in, users changing or choosing their own password, and `deploy/ctl.sh reset-password` /
  `create-admin` on the server (*Server command line*).
- Sheets that couldn't be read are counted on the project header and the Projects list.

### Changed
- The licence check also fails on a weak-copyleft component (MPL, LGPL) nobody has reviewed and on
  a dependency missing from `THIRD_PARTY_LICENSES.md`, which now explains in plain English what
  the MPL and LGPL ask (use unmodified, keep the notices, keep LGPL libraries replaceable).
- Excel export column order: Material (Fittings, Hangers), Needs Data (Pipe, Fittings) and
  Sub-category (Fixtures), which 1.0.0 had put among the earlier columns, move back behind the
  columns of the exports before 1.0, so those keep their positions. From now on new columns are
  added at the end of a tab. Basis and Needs Data appear only when a line of the tab needs them
  and are always last, so the other columns sit in the same place in every project; without
  pricing the cost columns are left out, which shifts the columns after them.
- Gas is drawn in a light mustard (`#A28E42`) instead of a dark amber, clearly apart from
  sanitary and from the amber of the review marks, on the drawing and in the exports.
- The marked-up PDF export starts at once: its process is started ahead of time
  (`EXPORT_PDF_PRESTART`, on by default; about 150 MB while idle).
- Running `deploy/bootstrap.sh` again after a `git pull` installs the pulled code the way
  `deploy/ctl.sh upgrade --no-checkout` does (backup first) instead of stopping
  (`deploy/ctl.sh up --upgrade`).
- With `PUBLIC_ORIGIN` set, the CSRF check no longer trusts `X-Forwarded-Host`.
- A sheet whose print size can't be told (a reduced print with no paper outline or dimensions,
  with or without view titles; door swings that contradict the outline; or an outline just
  inside the page edge that nothing confirms) no longer settles on a guess: the viewer shows
  *Print size not known*, the scale is *Provisional*, its lengths show as *≈* and the takeoff
  lists the sheet under *Sheets need their scale* until the estimator calibrates or picks the
  print size (**Pick print size**: full size, half size or a larger sheet fitted to the page,
  one click for every view, undoable). Exports print such a scale as *… (provisional)*.
- The review queue asks about everything an estimator must check
  ([`docs/realset/REVIEW_CHECK.md`](docs/realset/REVIEW_CHECK.md)): every pipe size the app
  inferred (from the hot / cold partner, the fixture's typical connection or the main, not only
  from a sibling branch or the schedule), fittings with no size, and on a one-storey job the
  riser-diagram items the takeoff counts (the drops behind the vertical pipe and the fittings
  shown only on the diagram), which the viewer called *Not counted* before. Every item behind a
  takeoff line that still needs data is now in the queue. On the client's set: 20 → 33 items.
- Water hammer arresters are a fixture type of their own (*Water hammer arrester*), read from the
  schedule or legend wording, instead of *Other* flagged *Type not identified*; the Compare tab
  reads manual arrester lines. Re-analyze a set to retype its arresters. A WHA tag alone does not
  make an arrester: where the schedule calls WHA a wall hydrant, it is typed as a hose bibb / wall
  hydrant, and with AI reading on, the schedule or legend description outranks the model's guess.
- The comparison report's *items flagged for review* is the takeoff's own count.
- Trap-primer tubing drawn as separate dashes along a curve is now traced as one pipe (with no
  fittings along it), so the 1/2" tubing from a trap primer to its floor drains is in the
  takeoff instead of a few loose dashes. This holds for tight linetypes too (short gaps the
  drawing's snap tolerance already closes), which no longer get false bends along the curve.
- A shutoff valve drawn right next to other valves (its symbol touching theirs) is now found.
- An unlabelled 45 degree pipe from a drain up to a vent header on a plan is read as vent, not
  as the drain's size and system.
- A pipe drawn broken tight around a crossing pipe of another line style stays one pipe (no
  length lost, no false fitting at the crossing).

### Fixed
- Two fixture schedules drawn side by side without rules are read as two tables (their headers
  no longer merge), and a schedule whose tag column is headed "ID" is read.
- Compare tab: a manual takeoff line "COMBINATION WASTE & VENT" (also "AND VENT" or
  "WASTE/VENT", or COMBO / COMBINED) is sanitary pipe, not a combination wye.
- Keyboard focus lands on the sheet's heading when the viewer opens.
- Repeated sign-ins to a deactivated account add one *Failed sign-in* line to the Activity per
  15 minutes instead of one per try.
- A scale note whose inch marks the text reader reads as `*` (`SCALE: 1/2* = 1'-0*`) is read
  as a scale instead of leaving the view unscaled.
- After a settings change makes an approval stale, the header and tab badges say so at once
  (no reload), and Activity shows the change at once.
- Activity names single-storey heights, rough-in heights, floor elevations, the typical floor
  height and coupling changes made in Settings (with Details), and riser edits by what changed
  (vertical length set or cleared, levels, direction) instead of "Edited the riser levels".
- Stopping an analysis reads *Analysis stopped* (neutral badge, information toast, Projects list)
  instead of *Analysis failed*; an analysis past its time limit still fails.
- The "uses assumed heights" warning names only the sheets whose vertical pipe used an assumed
  height, and says riser diagram or keyed note; a keyed-note drop's inspector says it was read
  from a note on the plan.
- Sheet cards count only the fixtures the takeoff counts (with *+N fixtures for reference*), so
  they add up to the project's total.
- Compare's Pipe and Fittings cards say how much vertical pipe, riser-diagram fittings and
  calculated couplings were left out because the manual takeoff lists none.
- The re-analysis message counts the fittings and fixtures the viewer's tabs list, with the
  takeoff's count beside a figure that differs.
- A scanned sheet whose reading times out or crashes shows *Analysis failed* with why, stays out
  of *Other sheets*, can be re-analyzed (the scan is traced again), and the job message says how
  many sheets couldn't be read.
- `deploy/ctl.sh upgrade` and `rollback` always print the app's log and what to do next when the
  app is not healthy (they stopped early before), and a version started on a database a newer
  one migrated says so in one message.
- A change made just as the session ended is no longer lost silently: the sign-in page names it
  and a message after signing in asks to make it again.
- While the server is down or restarting, a failed save says the server isn't answering, the
  *Server offline* banner shows at once, and what failed reloads by itself when it is back.
- Cmd+K *Recent* no longer offers deleted projects or sheets.
- The running version is the release the image was built from: `deploy/ctl.sh status`, the
  health check, the metrics and the account menu no longer say 1.0.0 after an upgrade.

### Security
- Stronger password rules: new passwords need at least 12 characters (`PASSWORD_MIN_LENGTH`) and
  are checked offline against a bundled list of 30,000 common and leaked passwords, keyboard
  runs, repeats, the person's own name or email and `PASSWORD_BLOCKED_WORDS`. Someone whose
  existing password breaks the new rules is asked to choose a new one at their next sign-in
  (*New password needed* on the Users page); everyone else is left alone.
- Sessions now also end 30 days after signing in however often they are used
  (`SESSION_MAX_DAYS`), besides 14 days without use.
- Per-account quotas: API requests per minute (`API_READS_PER_MINUTE` 3000,
  `API_WRITES_PER_MINUTE` 3000) and uploads per 24 hours (`UPLOADS_PER_USER_PER_DAY` 200,
  `UPLOAD_MB_PER_USER_PER_DAY` 10,000 MB). Far above normal use; over them the API answers 429
  with a plain message and `Retry-After`. The web app waits and retries a change that gets 429,
  so undoing or redoing a bulk edit of a whole sheet finishes (more slowly) instead of stopping
  half-way.
- Encrypted backups: with `BACKUP_AGE_RECIPIENTS` set, every archive (on the server and
  off-site) is encrypted with age for a key the business holds (`...tar.gz.age`); the server
  keeps only the public key. `deploy/ctl.sh backup-key new|check` makes and checks keys,
  `deploy/ctl.sh verify` checks a backup without restoring it, and `restore --identity <key file>`
  checks the key before anything is stopped. The health report says whether backups are encrypted.
- Backups can run more often than nightly: `BACKUP_INTERVAL_HOURS` (1, 2, 3, 4, 6, 8 or 12)
  for a shorter recovery point. The recovery point and recovery time are stated in
  `docs/OPERATIONS.md` from measured backup and restore times.

## [1.0.0] - 2026-10-26

The first release handed to the client: the complete takeoff workflow, the
production kit and the documentation. Accuracy as measured on this release is in
[`docs/ACCURACY.md`](docs/ACCURACY.md), [`docs/SCANNED.md`](docs/SCANNED.md) and
[`HANDOVER.md`](HANDOVER.md); what is left is in [`docs/BACKLOG.md`](docs/BACKLOG.md).

### Added

**Reading drawing sets**
- Upload PDF drawing sets (CAD exports, "Print to PDF" sets whose text is drawn as outlines,
  sets whose text is single-stroke SHX linework, and scans), DXF with exact viewport scales, and
  DWG through an optional converter. Upload limits, duplicate detection, re-analysis of a failed
  file or sheet.
- Sheets sorted from their title blocks (number, title, discipline, type); legends, schedules,
  abbreviations, general and keyed notes, and specification sheets read from the set.
- Views and scales found on each sheet and checked against dimension strings; a print fitted to
  smaller paper is read at its true reduction from its paper outline (for example a 30x42
  original on 11x17); reduced prints without an outline get an inferred scale and a warning.
- Local OCR (no cloud service) for outlined and single-stroke text, run on several processes and
  cached.
- Scanned sheets traced from the image (lines, dashes, pen classes, tags, labels, scale notes,
  title blocks), with every item sent to review.
- Sheets stamped "for reference only" or noted as landlord or by-others work leave the takeoff
  with a warning; a cross-sheet label check takes an unstamped landlord sheet out or sends
  repeated runs to review.

**The takeoff**
- Pipe traced with its system, size and material from labels, line styles, CAD layers and the
  specifications; existing work (marked `(E)` or drawn in the existing-work pen) kept apart;
  reference-only views (enlarged-plan callouts, a second plan of the same rooms, isometric
  risers) not counted twice; non-pipe linework in piping pens (grid lines, north arrows, title
  underlines, equipment, electrical) left out.
- Fittings (elbows, tees, wyes, crosses, reducers, the elbow-down symbol) from the pipe network,
  with joint ticks, valve handles and two-system crossings handled.
- In-line valves and components (gate, ball, check, balancing valves, unions, strainers,
  pressure and temperature ports) with their pipe's system and size.
- Fixtures and specialties from tags, legend symbols and the fixture schedule, counted once per
  item across disciplines, with a schedule cross-check that flags branch sizes to review.
- Vertical pipe from riser marks and, on single-storey sets, from the isometric riser diagrams
  (drops, stacks, vents through the roof, riser-only fittings), with heights from Settings, notes
  or a rough-in table, or flagged defaults. Settings › Vertical pipe has a **Receptor rim** column
  (sink, mop sink, floor sink, floor drain), so a condensate or indirect drain dropped down a wall
  to a receptor ends at the job's rim height, and it shows the vertical pipe read from the riser
  diagrams (with a note when some of it rests on assumed heights). Riser-only fittings are named,
  given the material of their vertical pipe and priced like plan fittings.
- Couplings per material rule and hangers per material, each with its basis; existing projects
  keep their hanger spacing until an estimator switches on per-material spacing.
- Estimator output: materials on fittings, drainage fittings named as bought, a Valves &
  Specialties list, fixture lines from the schedule, below-slab material from the legend.

**Review, approval and export**
- Drawing-first review: every item drawn over the sheet and coloured by system; verify, edit,
  delete, draw a missing pipe, calibrate a scale, count-by-example (a background job across the
  project), undo, a review queue, a Notes panel and riser fields.
- Takeoff approval with "Changed since approval", and a history of every change (items, sheets,
  files, settings, Excel template, manual takeoffs, user administration) with who, when, before
  and after.
- Exports: Excel workbook (Summary, Pipe, Fittings, Valves & Specialties, Fixtures, Hangers, By
  Sheet, Sheets, Items), the company's own Excel template (also reusable from another project),
  CSV, and the drawings marked up as PDF; pricing hidden unless a project turns it on.
- Compare tab: import an estimator's manual takeoff in any layout, compare it line by line,
  export the comparison workbook and the comparison report; an acceptance checklist
  ([`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md)). An estimator's "combo wye" or "wye & 1/8 bend"
  is read as the takeoff's combination wye & 1/8 bend (a tee); the report's Limitations describe
  the app as it now stands.
- Optional vision-AI assists (Anthropic Claude) for title blocks, legends and schedules where
  geometry cannot read the sheet; cached and capped per document and per day; never used for
  lengths.

**Web application**
- Accounts with admin, estimator and view-only roles enforced on the server, temporary
  passwords, sign-in lockout and a first-run setup page. Only admins delete projects (estimators
  see *Delete project (admins only)*); the Users page's **Activity** lists account changes,
  sign-ins and sign-outs, failed sign-ins and lockouts, and deleted projects (kept after the
  project is gone), filtered by kind.
- A **Stop** button on a running analysis (estimators and admins, with a confirmation); the file
  then shows *<name> stopped the analysis.* and can be analysed again.
- An interface built on a documented design system: top bar with search, command palette
  (Cmd/Ctrl+K), keyboard shortcuts sheet, toasts with undo, accessible dialogs and focus
  handling, page changes announced to screen readers.

**Security**
- Uploaded files are never opened in the server process: the upload check, the reading and
  drawing of each sheet, the OCR and the marked-up PDF export run in separate processes with
  time and memory limits (`UPLOAD_CHECK_TIMEOUT_S`, `UPLOAD_CHECK_MEMORY_MB`, `PAGE_TIMEOUT_S`,
  `OCR_PAGE_TIMEOUT_S` 30 min, `READER_MEMORY_MB` capped at 3/4 of the container,
  `READER_ADDRESS_SPACE_MB`, `MAX_FAILED_PAGES`, `EXPORT_PDF_TIMEOUT_S`). A file that crashes,
  hangs or floods a reader fails its sheet, analysis or export with a message; the API and other
  users' analyses carry on. Every analysis has a time limit (`JOB_TIMEOUT_MIN`, 4 hours).
- A strict Content-Security-Policy, Permissions-Policy and Cross-Origin-Opener-Policy on every
  response (`CONTENT_SECURITY_POLICY`); changes are accepted only from the site's own address
  (`PUBLIC_ORIGIN`, set by the deploy kit) and no other site may call the API unless listed in
  `CORS_ORIGINS` (empty; `*` is refused).
- Known vulnerabilities in the Python and web-app dependencies are checked by `make ci` and CI
  (`pip-audit`, `npm audit`).

**Running it**
- Production kit: one-command bootstrap on Ubuntu (with a 4 GB swap file on servers with 8 GB
  RAM or less, and going on without one where a swap file is not possible), Caddy with automatic
  HTTPS, nightly verified backups with an optional off-site copy and heartbeat, restore with a
  safety backup, `deploy/ctl.sh` for status, logs, backups, restore, upgrade, rollback and
  password resets.
- `deploy/ctl.sh up [--build] [--force] [service]` applies settings with the image as built,
  refuses a checkout the image was not built from (new code goes in with `upgrade`), asks before
  restarting the app while analyses run, and `up backup` applies backup settings without
  touching the app. `deploy/ctl.sh offsite` lists the off-site archives; safety backups are named
  `...-pre-upgrade` / `...-pre-restore`, and an empty install's backup (`...-empty`) stays off
  the remote. `restore` takes its answer from a pipe, warns about an `-empty` archive, and asks
  for `RESTORE` a second time when its safety backup fails. A rollback is remembered: `up` keeps
  the rolled-back version and `upgrade` does not reinstall it without `--force`. Upgrades reuse
  the cached system and Python packages and delete only this app's old images.
- Releases: `deploy/ctl.sh upgrade` installs the latest release tag (or a named one), backs up
  first, and `rollback` returns to the previous image and code; `deploy/ctl.sh releases` lists
  them.
- Database migrations applied at start-up; SQLite by default, PostgreSQL optional.
- Capacity measured on 4 vCPU / 6 GB app limit: the client's 18-page set analyses in 20-24 min
  at about 4 GB; two at once fill the 6 GB limit (hence swap, or `WORKERS=1` without it); the
  site stays responsive throughout (median under 50 ms, no failed request). Recommended
  settings per server size and the backup / restore / upgrade rehearsal timings are in
  [`docs/OPERATIONS.md`](docs/OPERATIONS.md) sections 9 and 10.
- Monitoring: a deep health check for uptime monitors, JSON logs with request ids, optional
  Sentry or GlitchTip error reporting.
- Continuous integration on GitHub Actions (pull requests, nightly, by hand) and `make ci` to run
  every job locally: backend and frontend tests, the synthetic accuracy gate, PostgreSQL
  migrations, the licence policy, the dependency audit, the Docker build with a smoke test and
  the deploy kit checks.

**Documentation**
- User guide, admin guide, a 60-90 minute training session, architecture, HTTP API, accuracy,
  scanned drawings, symbol detector, AI assists and cost, deployment, operations runbook,
  acceptance checklist, third-party licences, the handover guide and the backlog.

### Changed

- Third-party code is limited to permissive licences: the PDF library PyMuPDF (AGPL) was
  replaced by PDFium; the policy is checked in CI.
- Accuracy on the client's high-resolution set (against hand checks), from the first full
  engine to this release: new horizontal pipe 1,203 to 222.5 LF (about 218 real), fittings on
  plan views 419 to 87 (about 79 real; precision 0.81, recall at the right type 0.89), fixtures
  and specialties 39 to 25 (25 real), vertical pipe 0 to 220 LF on assumed heights (about 220),
  items to review 299 to 20.

### Known limits

- Not yet measured against an estimator's manual takeoff of the client's drawings.
- Scanned sheets at about 170 dpi are a starting point for review, not a takeoff; the symbol
  detector for scans ships switched off until it is retrained on reviewed client sheets.
- Vertical pipe uses default heights until the client's heights are entered in Settings.
- Coupling and hanger quantities depend on rules the client has not yet confirmed.

[Unreleased]: ../../compare/v1.1.0...HEAD
[1.1.0]: ../../compare/v1.0.0...v1.1.0
[1.0.0]: ../../releases/tag/v1.0.0
