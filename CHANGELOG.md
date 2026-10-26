# Changelog

All notable changes to Estimator are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/): a release is a git tag `vMAJOR.MINOR.PATCH`, and
`deploy/ctl.sh upgrade` installs the latest one (see [`deploy/README.md`](deploy/README.md) ›
Upgrade). The running version is shown by `deploy/ctl.sh status`, the health check and the foot
of the account menu.

When you change something users or administrators notice, add a line under **Unreleased** in the
same change. When you release, rename Unreleased to the new version and date, set `APP_VERSION`
in `backend/app/config.py` and `version` in `frontend/package.json` to match, and tag the merge
commit.

## [Unreleased]

## [1.0.0] - 2026-10-25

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
  or a rough-in table, or flagged defaults.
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
- Exports: Excel workbook (Summary, Pipe, Fittings, Fixtures, Valves & Specialties, Hangers, By
  Sheet, Sheets, Items), the company's own Excel template (also reusable from another project),
  CSV, and the drawings marked up as PDF; pricing hidden unless a project turns it on.
- Compare tab: import an estimator's manual takeoff in any layout, compare it line by line,
  export the comparison workbook and the comparison report; an acceptance checklist
  ([`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md)).
- Optional vision-AI assists (Anthropic Claude) for title blocks, legends and schedules where
  geometry cannot read the sheet; cached and capped per document and per day; never used for
  lengths.

**Web application**
- Accounts with admin, estimator and view-only roles enforced on the server, temporary
  passwords, sign-in lockout, a first-run setup page and an account history for admins.
- An interface built on a documented design system: top bar with search, command palette
  (Cmd/Ctrl+K), keyboard shortcuts sheet, toasts with undo, accessible dialogs and focus
  handling, page changes announced to screen readers.

**Running it**
- Production kit: one-command bootstrap on Ubuntu, Caddy with automatic HTTPS, nightly verified
  backups with an optional off-site copy and heartbeat, restore with a safety backup,
  `deploy/ctl.sh` for status, logs, backups, restore, upgrade, rollback and password resets.
- Releases: `deploy/ctl.sh upgrade` installs the latest release tag (or a named one), backs up
  first, and `rollback` returns to the previous image and code; `deploy/ctl.sh releases` lists
  them.
- Database migrations applied at start-up; SQLite by default, PostgreSQL optional.
- Monitoring: a deep health check for uptime monitors, JSON logs with request ids, optional
  Sentry or GlitchTip error reporting.
- Continuous integration on GitHub Actions (pull requests, nightly, by hand) and `make ci` to run
  every job locally: backend and frontend tests, the synthetic accuracy gate, PostgreSQL
  migrations, the licence policy, the Docker build with a smoke test and the deploy kit checks.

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

[Unreleased]: ../../compare/v1.0.0...HEAD
[1.0.0]: ../../releases/tag/v1.0.0
