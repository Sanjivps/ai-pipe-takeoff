# Estimator administrator guide

For the person who runs Estimator for the team: user accounts and roles, backups and restore,
updates, the AI settings and their spend caps, the DWG converter, health checks and
troubleshooting. The technical reference behind each section is in
[DEPLOYMENT.md](DEPLOYMENT.md) (installation, HTTPS, PostgreSQL, backups in depth),
[LLM.md](LLM.md) (AI models and cost) and the configuration table in the
[README](../README.md#configuration).

Settings are environment variables, kept in `backend/.env` (or the container's environment).
After changing one, restart the app.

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
| **Admin** | Everything, plus managing users. Keep at least two admins so one can always reset the other. |
| **Estimator** | Upload drawings, review and edit takeoffs, approve, export, compare with manual takeoffs. |
| **Viewer** | Read and export only (project managers, owners, auditors). Every editing control is hidden, the viewer shows a **View only** badge, and the server refuses any change from a viewer whatever tool is used. |

![What a viewer sees: no editing tools, a View only badge](screenshots/guide/view-only.png)

### Add someone

1. Click **Add user**, enter the name and email, choose the role, click **Add user**.

   ![Add user](screenshots/guide/add-user.png)

2. The app shows a **temporary password once**. Copy it and give it to the person the way you
   would give any credential (the app sends no email).
3. At their first sign-in they must choose their own password. Until they do, the server
   answers nothing but the sign-in pages (this is enforced on the server, not only in the
   browser). Their status shows *Temporary password* until then.

### Change a role

Pick the new role in the user's **Role** list. It applies at once, also to a session that is
already open. You cannot change your own role; another admin can.

### Forgotten password or locked account

`…` > **Reset password** (or **Unlock and reset password** for a locked account). The person
is signed out everywhere and gets a new temporary password, shown to you once. An account
locks for 15 minutes after 5 wrong passwords (`LOGIN_MAX_FAILURES`,
`LOGIN_LOCKOUT_MINUTES`); a reset unlocks it.

If no admin can sign in at all, use the command line on the server:

```bash
cd backend
.venv/bin/python -m app.auth.cli list
.venv/bin/python -m app.auth.cli reset-password you@example.com      # prints a temporary password
.venv/bin/python -m app.auth.cli create-admin ops@example.com "Ops"  # asks for a password
# Docker: docker compose exec estimator python -m app.auth.cli reset-password you@example.com
```

### Someone leaves

`…` > **Deactivate**. They are signed out everywhere and can't sign in. Accounts are never
deleted, so their name stays on the history of their work; **Reactivate** restores access.
The last active admin can't be deactivated or demoted.

### Account history

**Account changes** at the bottom of the Users page lists every account added, role changed,
password reset, deactivated and reactivated: who did it and when. Passwords never appear in
the history. Only admins see it; project changes are on each project's **Activity** tab.

> A database created before this version keeps working, but cannot hold install-wide history
> until it is upgraded; until then account changes are left out of the list and the server
> logs *Account changes are not recorded in the history*. New installs record them from the
> start.

## Turning on sign-in

A local install (one estimator on their own computer) needs no accounts. For a team:

1. Set `AUTH_REQUIRED=true` and the host name(s) in `ALLOWED_HOSTS`, and run the app behind an
   HTTPS reverse proxy ([DEPLOYMENT.md](DEPLOYMENT.md), section 1).
2. Open the app: it shows **Set up Estimator**. Create the first admin account there. For a
   server without a browser, set `ADMIN_EMAIL` and `ADMIN_PASSWORD` instead; the account is
   created at start-up, then remove the two variables and change the password in the app.
3. Add the team from **Manage users**.

Without `AUTH_REQUIRED`, an admin can also be created later from **Set up sign-in** in the top
bar. Once the first account exists, everyone must sign in; the old shared `APP_PASSWORD` is
then ignored.

## Backups and restore

`backend/scripts/backup.py` writes one `.tar.gz` holding the database and every uploaded
drawing, sheet image and cache. It is safe to run while people are working.

```bash
cd backend
.venv/bin/python scripts/backup.py backup --out /srv/backups --keep 14      # keeps the newest 14
.venv/bin/python scripts/backup.py verify /srv/backups/estimator-backup-20261021-020000.tar.gz
# Docker:
docker compose exec estimator python scripts/backup.py backup --out /data/backups --keep 14
```

- **Schedule it nightly** (cron or a systemd timer), for example
  `0 2 * * * cd /opt/estimator/backend && .venv/bin/python scripts/backup.py backup --out /srv/backups --keep 14`.
- **Copy the archives off the machine** (another server, a storage bucket). A backup on the same
  disk does not survive losing the disk.
- **Test a restore** every few months into a scratch directory:
  `DATA_DIR=/tmp/restore-test .venv/bin/python scripts/backup.py restore <archive>`.

**Restore** (replaces the data with the backup; everything since the backup is lost):

1. Stop the app.
2. `cd backend && .venv/bin/python scripts/backup.py restore <archive> --force`
   (into an empty `DATA_DIR` / database, leave out `--force`).
3. Start the app and sign in. Accounts and passwords come back with the database; sessions
   opened after the backup are gone, so people sign in again.

`restore` checks the archive first and refuses to overwrite existing data without `--force`.
PostgreSQL installs need the PostgreSQL client tools (`pg_dump`, `psql`) of the server's major
version ([DEPLOYMENT.md](DEPLOYMENT.md), section 4).

## Updating to a new version

1. Tell the team, and pick a time when no drawing set is being analyzed (an open project
   shows a progress bar under its tabs while one is).
2. **Take a backup** (above) and keep it until the new version has run for a few days.
3. Install the new version:
   - Docker: get the new source, then `docker compose up -d --build`.
   - Without Docker: get the new source, `make install`, `make build`, then restart the app
     service.
4. The app updates its database itself when it starts. Check that it is healthy
   (`/api/health`, below), sign in, open a project and a sheet.
5. If something is wrong, go back: reinstall the previous version and restore the backup from
   step 2.

An analysis that was running when the app stopped is marked *The server restarted before the
analysis finished*; the estimator clicks **Retry analysis** on the file.

## AI settings and spend caps

The AI assists (Anthropic Claude) read what drawing geometry alone can't: title blocks of
scanned or unreadable sheets, legends and schedules the parser couldn't read. Everything else
is measured from the drawing, and the AI never overrides what is drawn. On a clean vector set
the analysis makes no AI calls at all.

| Setting | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | The account the AI calls are billed to. Without it the AI is off and everything else works. |
| `LLM_DISABLED` | `0` | `1` turns the AI off for the whole install even with a key. |
| `LLM_MAX_CALLS_PER_DOC` | `40` | Most AI requests one uploaded file can make. |
| `LLM_MAX_CALLS_PER_DAY` | `300` | Most AI requests the whole install can make per UTC day (about $4 at the measured worst case). `-1` = no daily cap, `0` = cached answers only. |

- Each project can also turn the AI off in its **Settings** tab (*Use AI assist when analyzing
  drawings*).
- When the AI is off, the top bar says *AI assist off* and the project settings say why: no
  key, turned off on the server, or the key was rejected (check the key and the Anthropic
  account).
- Reaching a cap is never an error: the analysis carries on as if the AI were off, and the
  server logs it once (`llm: daily AI call cap reached`).
- Answers are cached, so re-analyzing the same file costs nothing extra. Measured cost: about
  $0.35–0.56 for a scanned project, $0 for a clean vector set ([LLM.md](LLM.md)).

Keep the key only in `backend/.env` or the container's secrets; never in the repository.

## DWG files

Estimator reads PDF and DXF on its own. A DWG is converted to DXF first, which needs one of:

| Converter | Licence | How |
|---|---|---|
| **ODA File Converter** (Open Design Alliance) | Free to download, under the ODA's own terms; check them for your company's use | Install it on the server; it is found on the usual paths. |
| **LibreDWG** `dwg2dxf` | GPL, run as a separate program (not linked into Estimator) | Install the package that provides `dwg2dxf`. |
| None | | Estimators save DWG drawings as DXF or PDF from AutoCAD or Revit. |

If the converter is somewhere else, set `DWG_CONVERTER` to its path. Without a converter, a
DWG upload is refused with a message telling the estimator to save it as DXF or PDF. To test,
upload a small DWG to a scratch project.

## Upload limits and capacity

| Setting | Default | What it does |
|---|---|---|
| `MAX_UPLOAD_MB` | `200` | Largest file accepted. Set the reverse proxy's body limit a little above it (nginx `client_max_body_size 201m`). |
| `MAX_PAGES` | `500` | Most pages (or CAD sheets) in one file. |
| `WORKERS` | `2` | Files analyzed at the same time. More uses more memory and CPU. |
| `OCR_ENABLED` | `1` | Reads text drawn as shapes ("Print to PDF" sets) with local OCR, about 15 s per sheet. Nothing is sent anywhere. |
| `RENDER_DPI` | `150` | Resolution of the sheet images in the viewer. |

Oversized files are refused at upload with a plain message. A page with an unreasonable amount
of linework or text is kept for manual takeoff instead of being analyzed, so one bad file can't
stall the server. Watch the free disk space of `DATA_DIR`: uploaded sets, sheet images and
backups all live there.

## Health checks and logs

- **Health check:** `GET /api/health` answers `{"status":"ok", …}` without signing in. Point
  your uptime monitor at `https://<your host>/api/health`; the Docker image already uses it as
  its container health check (`docker compose ps` shows *healthy*).
- **Logs:** `docker compose logs -f estimator`, or the app service's journal
  (`journalctl -u <service>`). Each analysis, AI cap, failed sign-in lockout and server error is
  logged; technical details of errors go to the log, not to the estimator's screen.
- **What to watch:** the health check, free disk space, that last night's backup exists and
  was copied off the machine, and the AI spend on the Anthropic console.

See [DEPLOYMENT.md](DEPLOYMENT.md) for the reverse proxy, PostgreSQL and the full list of
security settings.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Someone can't sign in: *Email or password is incorrect* | Wrong password, or the account is deactivated | Reset the password, or reactivate the account. |
| *Too many failed sign-ins. Try again in 15 minutes.* | Account locked after 5 failures | Wait, or reset the password (unlocks at once). |
| A user signs in and can only choose a password | They are on a temporary password | Expected: they choose their own and continue. |
| *View-only accounts can't make changes.* | The account is a viewer | Change its role if they should edit. |
| Browser shows *400 Invalid host header* | The name used isn't in `ALLOWED_HOSTS` | Add it (comma-separated) and restart. |
| *Request blocked: it didn't come from this site.* | The page was opened from another address than the one the proxy forwards | Use the app's own address; check the proxy forwards the `Host` header. |
| Upload refused as too large | Over `MAX_UPLOAD_MB` / `MAX_PAGES`, or the proxy's body limit | Raise the limit (and the proxy's), or split the set. |
| *DWG files need conversion …* | No DWG converter installed | See [DWG files](#dwg-files). |
| *AI assist off* in the top bar | No key, `LLM_DISABLED=1`, or the key was rejected | Project Settings says which; fix the key or the setting and restart. |
| *The server restarted before the analysis finished.* | The app stopped during an analysis | **Retry analysis** on the file. |
| Analysis of "Print to PDF" sets is slow | OCR, about 15 s per sheet | Expected; keep `WORKERS` low on small servers. |
| Account changes missing from the Users page | Database created by an older version | Upgrade the database (see [Account history](#account-history)). |
| Disk full | Sets, images and backups in `DATA_DIR` | Move backups off the machine; delete old projects you no longer need (after a backup). |

## Admin checklist

- [ ] At least two admin accounts; everyone else estimator or viewer as needed.
- [ ] `AUTH_REQUIRED=true`, `ALLOWED_HOSTS` set, HTTPS proxy in front, `API_DOCS=0`.
- [ ] Nightly backup scheduled and copied off the machine; a test restore done.
- [ ] Uptime monitor on `/api/health`; disk space watched.
- [ ] AI key and daily cap agreed with whoever pays for the Anthropic account.
- [ ] DWG converter installed, or the team knows to send DXF or PDF.
- [ ] A backup taken before every update.
