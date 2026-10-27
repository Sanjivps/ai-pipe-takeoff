# Estimator administrator guide

For the person who runs Estimator for the team: user accounts and roles, backups and restore,
updates, the AI settings and their spend caps, the DWG converter, health checks and
troubleshooting. It is the everyday companion to the technical references:
[deploy/README.md](../deploy/README.md) (production install, upgrade, restore),
[OPERATIONS.md](OPERATIONS.md) (alerts, logs, scaling, rotating keys),
[DEPLOYMENT.md](DEPLOYMENT.md) (accounts, PostgreSQL, the backup tool), [LLM.md](LLM.md)
(AI models and cost) and the configuration table in the [README](../README.md#configuration).

Two kinds of install appear below:

- **Production install** (the deploy kit in `deploy/`: one server, HTTPS through Caddy,
  nightly backups). Settings live in `deploy/.env`; apply a change with `deploy/ctl.sh up`
  (it restarts the app, so it asks first while analyses are running; `up` applies settings
  only, new code goes in with `upgrade`).
  Commands run from the checkout on the server, e.g. `/opt/estimator`.
- **Other installs** (a laptop with `make dev`, plain `docker compose up`). Settings live in
  `backend/.env`; restart the app after a change.

Contents: [Users and roles](#users-and-roles) · [Turning on sign-in](#turning-on-sign-in) ·
[Backups and restore](#backups-and-restore) · [Updating to a new version](#updating-to-a-new-version) ·
[AI settings and spend caps](#ai-settings-and-spend-caps) · [DWG files](#dwg-files) ·
[Upload limits and capacity](#upload-limits-and-capacity) · [Health checks and logs](#health-checks-and-logs) ·
[Troubleshooting](#troubleshooting) · [Admin checklist](#admin-checklist)

---

## Users and roles

Open your name in the top-right corner > **Manage users**.

![Users page](screenshots/guide/users.png)

| Role | Can |
|---|---|
| **Admin** | Everything, plus managing users, deleting projects and reading the install's **Activity**. Keep at least two admins so one can always reset the other. |
| **Estimator** | Add drawings, review and edit takeoffs, approve, export, compare with manual takeoffs, stop an analysis. Not delete a project: the project's menu shows *Delete project (admins only)*, and the server refuses it (*Only an admin can delete a project. Ask an admin to delete it.*). |
| **View only** | Read and export only (project managers, owners, auditors). Every editing control is hidden, the sheet viewer shows a **View only** badge, and the server refuses any change from a view-only account whatever tool is used. |

The role list on the Users page and the **i** next to *Role* say the same.

![What a view-only account sees: no editing tools, a View only badge](screenshots/guide/view-only.png)

### Add someone

1. Click **Add user**, enter the name and email, choose the role, click **Add user**.

   ![Add user](screenshots/guide/add-user.png)

2. The app shows a **temporary password once**. Copy it and give it to the person the way you
   would give any credential (the app sends no email).
3. At their first sign-in they must choose their own password. Until they do, the server
   answers nothing but the sign-in pages (this is enforced on the server, not only in the
   browser). Their status shows *Temporary password* until then. Someone whose old password no
   longer meets the password rules (for example after the minimum went from 8 to 12
   characters) shows *New password needed* from their next sign-in until they choose one.

### Change a role

Pick the new role in the user's **Role** list (a toast confirms, *Role changed: Sam Summer is
now an estimator.*, with **Undo**). It applies at once, also to a session that is already open. You cannot change
your own role; another admin can.

### Forgotten password or locked account

`…` at the end of the user's row > **Reset password…** (or **Unlock and reset password…** for a
locked account; the status says *Locked*). The person
is signed out everywhere and gets a new temporary password, shown to you once. An account
locks for 15 minutes after 5 wrong passwords (`LOGIN_MAX_FAILURES`,
`LOGIN_LOCKOUT_MINUTES`); a reset unlocks it.

If no admin can sign in at all, use the command line on the server:

```bash
deploy/ctl.sh reset-password you@example.com                          # production install
# other installs:
cd backend
.venv/bin/python -m app.auth.cli list
.venv/bin/python -m app.auth.cli reset-password you@example.com      # prints a temporary password
.venv/bin/python -m app.auth.cli create-admin ops@example.com "Ops"  # asks for a password
```

### Someone leaves

`…` > **Deactivate…**. They are signed out everywhere and can't sign in. Accounts are never
deleted, so their name stays on the history of their work; **Reactivate** restores access.
The last active admin can't be deactivated or demoted.

### Delete a project

On **Projects**, the `…` at the end of the project's row > **Delete project…**, then confirm.
Its drawings, sheets, takeoff and its own change history are removed and cannot be brought
back except from a backup. Only admins can do it; the deletion itself (who, when, the
project's name and what it held) stays in the **Activity** below.

### Activity

**Activity** at the bottom of the Users page is the install-wide history, newest first: who did
what and when. **Show** filters it:

- **Accounts**: the first admin account (made on the first-run page, or from `ADMIN_EMAIL` /
  `ADMIN_PASSWORD`, shown as *Server (ADMIN_EMAIL)*), accounts added, role or name changed,
  password reset (also `deploy/ctl.sh reset-password`, shown as *Server command line*), users
  changing their own password or choosing one after a temporary password, deactivated and
  reactivated.
- **Sign-ins**: signed in and signed out (with the address and browser), failed sign-ins on an
  existing account (wrong password, or a deactivated account) and lockouts. Failed sign-ins on
  an email that has no account are not listed, so a password-guessing run cannot flood the
  page; they are in the server log ([DEPLOYMENT.md](DEPLOYMENT.md)). Repeated tries on a
  deactivated account give one line per 15 minutes.
- **Deleted projects**: which project, by whom, and what it held (kept after the project and
  its own history are gone).

**All** shows everything; **Show more** loads older entries. Passwords never appear in the
history. Only admins see it; project changes are on each project's **Activity** tab.

> A database created before this version keeps working, but cannot hold install-wide history
> until it is upgraded; until then these events are left out of the list and the server
> logs *Account changes are not recorded in the history*. New installs record them from the
> start.

## Turning on sign-in

**Production install:** sign-in is always on. `deploy/bootstrap.sh --admin you@… --admin-name
"…"` creates the first admin and prints its password once; sign in, change it from the account
menu (your name in the top-right corner > **Change password…**), then add the team from
**Manage users**.

**Other installs:** a laptop install for one estimator needs no accounts. For a team:

1. Set `AUTH_REQUIRED=true` and the host name(s) in `ALLOWED_HOSTS`, and run the app behind an
   HTTPS reverse proxy ([DEPLOYMENT.md](DEPLOYMENT.md), section 1).
2. Open the app: it shows **Set up Estimator**. Create the first admin account there. For a
   server without a browser, set `ADMIN_EMAIL` and `ADMIN_PASSWORD` instead; the account is
   created at start-up, then remove the two variables and change the password in the app.
3. Add the team from **Manage users**.

Without `AUTH_REQUIRED`, an admin can also be created later from **Set up sign-in…** in the
account menu at the top right. Once the first account exists, everyone must sign in; the old shared `APP_PASSWORD` is
then ignored.

## Backups and restore

A backup is one `estimator-backup-<UTC time>.tar.gz` (`.tar.gz.age` when encrypted) holding the database (accounts and
history included) and every uploaded drawing, sheet image and cache. Taking one is safe while
people are working.

**Production install.** Backups run by themselves: every night (`BACKUP_TIME`, 02:30 UTC by
default), before every upgrade and restore, each one verified, the newest `BACKUP_KEEP` (14)
kept, and copied off-site once the off-site bucket is configured (`deploy/.env` and
`deploy/.env.backup`)
([deploy/README.md](../deploy/README.md) › Install, step 5: do this, a backup on the same disk
does not survive losing the server).

```bash
deploy/ctl.sh backups                                    # archives and how the last run went
deploy/ctl.sh backup                                     # one now
deploy/ctl.sh offsite                                    # the archives in the off-site bucket
deploy/ctl.sh fetch estimator-backup-20261021-023000.tar.gz   # bring one back from off-site first
deploy/ctl.sh restore estimator-backup-20261021-023000.tar.gz
deploy/ctl.sh restore estimator-backup-20261027-023000.tar.gz.age --identity client-backup-key.txt
```

**Encrypted backups.** Once the business has a backup key (`BACKUP_AGE_RECIPIENTS` in
`deploy/.env`; [OPERATIONS.md](OPERATIONS.md) › Backup encryption), every archive ends in
`.tar.gz.age` and only the private key opens it: whoever restores needs the key file from the
business's password manager (`--identity`). Without it an encrypted backup cannot be restored
by anyone, so keep the key in two places and check it once a quarter
(`deploy/ctl.sh verify <archive> --identity <key file>`).

Archive names say what they are: `...-pre-upgrade` and `...-pre-restore` are the backups
`upgrade` and `restore` take first; `...-empty` is the backup of an install with no projects
and at most one account (SQLite installs only), which the nightly run does not copy off-site, so
after losing a server the newest off-site archive is still a real one (`deploy/ctl.sh backup`
copies it anyway).

`restore` asks you to type `RESTORE`, takes a safety backup of the current data (if that
backup fails it says so and asks for `RESTORE` a second time before going on without one),
restores, and starts the app again; everything since the backup is lost and everyone signs in
again. It warns when the archive is an `-empty` one. The health check raises an alert when the
newest backup is too old or the off-site copy failed.

**Other installs.** Run the backup tool yourself, on a schedule:

```bash
cd backend
.venv/bin/python scripts/backup.py backup --out /srv/backups --keep 14      # keeps the newest 14
.venv/bin/python scripts/backup.py verify /srv/backups/estimator-backup-20261021-020000.tar.gz
# restore: stop the app, then
.venv/bin/python scripts/backup.py restore <archive> --force                # replaces the current data
```

Schedule it nightly (cron or a systemd timer) and copy the archives off the machine
([DEPLOYMENT.md](DEPLOYMENT.md), section 4).

**Either way, test a restore** every few months on a scratch machine or directory, and open a
project in the restored copy.

## Updating to a new version

**Production install:**

```bash
cd /opt/estimator
deploy/ctl.sh releases           # the release tags available, and the one running
deploy/ctl.sh upgrade            # backup, install the newest release, restart, wait until healthy
deploy/ctl.sh upgrade v1.0.1     # or a named release (example tag)
deploy/ctl.sh rollback           # if the new version is not healthy: back to the previous one
```

Versions are released as tags (the first is 1.0.0); the running version is shown at the foot of
the account menu. `upgrade` stops before changing anything if the tag does not exist, the
checkout has local changes or its backup fails, and keeps the running version so `rollback`
can return to it (its code and its image). While analyses are running it asks first (or stops,
when not run from a terminal); `--force` goes ahead, and they fail. If the failed version had
already changed the database, restore the backup `upgrade` took (`...-pre-upgrade`;
`deploy/ctl.sh backups` lists it). After a rollback, `upgrade` will not install the version
you rolled back from again unless you add `--force` (a newer release is fine), and
`deploy/ctl.sh up` keeps the rolled-back version. `upgrade --no-checkout` rebuilds the code as
it is on the server (a checkout you changed by hand); a plain `git pull` followed by `up` is
refused, because `up` only applies settings.

**Other installs:** take a backup, install the new source, `make install` and `make build`
(or `docker compose up -d --build`), restart, then check `/api/health`. To go back, reinstall
the previous version and restore the backup.

Either way: tell the team first, and pick a time when no drawing set is being analyzed (an
open project shows a progress bar under its tabs while one is). The app updates its database
itself when it starts. An analysis that was running when the app stopped is marked *The server
restarted before the analysis finished*; the estimator clicks **Analyze again** on the file.

**What an update can change in existing projects.** The database update keeps the quantities
of existing projects where a new rule would otherwise move them silently. For example, when
hangers became spaced per material, projects that already existed kept their one hanger spacing
(and their hangers below the slab), so approved takeoffs did not turn to *Changed since
approval*; an estimator switches **Settings › Hangers › Space hangers per material** on per
project when they want it. Improvements to how drawings are read apply only when a file or
sheet is analyzed again; analyzed sheets keep their items until then. Corrections that change
a computed quantity (for example no couplings on hub-and-spigot pipe) apply at once and are
listed in the version's change notes: tell estimators to re-check and re-approve the projects they are
pricing.

## AI settings and spend caps

The AI assists (Anthropic Claude) read what drawing geometry alone can't: title blocks of
scanned or unreadable sheets, legends and schedules the app can't read on its own, and
specification sections whose pipe material it can't turn into rules. Everything else is measured from the drawing,
and the AI never overrides what is drawn. On a clean vector set the analysis usually makes no
AI calls at all.

**What leaves the server.** Only while a drawing set is analyzed, and only for those sheets:

- a scanned sheet, or a sheet whose title block couldn't be read: the sheet reduced to 1,200 px
  plus crops of its right-hand and bottom edges (Claude Haiku 5.5);
- a legend sheet with no readable legend: up to 4 image tiles of it (Claude Opus 5.5);
- a schedule sheet with no readable fixture rows: up to 6 image tiles of it (Claude Haiku 5.5);
- a specification section naming a pipe material the parser couldn't structure: its text, at
  most 6,000 characters (Claude Haiku 5.5).

A failed or unsure image request is repeated once on the next model up. Never sent: the
uploaded file itself, other sheets, project, client, file or user names, takeoffs, templates or
prices. Answers (not images) are cached in `DATA_DIR/llm_cache`. Re-analyzing one sheet,
reviewing, exports and the Compare tab never call the AI. How Anthropic keeps and may use API
inputs and outputs is governed by the agreement of the account that owns the key (Anthropic's
Commercial Terms of Service and its data-retention documentation): have the account owner
confirm it suits the client's drawings before you set a key. The full list, with image sizes
and the models: [LLM.md › What leaves the server](LLM.md#what-leaves-the-server).

| Setting | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | The account the AI calls are billed to. Without it the AI is off and everything else works. |
| `LLM_DISABLED` | `0` | `1` turns the AI off for the whole install even with a key. |
| `LLM_MAX_CALLS_PER_DOC` | `40` | Most AI requests one uploaded file can make. |
| `LLM_MAX_CALLS_PER_DAY` | `300` | Most AI requests the whole install can make per UTC day (about $4 at the measured worst case). `-1` = no daily cap, `0` = cached answers only. |

- Each project can also turn the AI off in its **Settings** tab (*Use AI assist when analyzing
  drawings*).
- Everyone can see whether the AI is on at the foot of the account menu (your name in the
  top-right corner): *AI assist on* or *AI assist off*, with the server version. When it is
  off, each project's **Settings** > **AI assist** says *AI assist is off on this server*, and
  admins see why under **Details for whoever runs the server**: no key, turned off on the server, or the key was rejected
  (check the key and the Anthropic account).
- Reaching a cap is never an error: the analysis carries on as if the AI were off, and the
  server logs it once (`llm: daily AI call cap reached`).
- **Turning it off** for everyone: `LLM_DISABLED=1` (or remove the key) and restart
  (`deploy/ctl.sh up` on the production install). Nothing is sent to Anthropic then, and
  everything else keeps working: vector sets, the local OCR for outlined and scanned sheets,
  the legend, schedule and specification parsers, review, exports and Compare. What is lost is
  the fallback reading of title blocks, legends and schedules the parsers can't read; the
  estimator types a missing sheet number with **Edit sheet details…** and checks systems and
  sizes as usual.
- Answers are cached, so re-analyzing the same file costs nothing extra. Measured cost: about
  $0.35–0.56 for a scanned project, $0 for a clean vector set ([LLM.md](LLM.md)).

Keep the key only in `deploy/.env` (production) or `backend/.env`, never in the repository.
To replace it, see [OPERATIONS.md](OPERATIONS.md) › Rotating keys.

## DWG files

DWG uploads work out of the box. Estimator converts each DWG to DXF with its own converter,
`estimator-dwg2dxf` (built into the Docker image; [`tools/dwg2dxf`](../tools/dwg2dxf/README.md),
on the MIT-licensed ACadSharp library), then reads the DXF like any DXF upload. It reads DWG
R14 to 2018 (the newest format, which AutoCAD 2018 and every release since save); older files
(R13 and before) are refused at upload with a message asking for a newer DWG, a DXF or a PDF
(if the ODA File Converter is installed, it gets them instead).

The conversion runs as a separate process with the readers' limits (OPERATIONS.md › 4.10):
5 minutes, `READER_MEMORY_MB` of memory, none of the server's secrets in its environment, and
the analysis's **Stop** button. A file it cannot read fails with *The DWG file could not be
converted …*, and the estimator saves it as DXF or PDF instead.

Other converters are optional. If you prefer the Open Design Alliance's converter for some
files, install it and point `DWG_CONVERTER` at it; it is then tried first, and the built-in one
takes over when it fails:

| Converter | Licence | How |
|---|---|---|
| **estimator-dwg2dxf** (default) | MIT (ACadSharp) on .NET (MIT): [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md) | Nothing to do: in the image at `/usr/local/bin/estimator-dwg2dxf`. Outside Docker, build it with `tools/dwg2dxf/build.sh`. |
| **ODA File Converter** (Open Design Alliance), optional | Free to download, under the ODA's own terms; check them for your company's use | Install it in the image (`Dockerfile`) or on the machine; set `DWG_CONVERTER` to its path. |
| **LibreDWG** `dwg2dxf`, optional | GPL, run as a separate program (never shipped with Estimator) | Install the package that provides `dwg2dxf`; set `DWG_CONVERTER` to it. |

To check the converter on a running server: `deploy/ctl.sh compose exec app python -m
app.pipeline.dwg_convert --self-check` (Docker Compose: `docker compose exec estimator python -m
app.pipeline.dwg_convert --self-check`) converts a small drawing both ways; or upload a small
DWG to a scratch project.

## Upload limits and capacity

| Setting | Default | What it does |
|---|---|---|
| `MAX_UPLOAD_MB` | `200` | Largest file accepted. Keep the proxy's body limit a little above it (production: `MAX_REQUEST_BODY`, 210MB; nginx: `client_max_body_size 201m`). |
| `MAX_PAGES` | `500` | Most pages (or CAD sheets) in one file. |
| `WORKERS` | `2` | Files analyzed at the same time. More uses more memory and CPU. |
| `OCR_ENABLED` | `1` | Reads text drawn as shapes ("Print to PDF" sets) with local OCR, about 15 s per sheet. Nothing is sent anywhere. |
| `OCR_WORKERS`, `OCR_THREADS` | auto | Processes that read and trace pages in parallel (min(4, cores − 2)) and threads in each. Each worker can take 1–3.5 GB on large sheets: lower it on a small server. |
| `SCAN_DETECTION` | `1` | Traces scanned sheets automatically (every item goes to review). `0` leaves scans for manual takeoff. |
| `RENDER_DPI` | `150` | Resolution of the sheet images in the viewer. |
| `UPLOADS_PER_USER_PER_DAY`, `UPLOAD_MB_PER_USER_PER_DAY` | `200`, `10000` | Most files, and megabytes, one account may upload in any 24 hours (`0` = no limit). Over it the upload is refused with *Upload limit reached: ...*; raise the number if a real job needs more. |
| `API_READS_PER_MINUTE`, `API_WRITES_PER_MINUTE` | `3000`, `3000` | Requests per minute one signed-in account may make (`0` = no limit). Far above what the app sends while someone works (undoing a bulk edit of a whole sheet sends one change per item, and the app slows down and retries rather than stopping); they stop a runaway script or a stolen session. Over it the app shows *Too many requests from your account. Wait N seconds and try again.* |

Oversized files are refused at upload with a plain message. A page with an unreasonable amount
of linework or text is kept for manual takeoff instead of being analyzed, so one bad file can't
stall the server.

Uploaded files are never opened inside the server process: the upload check, the reading and
drawing of each sheet, the OCR and the marked-up PDF export each run in a separate process with
a time and memory limit. A file that crashes or hangs one of them fails only its sheet (shown
blank with *This sheet couldn’t be read (…)*), its analysis or its export, with a message;
everyone else carries on. The limits, with their defaults (set them in `deploy/.env` only if a
real drawing set needs it):

| Setting | Default | Limits |
|---|---|---|
| `UPLOAD_CHECK_TIMEOUT_S`, `UPLOAD_CHECK_MEMORY_MB` | `60`, `2048` | The check at upload (page count, password). |
| `PAGE_TIMEOUT_S` | `300` | Reading and drawing one sheet. |
| `OCR_PAGE_TIMEOUT_S` | `1800` | OCR or tracing of one sheet (the client's heaviest sheet takes over 6 minutes). |
| `READER_MEMORY_MB` | `6144` | Memory of each reading process; in a container at most 3/4 of `APP_MEMORY` (4,608 MB on `6g`). |
| `READER_ADDRESS_SPACE_MB` | `24576` | Address space of each reading process (Linux); keep it far above `READER_MEMORY_MB`. |
| `MAX_FAILED_PAGES` | `5` | Failed sheets in one file at which the whole analysis stops. |
| `JOB_TIMEOUT_MIN` | `240` | A whole analysis (0 = no limit). |
| `EXPORT_PDF_TIMEOUT_S` | `600` | The marked-up PDF export. |
| `EXPORT_PDF_PRESTART` | `true` | Keep the next PDF export's process started (about 150 MB idle), so an export starts at once. `false` starts it at each export (1-2 s). |

An estimator (or admin) can also **Stop** a running or queued analysis from its progress line
on the project page; the file then shows a neutral *Analysis stopped* (not *Analysis failed*)
with *<name> stopped the analysis.* and **Analyze again**. An analysis past `JOB_TIMEOUT_MIN`
still shows as failed. Details: [OPERATIONS.md](OPERATIONS.md) › 4.10. Watch the free disk space of `DATA_DIR`: uploaded sets, sheet images and
backups all live there.

## Health checks and logs

- **Status at a glance:** `deploy/ctl.sh status` (production) lists every check: database,
  disk, OCR, the analysis queue, backups (age and off-site copy) and the AI (on, off, key
  rejected, daily cap reached).
- **Uptime monitor:** point an external monitor at `https://<your host>/api/health?deep=1`,
  every 1–5 minutes, alerting on anything but 200. `GET /api/health` alone is the cheap
  liveness check the containers use. Details, alert meanings and what to do:
  [OPERATIONS.md](OPERATIONS.md) › Monitoring and › Alerts.
- **Logs:** `deploy/ctl.sh logs app` (also `caddy`, `backup`) on the production install;
  `docker compose logs -f estimator` or the terminal running `make dev` elsewhere. Technical
  details of errors go to the log, not to the estimator's screen; every response carries an
  `X-Request-ID` that matches its log line.
- **Slow analysis:** each finished drawing-set analysis records how long each step took, in
  total and per sheet (reading the file, title blocks, legend, detection; per sheet: views and
  scale, labels, pipes, fixtures, valves and risers, saving). Read it from the API while signed
  in (in the browser is fine): `https://<your host>/api/projects/<project id>/jobs` lists the jobs, each with `timings`
  (the project id is in the address bar). Text drawn as outlines and scans spend most of their
  time in OCR.
- **What to watch weekly:** the status, free disk space, that last night's backup was copied
  off the machine, and the AI spend on the Anthropic console. Review the user list every
  quarter and deactivate leavers.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Someone can't sign in: *Email or password is incorrect* | Wrong password, or the account is deactivated | Reset the password, or reactivate the account. |
| *Too many failed sign-ins. Try again in 15 minutes.* | Account locked after 5 failures | Wait, or reset the password (unlocks at once). |
| A user signs in and can only choose a password | They are on a temporary password | Expected: they choose their own and continue. |
| *View-only accounts can't make changes.* | The account's role is *View only* | Change its role if they should edit. |
| Browser shows *400 Invalid host header* | The name used isn't in `ALLOWED_HOSTS` | Add it (comma-separated) and restart. |
| *Request blocked: it didn't come from this site.* | The page was opened from another address than the site's own (`DOMAIN`, which sets `PUBLIC_ORIGIN`), or another site's page called the app | Use the app's own address; check the proxy forwards the `Host` header. Another site may call the app only if it is listed in `CORS_ORIGINS` (leave it empty). |
| An estimator can't delete a project (*Delete project (admins only)*) | Only admins delete projects | Delete it yourself if it should go; the deletion is listed under **Activity** › **Deleted projects**. |
| An analysis runs for hours | A very large or damaged file | **Stop** on its progress line (or wait: it stops by itself after `JOB_TIMEOUT_MIN`, 4 hours); then **Analyze again**, or ask for a clean PDF. |
| A sheet shows *This sheet couldn’t be read (it took longer than …)* or *(… memory)* | The sheet hit a reader limit, or the file is damaged | Usually a damaged page: a re-exported PDF fixes it. If real sheets of a good set hit it, raise `PAGE_TIMEOUT_S` / `OCR_PAGE_TIMEOUT_S` or the memory ([OPERATIONS.md](OPERATIONS.md) › 4.10). |
| Upload refused as too large | Over `MAX_UPLOAD_MB` / `MAX_PAGES`, or the proxy's body limit | Raise the limit (and the proxy's), or split the set. |
| *DWG files can’t be read here yet …* | An install without the built-in converter (a source install where `tools/dwg2dxf/build.sh` was not run) | See [DWG files](#dwg-files). |
| *This DWG was saved by AutoCAD R13 or older …* | The built-in converter reads R14 and later | Ask for it saved again as DWG 2000 or later, DXF or PDF (or install the ODA File Converter, see [DWG files](#dwg-files)). |
| *The DWG file could not be converted …* | A damaged DWG, or one the converter cannot read | Ask for a DXF or PDF of it (or try the ODA File Converter, see [DWG files](#dwg-files)). |
| *AI assist off* (at the foot of the account menu) | No key, `LLM_DISABLED=1`, or the key was rejected | Project **Settings** > **AI assist** > **Details for whoever runs the server** says which (admins); fix the key or the setting and restart. |
| *The server restarted before the analysis finished.* | The app stopped during an analysis | **Analyze again** on the file. |
| Analysis of "Print to PDF" sets is slow | OCR, about 15 s per sheet | Expected; keep `WORKERS` low on small servers. |
| Account changes or sign-ins missing from **Activity** on the Users page | Database created by an older version | Upgrade the database (see [Activity](#activity)). |
| Disk full | Sets, images and backups in the data volume | Delete finished projects you no longer need (after a backup; admins only), lower `BACKUP_KEEP`, or grow the disk ([OPERATIONS.md](OPERATIONS.md) › Disk filling up). |
| The health check reports a problem | See the check named | [OPERATIONS.md](OPERATIONS.md) › Alerts and common failures has one entry per check. |

## Admin checklist

- [ ] At least two admin accounts; everyone else estimator or view only as needed.
- [ ] Installed with the deploy kit (or: `AUTH_REQUIRED=true`, `ALLOWED_HOSTS` set, HTTPS proxy in
      front, `API_DOCS=0`).
- [ ] Nightly backups copied off the machine (`deploy/ctl.sh status` says *copied off-site*); a
      test restore done.
- [ ] Uptime monitor on `/api/health?deep=1`; `deploy/.env` kept in the password manager.
- [ ] AI key and daily cap agreed with whoever pays for the Anthropic account.
- [ ] A small DWG uploaded to a scratch project reads (the built-in converter works).
- [ ] A backup taken before every update.
