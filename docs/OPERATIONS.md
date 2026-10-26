# Operations runbook

For whoever keeps a production Estimator running: what to watch, where the logs are, what
each alert means and what to do, how to scale, and how to rotate keys. The install,
upgrade and restore procedures are in [`deploy/README.md`](../deploy/README.md);
accounts, PostgreSQL and the backup tool in [`DEPLOYMENT.md`](DEPLOYMENT.md).

All commands run from the checkout on the server (e.g. `/opt/estimator`).

## 1. What runs where

| Container | Image | Role | Data |
|---|---|---|---|
| `app` | `estimator:latest` (built from this repo) | FastAPI API + web app + background analysis (in-process thread pool, `WORKERS` jobs at a time) + local OCR | volume `estimator_data` → `/data`: `app.db` (SQLite), `projects/` (uploaded drawings, sheet images, page caches), LLM cache and daily counter |
| `caddy` | `caddy:2.11.7-alpine` | HTTPS termination, certificates, HSTS, compression, upload limit | volumes `estimator_caddy_data` (certificates, keys), `estimator_caddy_config` |
| `backup` | same as `app` | nightly backup loop (`deploy/backup/backup-loop.sh`) | `estimator_data` (read), `estimator_backups` → `/backups` |
| `db` (optional) | `postgres:17.8-alpine` | PostgreSQL when `COMPOSE_PROFILES=postgres` | `estimator_pgdata` |

The app is a **single process by design**: analysis jobs, their progress, the approval-hash
cache and the sign-in rate limiter live in that process. Run one `app` container (see
Scaling).

Uploaded drawings are never parsed inside that process. PDFium, qpdf and the OCR read them in
child processes (`backend/app/sandbox.py`) with time and memory limits: a short-lived one for
the upload check, one reader per running analysis (sheets are read and drawn there), the
shared page-reading pool (`OCR_WORKERS`) and a short-lived one for each marked-up PDF
export. A file that crashes, hangs or floods a reader fails its sheet, its analysis or its
export with a message (see 4.10); the API and other users' jobs carry on.
`ps` inside the container therefore shows several `python` processes while analyses run.

## 2. Monitoring

### Health endpoints

| URL | Use | Answers |
|---|---|---|
| `GET /api/health` | liveness (container health check, load balancers) | `{"status":"ok","version":...,"llm_available":...}`, always 200 while the process serves |
| `GET /api/health?deep=1` | **uptime monitor** and `deploy/ctl.sh status` | every check below; **503 when any check fails**, 200 for ok/warn |

Both also answer `HEAD` with the same status code, for monitors and load balancers that use it.

The deep report's sentences and numbers are shown to signed-in admins, to calls from the
server itself (`deploy/ctl.sh status`) and to requests carrying the header
`X-Health-Token: <HEALTH_TOKEN>`; anyone else gets only the statuses.

| Check | ok | warn | fail |
|---|---|---|---|
| `database` | `SELECT 1` round trip | slower than 1 s | error |
| `disk` (data volume) | — | < 5 GB free, or < 10 % free and < 20 GB | < 1 GB free, or < 3 % free and < 5 GB |
| `ocr` | engine + 3 models present (or `OCR_ENABLED=false`) | — | engine or models missing |
| `jobs` | — | a job queued > `QUEUE_WAIT_WARN_MINUTES` (15) or running > `JOB_STUCK_MINUTES` (120) | — |
| `backups` (when `BACKUP_DIR` is set, as in production) | newest archive ≤ `BACKUP_MAX_AGE_HOURS` (26 h) | older than that, last run failed, off-site copy failed, or none yet (first day) | older than 3× the limit, none after the first day, or the folder is missing |
| `ai` | on (calls today / cap) or deliberately off | API key rejected, or daily cap reached | — |
| `auth` | accounts (or a deliberate shared password / open install) | `AUTH_REQUIRED` and no account yet: the first-run setup page is open to anyone | — |

`alerts` lists every non-ok check as one sentence. The app logs a line whenever the set of
alerts changes (logger `app.services.health`).

### External uptime monitor (set this up)

Nothing on the server can tell you the server is down. Use an external pinger:

* **URL** `https://<DOMAIN>/api/health?deep=1`, interval 1–5 min, alert when the status is
  not 200 or the request times out (≥ 2 consecutive failures to avoid flapping on restarts).
  Optionally also alert on warn-level problems (failed backup run or off-site copy, disk
  filling up, AI key rejected, stuck job), which answer 200: in Uptime Kuma use an
  *HTTP(s) – Keyword* monitor with keyword `"status":"warn"` and **Invert Keyword** ticked, or
  an *HTTP(s) – Json Query* monitor with expression `status` and expected value `ok`. The
  overall status is the worst check, so the body contains `"status":"warn"` exactly when the
  report is warn (fail is already caught by the 503). Don't match `"status":"ok"` as a plain
  keyword: every check carries its own status, so it matches whenever any one check is ok.
  Statuses are shown to everyone, so `X-Health-Token` is only needed for the sentences.
* **Backup heartbeat** (dead-man's switch): a Healthchecks.io check or Uptime Kuma *Push*
  monitor with a 1-day period and ~2 h grace; put its URL in `BACKUP_HEARTBEAT_URL`. The
  backup loop pings it after every good run and `<url>/fail` after a failed one, so you also
  hear about it when the whole server is gone.
* **Certificate expiry**: most uptime tools warn on certificates expiring within 14 days;
  Caddy renews at ~30 days, so such a warning means renewal is failing (see 4.3).

### Error reporting (optional)

Set `SENTRY_DSN` (Sentry, or self-hosted GlitchTip/Sentry) in `deploy/.env` and
`deploy/ctl.sh up`. Unhandled request errors and failed analysis jobs are reported with the
release (`estimator@<version>`) and environment (`SENTRY_ENVIRONMENT`). No request bodies,
cookies or e-mail addresses are sent. `SENTRY_TRACES_SAMPLE_RATE` (default 0) enables
performance traces.

## 3. Logs

| Source | How to read | Format |
|---|---|---|
| app | `deploy/ctl.sh logs app` | JSON lines (`LOG_FORMAT=json`) |
| caddy (access + TLS) | `deploy/ctl.sh logs caddy` | JSON lines |
| backup | `deploy/ctl.sh logs backup`, plus `deploy/ctl.sh backups` (`last-run.json`) | text |

Docker keeps them in its `json-file` driver under `/var/lib/docker/containers/<id>/`,
rotated at 20 MB × 5 files per container (about 100 MB each), so they survive restarts but
not `docker compose down`. To keep logs longer or search them centrally, ship them with any
Docker-log collector (Vector, Promtail/Loki, Fluent Bit, the Datadog/Better Stack agents),
or switch the `x-logging` block in `docker-compose.prod.yml` to `journald`.

App log fields: `ts` (UTC), `level`, `logger`, `msg`, `request_id`; request lines
(`logger: app.request`) add `method`, `path`, `status`, `duration_ms`, `client`,
`user_id`; job lines add `event` (`job_started`/`job_done`/`job_failed`), `job_id`,
`job_kind`, `project_id`, `duration_s`, `queued_s`; errors add `exc` (traceback). Every
response carries `X-Request-ID`, the same id as its log line (send your own
`X-Request-ID` to correlate). `/api/health` and static files log at DEBUG (set
`LOG_LEVEL=DEBUG` to see them).

```bash
# server errors in the last hour
deploy/ctl.sh compose logs --since 1h --no-log-prefix app | jq -c 'select(.level=="error")'
# slowest requests
deploy/ctl.sh compose logs --since 24h --no-log-prefix app | jq -c 'select(.logger=="app.request") | [.duration_ms,.method,.path,.status]' | sort -rn | head
# one request end to end
deploy/ctl.sh compose logs --no-log-prefix app | jq -c 'select(.request_id=="<id from the X-Request-ID header>")'
# analysis jobs and how long they took
deploy/ctl.sh compose logs --no-log-prefix app | jq -c 'select(.event=="job_done" or .event=="job_failed") | [.ts,.job_kind,.duration_s,.event]'
```

## 4. Alerts and common failures

### 4.1 Site down (monitor reports timeouts / 502 / 503)

1. `deploy/ctl.sh status`. If `app` is not `healthy`: `deploy/ctl.sh logs app` (look for
   a traceback at start-up, `MemoryError`, or the container restarting).
2. **502 from Caddy** = app not answering: `deploy/ctl.sh compose restart app`. Restarting
   marks analyses that were running as failed ("The server restarted before the analysis
   finished."); estimators re-run them from the Sheets tab.
3. **503 from the deep health check** = a check failed: the body (with the token) or
   `deploy/ctl.sh status` says which; see below.
4. Out of memory (`docker inspect estimator-app-1 --format '{{.State.OOMKilled}}'` is
   `true`): lower `WORKERS` or raise `APP_MEMORY` (and the server's RAM), then
   `deploy/ctl.sh up`.

### 4.2 Disk filling up (`disk` warn/fail)

Uploads and analysis fail when the disk is full. Find what grew: `docker system df -v`
(volumes), `deploy/ctl.sh backups` (archive sizes). Then: delete finished projects in the app
(deletes their drawings and images), lower `BACKUP_KEEP` (off-site copies stay), prune
unused images (`docker image prune -a` keeps the running ones), or grow the disk. Docker
logs are capped (section 3).

### 4.3 HTTPS certificate not issued or not renewing

`deploy/ctl.sh logs caddy | grep -i -E 'error|acme|challenge'`. Usual causes: DNS does not
point at this server (`dig +short <DOMAIN>`), port 80 or 443 blocked (cloud firewall /
security group as well as `ufw`), or rate limits after many failed attempts (wait an hour).
Caddy retries on its own; certificates live in the `estimator_caddy_data` volume (never
delete it casually: re-issuing too often hits Let's Encrypt limits).

### 4.4 Backups (`backups` warn/fail, or the heartbeat monitor fires)

* `deploy/ctl.sh backups` shows the archives and `last-run.json` (`ok`, `offsite`, `error`).
* `deploy/ctl.sh logs backup` shows the run. Re-run now: `deploy/ctl.sh backup`.
* **Off-site failed:** credentials expired/rotated, bucket policy, or network; fix the
  `RCLONE_CONFIG_OFFSITE_*` values in `deploy/.env.backup`, `deploy/ctl.sh up`,
  `deploy/ctl.sh backup`.
* **No recent backup** but no failure recorded: the backup container is not running
  (`deploy/ctl.sh status`); `deploy/ctl.sh up` starts it.
* **PostgreSQL:** `pg_dump` in the image is version 17 and dumps servers up to 17.

### 4.5 Analysis queue (`jobs` warn)

* *Waited N min for a free worker*: all `WORKERS` are busy (large outlined-text sets take
  12–20 s of OCR per sheet). Wait, or raise `WORKERS` if the server has spare CPU and RAM
  (each worker ~1–2 GB on a big set).
* *Running for N min*: a job is stuck or very slow. Check `deploy/ctl.sh logs app` for that
  `job_id`. A restart of `app` fails it cleanly; the estimator re-runs it.
* *failed in the last 24 h* is informational; the reason is on the document/sheet in the app
  and in the log (`event: job_failed`, with traceback).

### 4.6 `database` fail

SQLite: the data volume is full or read-only (see 4.2), or the file is damaged (restore the
latest backup: [`deploy/README.md`](../deploy/README.md) › Backups and restore).
PostgreSQL: `deploy/ctl.sh logs db`, check `DATABASE_URL` and that the `db` container is
healthy.

If the app doesn't start after an upgrade and its log shows a migration error, see
section 8.

### 4.7 `ocr` fail

The image was built without the OCR models (should be impossible: the build runs an OCR
self-check). Rebuild: `deploy/ctl.sh up`. Outlined-text drawings ("Print to PDF" sets) need
OCR; normal CAD PDFs do not.

### 4.8 `ai` warn

* *API key was rejected*: the Anthropic key was revoked or mistyped; rotate it (section 6).
* *Daily AI call cap reached*: assists stop until 00:00 UTC; raise `LLM_MAX_CALLS_PER_DAY`
  if the spend is expected (docs/LLM.md has the per-project costs).

### 4.9 Other everyday problems

| Symptom | Cause / fix |
|---|---|
| Upload fails "File exceeds the 200 MB upload limit" | Raise `MAX_UPLOAD_MB` and `MAX_REQUEST_BODY` together. |
| A user is locked out ("Too many failed sign-ins") | Wait `LOGIN_LOCKOUT_MINUTES` (15) or an admin resets the password (Users page); no admin left: `deploy/ctl.sh reset-password <email>`. |
| "Request blocked: it didn't come from this site" | The site is opened under a host name other than `DOMAIN`. Use the configured name (or add the other name to `DOMAIN`'s certificate and `ALLOWED_HOSTS`). |
| DWG upload refused | No DWG converter in the image (licensing decision pending): ask for DXF or PDF. |
| Everything slow while a big set is analysed | Expected on small servers: OCR uses the CPU. Raise `APP_CPUS` / the server size, or keep `WORKERS` low so estimators' requests stay responsive. |

### 4.10 A drawing crashes, hangs or floods the reader

Every read of an uploaded file runs in a child process with these limits (environment
variables, `backend/app/config.py`):

| Setting | Default | What happens past it |
|---|---|---|
| `UPLOAD_CHECK_TIMEOUT_S` / `UPLOAD_CHECK_MEMORY_MB` | 60 s / 2048 MB | The upload is refused (422 "Couldn’t read this PDF (it took longer than 1 minute)…"). |
| `PAGE_TIMEOUT_S` | 300 s | Reading and drawing one sheet: the sheet is shown blank with a warning ("This sheet couldn’t be read (…)"), the reader restarts for the next sheet. |
| `OCR_PAGE_TIMEOUT_S` | 1800 s | OCR / scan tracing of one sheet: the sheet keeps its linework with a warning that its drawn text (or the scan) could not be read. Measured on the client's 18-sheet set (4 CPUs, 2 workers, as in production): 25–377 s per sheet, 1,076 s in all; the limit leaves about 5× for a slower server or two analyses at once. |
| `READER_MEMORY_MB` | 6144 MB | Resident memory of each reader process (the job's reader and every page-reading worker), checked 4× a second: same outcome as a time-out, "it needed more than 4,608 MB of memory". In a container the limit used is at most 3/4 of the container's memory limit (cgroup `memory.max`): 4,608 MB with `APP_MEMORY=6g`, so one runaway reader is stopped before it fills the container. Measured peaks per reader: ~1.9 GB on the client's 18-sheet vector set, ~3.1 GB tracing the client's scanned set. |
| `READER_ADDRESS_SPACE_MB` | 24576 MB | Linux `RLIMIT_AS` of every reader: a single absurd allocation fails at once. Keep it well above `READER_MEMORY_MB` (onnxruntime maps ~2.5× the memory it uses). |
| `EXPORT_PDF_TIMEOUT_S` | 600 s | The marked-up PDF export (it copies and marks up the uploaded drawings): the export is refused (422 "The marked-up PDF couldn’t be made (…)"); Excel and CSV exports still work. Same memory limit as a reader. Starting that process adds 1–2 s to each PDF export. |
| `MAX_FAILED_PAGES` | 5 | Sheets of one file that may fail as above before the whole analysis stops ("5 sheets of this drawing set couldn’t be read…"). A file whose every sheet fails stops at once. |
| `JOB_TIMEOUT_MIN` | 240 | A whole analysis job: it stops with "The analysis took longer than the 4 hours limit…". 0 = no limit. |

Readers also get no core dumps, a 4 GB cap on any file they write, and on Linux
`oom_score_adj=1000`: if the container itself runs out of memory (`APP_MEMORY`), the kernel
kills a reader, not the API (checked in a memory-limited container: the kernel took the
reader that allocated, a sibling reader and the API process carried on). A reader killed
that way gets one more try in a fresh process, since it may have been killed for another
process's memory; if it is killed again its sheet gets the warning ("the server ran out of
memory"). The memory watch samples 4× a second, so a reader that allocates very fast can
reach the container limit first; the kernel then takes it as above. Each failure is logged
with its technical cause (`the reader failed (the reader crashed; killed by SIGSEGV)`,
`… killed by SIGKILL` for the kernel's OOM killer). Do not run the app under an orchestrator
that kills the whole container on any out-of-memory event (Kubernetes with cgroup v2 sets
`memory.oom.group`): the readers' `oom_score_adj` only helps when the kernel picks one process.

Memory budget per `app` container: the API process (~0.5 GB while it analyses; the page
geometry stays in the readers and the page cache) + one reader per running job (`WORKERS`)
+ `OCR_WORKERS` page-reading workers, each up to `READER_MEMORY_MB`. On the default
`APP_MEMORY=6g`, `WORKERS=2`, `OCR_WORKERS=2` the measured peak is ~2.5–3.5 GB for one job on
the client's vector set (the API process itself stays under ~0.6 GB, it was ~2 GB before the
readers moved out), more while scans are traced (each tracing worker up to ~3 GB). Should
two big jobs push the container to its limit, the kernel kills a reader (its sheet gets the
warning) rather than the API.

**Not isolated (residual risk).** The analysis of a DXF upload (`ezdxf`, pure Python) and
the detection steps that run on sheets already read (the page cache, plain data) run in the
API process. A crafted DXF can make that analysis slow or large, but not crash the process
the way a C library can: it is bounded by `JOB_TIMEOUT_MIN` and the Stop button, not by a
memory limit (the container limit and the readers' `oom_score_adj` still apply). The DXF
upload check runs in a child like the PDF one.

**Stopping an analysis.** An estimator or admin can stop a queued or running job:
`POST /api/jobs/{job_id}/cancel` (viewers cannot). It ends as failed ("<name> stopped the
analysis.", message `Stopped`), the processes reading its file are killed, and the document
can be analysed again (`POST /api/documents/{id}/reanalyze`, the retry button on a failed
drawing set). In the web app: the Stop button on the analysis progress line of the project page.

## 5. Scaling

* **Vertical first.** More CPU speeds up OCR and analysis (set `APP_CPUS`), more RAM allows
  more parallel jobs (`WORKERS`, `APP_MEMORY`). A 4 vCPU / 8 GB server handles a team of
  estimators with a couple of concurrent analyses; 8 vCPU / 16 GB with `WORKERS=4` for heavier
  use.
* **One app container.** Jobs run inside the app process, so do not run several `app`
  replicas behind the proxy: a second replica would not see the first one's running jobs.
  Scaling out needs an external job queue (a future change); until then, scale up.
* **Database.** SQLite (WAL mode) is fine for one server and a team; PostgreSQL
  (`COMPOSE_PROFILES=postgres`) suits larger installs or a managed database (point
  `DATABASE_URL` at it and leave the profile off). Migrate by backup + restore into the new
  database (`DEPLOYMENT.md` › PostgreSQL).
* **Storage.** The data volume grows with projects (drawings + 150-dpi sheet images + page
  caches); budget ~150 MB per project plus `BACKUP_KEEP` compressed copies.

## 6. Rotating keys and secrets

All secrets live in `deploy/.env` (mode 600, never in git). After editing, apply with
`deploy/ctl.sh up` (recreates only the containers whose settings changed).

| Secret | Rotate how | Effect |
|---|---|---|
| `ANTHROPIC_API_KEY` | Create a new key in the Anthropic console, replace it, `deploy/ctl.sh up`, then revoke the old key. | AI assists continue with the new key; cached AI answers stay valid. |
| `HEALTH_TOKEN` | `openssl rand -hex 24`, replace, `deploy/ctl.sh up`, update the uptime monitor's header. | Old token stops unlocking details immediately. |
| `RCLONE_CONFIG_OFFSITE_*` (bucket keys, `deploy/.env.backup`) | Create the new key, replace, `deploy/ctl.sh up && deploy/ctl.sh backup`, check `offsite: ok`, delete the old key. | — |
| `SENTRY_DSN` | Replace (new client key in the Sentry project), `deploy/ctl.sh up`. | — |
| `POSTGRES_PASSWORD` + `DATABASE_URL` | `deploy/ctl.sh compose exec db psql -U estimator -c "ALTER USER estimator PASSWORD '<new>'"`, update both values, `deploy/ctl.sh up`. | Brief reconnect. |
| User passwords | Each user: account menu › Change password. Admin: Users › Reset password (signs that user out everywhere). | — |
| All sessions (suspected compromise) | Reset the affected users' passwords (signs them out), or deactivate and reactivate accounts. | Users sign in again. |
| TLS certificates | Automatic (Caddy). To force re-issue, `deploy/ctl.sh compose down caddy`, delete the `estimator_caddy_data` volume, `deploy/ctl.sh up` (mind Let's Encrypt rate limits). | — |

Keep a copy of `deploy/.env` in your password manager: it is needed to rebuild the server
(the off-site remote and keys especially).

## 7. Routine

| When | What |
|---|---|
| Daily (automatic) | Backup at 02:30 UTC, verified, copied off-site; health checked by the uptime monitor. |
| Weekly | Glance at `deploy/ctl.sh status`; `apt` security updates install themselves (`unattended-upgrades`); reboot when `/var/run/reboot-required` exists (containers come back on their own). |
| Monthly | `deploy/ctl.sh upgrade --pull` when there is a new release; `docker image prune -a` to reclaim space. |
| Quarterly | Test a restore from the off-site copy on a scratch machine (deploy/README.md). Review user accounts (deactivate leavers). |

## 8. Upgrades and database migrations

`deploy/ctl.sh upgrade [--pull]` (procedure in [`deploy/README.md`](../deploy/README.md) ›
Upgrade) backs up first, then starts the new image. The new app migrates the database
itself before it serves requests (Alembic revisions, [`DEPLOYMENT.md`](DEPLOYMENT.md) ›
Database migrations): nothing to run by hand.

* **What to expect.** The log shows `Database schema upgraded: <old> -> <new>` once per
  upgrade that changes the schema, and nothing on ordinary restarts. The first start of the
  version that introduced migrations also logs `Adopted a database created before migrations
  existed` (it adds what older installs lack and rebuilds `audit_events` on SQLite: seconds,
  even for a large history).
* **Which revision is the database at?**
  `deploy/ctl.sh compose exec app python -m app.db current`; `... python -m app.db check`
  exits 1 when it is behind the code.
* **The new version doesn't become healthy and the log shows a migration error.** The
  migration ran in one transaction and was rolled back, so the database is as before. Run
  `deploy/ctl.sh rollback` (previous image) and report the error with the log lines. If the
  log shows the migration completed but the new version still fails, the database is at the
  new revision: roll back *and* restore the backup the upgrade took (`deploy/ctl.sh
  backups`, then the restore steps in `deploy/README.md`), since the previous version may
  not understand the new schema.
* **Start-up waits on "database is locked" / takes long.** Another process holds the
  migration lock (a second `app` container, or a `python -m app.db upgrade` someone
  started). It waits up to 10 minutes; check `deploy/ctl.sh status` for duplicates.
* **Restoring an older backup** into a newer version is fine: the database is migrated
  forward at the next start.
