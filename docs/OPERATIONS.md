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
| `db` (optional) | `postgres:17.10-alpine` | PostgreSQL when `COMPOSE_PROFILES=postgres` | `estimator_pgdata` |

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

### Metrics (optional: Prometheus, Grafana)

`GET /api/metrics` answers the Prometheus text format, for trends and alerting next to the
uptime monitor. It is protected like the deep report's details: the `HEALTH_TOKEN` (header
`X-Health-Token`, or `Authorization: Bearer <HEALTH_TOKEN>`), a signed-in admin, or a call
from the server itself; anyone else gets 403. Nothing on it names a project, user or file.

| Metric | What |
|---|---|
| `estimator_http_requests_total{method,code}` | requests answered by this process since it started, by status class (`2xx` ... `5xx`); alert on `rate(...{code="5xx"}[5m])` |
| `estimator_http_request_duration_seconds` | histogram of `/api` answer times |
| `estimator_jobs{state}`, `estimator_job_oldest_queued_seconds`, `estimator_job_longest_running_seconds`, `estimator_job_workers` | the analysis queue now |
| `estimator_jobs_finished_24h{status}`, `estimator_job_duration_24h_seconds{quantile}` | analyses finished in the last 24 h (`done` / `error`) and their run time (median, 90th percentile, longest) |
| `estimator_health_status`, `estimator_health_check_status{check}` | 0 ok, 1 warn, 2 fail, as the deep health check |
| `estimator_disk_free_bytes`, `estimator_backup_age_seconds`, `estimator_backups`, `estimator_database_latency_seconds` | from the health checks |
| `estimator_ai_available`, `estimator_ai_calls_today`, `estimator_ai_daily_cap` | AI assists |
| `estimator_projects`, `estimator_accounts{role,active}`, `estimator_build_info{version}`, `estimator_uptime_seconds` | the install |
| `estimator_metrics_errors` | sources that failed on this scrape (their metrics are left out; see the log) |

Prometheus scrape job (every 30-60 s is plenty; each scrape runs the health checks):

```yaml
- job_name: estimator
  scheme: https
  metrics_path: /api/metrics
  authorization: {credentials: "<HEALTH_TOKEN>"}
  static_configs: [{targets: ["<DOMAIN>"]}]
```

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
`user_id`; job lines add `event` (`job_started`/`job_done`/`job_failed`/`job_stopped`), `job_id`,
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
deploy/ctl.sh compose logs --no-log-prefix app | jq -c 'select(.event=="job_done" or .event=="job_failed" or .event=="job_stopped") | [.ts,.job_kind,.duration_s,.event]'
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
(an admin, from the project's `…` menu on Projects; deletes their drawings and images), lower `BACKUP_KEEP` (off-site copies stay), delete
unused images, or grow the disk. For images use `docker image prune` (untagged leftovers
only; `upgrade` already removes its own) and `docker builder prune` (build cache; the next
build is slower). Not `docker image prune -a`: it also deletes `estimator:previous`, the
image `deploy/ctl.sh rollback` returns to. Docker
logs are capped (section 3).

### 4.3 HTTPS certificate not issued or not renewing

`deploy/ctl.sh logs caddy | grep -i -E 'error|acme|challenge'`. Usual causes: DNS does not
point at this server (`dig +short <DOMAIN>`), port 80 or 443 blocked (cloud firewall /
security group as well as `ufw`), or rate limits after many failed attempts (wait an hour).
Caddy retries on its own; certificates live in the `estimator_caddy_data` volume (never
delete it casually: re-issuing too often hits Let's Encrypt limits).

### 4.4 Backups (`backups` warn/fail, or the heartbeat monitor fires)

* `deploy/ctl.sh backups` shows the archives and `last-run.json` (`ok`, `offsite`, `error`);
  `deploy/ctl.sh offsite` lists the off-site copies. `offsite: empty` means the (SQLite) install
  has no projects yet, so the backup was not copied off-site (`deploy/ctl.sh backup` copies it
  anyway).
* `deploy/ctl.sh logs backup` shows the run. Re-run now: `deploy/ctl.sh backup`.
* **Off-site failed:** credentials expired/rotated, bucket policy, or network; fix the
  `RCLONE_CONFIG_OFFSITE_*` values in `deploy/.env.backup`, `deploy/ctl.sh up backup`,
  `deploy/ctl.sh backup`.
* **No recent backup** but no failure recorded: the backup container is not running
  (`deploy/ctl.sh status`); `deploy/ctl.sh up` starts it.
* **PostgreSQL:** `pg_dump` in the image is version 17 and dumps servers up to 17.
* **`not an age public key`** in the backup log: `BACKUP_AGE_RECIPIENTS` holds something else
  (often the private key, `AGE-SECRET-KEY-1...`, pasted by mistake: treat that key as exposed
  and make a new pair, section 11). **`age not found`**: an image older than this release;
  `deploy/ctl.sh upgrade`.
* **The report says `not encrypted`**: `BACKUP_AGE_RECIPIENTS` is empty (section 11).

### 4.5 Analysis queue (`jobs` warn)

* *Waited N min for a free worker*: all `WORKERS` are busy (on 4 vCPU a large high-resolution
  set reads at about a minute per page, ~20–25 min for an 18-page set; section 9). Wait, or
  raise `WORKERS` if the server has spare CPU and RAM: a large set needs up to ~4 GB of the
  app's memory while it is analysed, and on 4 vCPU a second job at once does not finish the
  pair any sooner (section 9).
* *Running for N min*: a job is stuck or very slow. Check `deploy/ctl.sh logs app` for that
  `job_id`. Stop it with the **Stop** button on the project's analysis progress line (an
  estimator or admin; see 4.10, *Stopping an analysis*): only that job ends, the others carry
  on. A job still running after `JOB_TIMEOUT_MIN` (240 min) stops by itself. Restarting `app`
  also ends it, but fails every running analysis.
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
self-check). Rebuild: `deploy/ctl.sh up --build`. Outlined-text drawings ("Print to PDF" sets) need
OCR; normal CAD PDFs do not.

### 4.8 `ai` warn

* *API key was rejected*: the Anthropic key was revoked or mistyped; rotate it (section 6).
* *Daily AI call cap reached*: assists stop until 00:00 UTC; raise `LLM_MAX_CALLS_PER_DAY`
  if the spend is expected (docs/LLM.md has the per-project costs).

### 4.9 Other everyday problems

| Symptom | Cause / fix |
|---|---|
| Upload fails "File exceeds the 200 MB upload limit" | Raise `MAX_UPLOAD_MB` and `MAX_REQUEST_BODY` together. |
| "Upload limit reached: ... in the last 24 hours" | The account passed `UPLOADS_PER_USER_PER_DAY` (200 files) or `UPLOAD_MB_PER_USER_PER_DAY` (10,000 MB). Expected work: raise the limit in `deploy/.env`, `deploy/ctl.sh up`. Unexpected: check the Users page *Activity* and the project histories for who uploaded what. |
| "Too many requests from your account" (HTTP 429) | More than `API_READS_PER_MINUTE` (3000) or `API_WRITES_PER_MINUTE` (3000) requests in a minute from one account: a script, or a session someone else is using. It clears within the minute; if it keeps happening and nobody is running a script, reset that user's password (signs out every session). |
| "Choose a new password" right after signing in, with no temporary password | The password no longer meets the password rules (12+ characters, not a common password; `DEPLOYMENT.md` › How sign-in works); the person chooses a new one and carries on. |
| A user is locked out ("Too many failed sign-ins") | Wait `LOGIN_LOCKOUT_MINUTES` (15) or an admin resets the password (Users page); no admin left: `deploy/ctl.sh reset-password <email>`. |
| "Request blocked: it didn't come from this site" | The site is opened under a host name other than `DOMAIN` (`PUBLIC_ORIGIN` is `https://$DOMAIN`). Use the configured name (or add the other name to `DOMAIN`'s certificate and `ALLOWED_HOSTS`). Another site's page calling the API is refused on purpose: `CORS_ORIGINS` stays empty unless you integrate a trusted internal site. |
| Blank page or missing styles; the browser console says "Refused to … because it violates the Content Security Policy" | A proxy, CDN or "optimiser" in front of the app injected a script or rewrote the page, or a second `Content-Security-Policy` is added in front. Remove the injection (the app needs nothing from other sites). To confirm, set `CONTENT_SECURITY_POLICY=off` in `deploy/.env`, `deploy/ctl.sh up`, retest, then remove it again. The policy itself: [`DEPLOYMENT.md`](DEPLOYMENT.md) › Browser security headers. |
| DWG upload refused ("DWG files can’t be read here yet") | The built-in converter is missing: only on an install not built from the Dockerfile. Build it (`tools/dwg2dxf/build.sh`) or ask for DXF or PDF ([`ADMIN_GUIDE.md`](ADMIN_GUIDE.md) › DWG files). |
| "This DWG was saved by AutoCAD R13 or older" | The built-in converter reads R14 (1997) and later; the upload is refused. | Ask for the drawing saved again as DWG 2000 or later, DXF or PDF (or install the ODA File Converter, which reads older files: ADMIN_GUIDE.md › DWG files). |
| "The DWG file could not be converted" | A damaged DWG, or one the converter cannot read (the log says why: `DWG conversion with … failed`). Ask for a DXF or PDF of it. `deploy/ctl.sh compose exec app python -m app.pipeline.dwg_convert --self-check` checks the converter itself. |
| Everything slow while a big set is analysed | Expected on small servers: OCR uses the CPU. Raise `APP_CPUS` / the server size, or keep `WORKERS` low so estimators' requests stay responsive. |

### 4.10 A drawing crashes, hangs or floods the reader

Every read of an uploaded file runs in a child process with these limits (environment
variables, `backend/app/config.py`):

| Setting | Default | What happens past it |
|---|---|---|
| `UPLOAD_CHECK_TIMEOUT_S` / `UPLOAD_CHECK_MEMORY_MB` | 60 s / 2048 MB | The upload is refused (422 "Couldn’t read this PDF (it took longer than 60 seconds)…"). |
| `PAGE_TIMEOUT_S` | 300 s | Reading and drawing one sheet: the sheet is shown blank with a warning ("This sheet couldn’t be read (…)"), the reader restarts for the next sheet. |
| `OCR_PAGE_TIMEOUT_S` | 1800 s | OCR / scan tracing of one sheet: the sheet keeps its linework with a warning that its drawn text (or the scan) could not be read. Measured on the client's 18-sheet set (4 CPUs, 2 workers, as in production): 25–377 s per sheet, 1,076 s in all; the limit leaves about 5× for a slower server or two analyses at once. |
| `READER_MEMORY_MB` | 6144 MB | Resident memory of each reader process (the job's reader and every page-reading worker), checked 4× a second: same outcome as a time-out, "it needed more than 4,608 MB of memory". In a container the limit used is at most 3/4 of the container's memory limit (cgroup `memory.max`): 4,608 MB with `APP_MEMORY=6g`, so one runaway reader is stopped before it fills the container. Measured peaks per reader: ~1.9 GB on the client's 18-sheet vector set, ~3.1 GB tracing the client's scanned set. |
| `READER_ADDRESS_SPACE_MB` | 24576 MB | Linux `RLIMIT_AS` of every reader: a single absurd allocation fails at once. Keep it well above `READER_MEMORY_MB` (onnxruntime maps ~2.5× the memory it uses). |
| `EXPORT_PDF_TIMEOUT_S` | 600 s | The marked-up PDF export (it copies and marks up the uploaded drawings): the export is refused (422 "The marked-up PDF couldn’t be made (…)"); Excel and CSV exports still work. Same memory limit as a reader. Each export gets a fresh process, started ahead of it with its modules loaded (`EXPORT_PDF_PRESTART`, on by default: one idle process of about 150 MB; off, each PDF export waits 1–2 s for its process). |
| `MAX_FAILED_PAGES` | 5 | Failed sheets (as above) in one file at which the whole analysis stops ("5 sheets of this drawing set couldn’t be read…"). A file whose every sheet fails stops at once. |
| `JOB_TIMEOUT_MIN` | 240 | A whole analysis job: it stops with "The analysis took longer than the 4 hours limit…". 0 = no limit. |

A DWG upload is converted to DXF by a separate program (`estimator-dwg2dxf`, or the converter
`DWG_CONVERTER` names) under the same rules: 5 minutes, `READER_MEMORY_MB` of resident memory
(when `READER_MEMORY_MB` is set, the built-in .NET converter also stops itself at 3/4 of it with
"out of memory"; with 0 it gets no GC heap limit), `RLIMIT_AS`,
no core dumps, a 4 GB file cap, the Stop button, and an environment without the server's
secrets (API key, database URL). Measured in the image (arm64): AutoCAD's 1 MB sample DWGs in
under 1 s and 70 MB; a 15 MB DWG with 320,000 entities in 9 s and about 1 GB. Memory grows
with the drawing, so a DWG of several hundred MB stops at the limit with "it needed more than
… MB of memory" (ask for a PDF or a DXF of the sheets that matter).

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
  more parallel jobs (`WORKERS`, `APP_MEMORY`). A 4 vCPU / 8 GB server (with swap) handles a
  team of estimators with one large set and smaller ones analysed at a time; teams that
  routinely analyse several large sets at once want 8 vCPU / 16 GB. Measured numbers and the
  recommended settings per size: section 9.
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

All secrets live in `deploy/.env` (mode 600, never in git), the off-site bucket keys and the
backup heartbeat in `deploy/.env.backup`. After editing, apply with `deploy/ctl.sh up`. It
starts the image as built (no rebuild) and recreates the containers whose settings changed:
any edit to `deploy/.env` recreates the **app** (every value is passed to it), which fails
analyses that are running, so `up` first asks (or stops, when not run from a terminal) while
analyses run; `--force` skips the question. An edit to `deploy/.env.backup` alone recreates
only the backup service; `deploy/ctl.sh up backup` applies backup settings (`BACKUP_TIME`,
`BACKUP_INTERVAL_HOURS`, `BACKUP_KEEP`, `BACKUP_AGE_RECIPIENTS`, `RCLONE_REMOTE`,
`OFFSITE_KEEP_DAYS`) to the backup service without restarting
the app; `BACKUP_MAX_AGE_HOURS` is read by the app's health check, so it needs a full `up`.

| Secret | Rotate how | Effect |
|---|---|---|
| `ANTHROPIC_API_KEY` | Create a new key in the Anthropic console, replace it, `deploy/ctl.sh up`, then revoke the old key. | AI assists continue with the new key; cached AI answers stay valid. |
| `HEALTH_TOKEN` | `openssl rand -hex 24`, replace, `deploy/ctl.sh up`, update the uptime monitor's header. | Old token stops unlocking details immediately. |
| `RCLONE_CONFIG_OFFSITE_*` (bucket keys, `deploy/.env.backup`) | Create the new key, replace, `deploy/ctl.sh up backup && deploy/ctl.sh backup`, check `offsite: ok`, delete the old key. | — |
| Backup encryption key (`BACKUP_AGE_RECIPIENTS`; the private key is held by the client) | Section 11 › Rotating the key. | New backups use the new key; keep the old private key until the last backup made with it has expired. |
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
| Monthly | `deploy/ctl.sh releases`, and `deploy/ctl.sh upgrade` when there is a new release (it removes the app's old untagged images itself); `docker system df` to see what Docker uses. Don't run `docker image prune -a` (it deletes `estimator:previous`, which `rollback` needs; see 4.2). Developers: `scripts/ci_local.sh audit` (also in CI on every pull request) lists known vulnerabilities in the Python and web-app dependencies; anything high or critical in what ships fails the check and gets upgraded before the next release. |
| Quarterly | Test a restore from the off-site copy on a scratch machine (deploy/README.md), with the backup key from the client's password manager; at least `deploy/ctl.sh verify <newest archive> --identity <key file>`, which proves the key still opens the backups. Review user accounts (deactivate leavers). |

## 8. Upgrades and database migrations

`deploy/ctl.sh upgrade [<tag>]` (procedure in [`deploy/README.md`](../deploy/README.md) ›
Upgrade; `deploy/ctl.sh releases` lists the tags) backs up first, then starts the new image. The new app migrates the database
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
  `deploy/ctl.sh rollback` (previous image, and the code it was built from) and report the
  error with the log lines. If the
  log shows the migration completed but the new version still fails, the database is at the
  new revision: `deploy/ctl.sh rollback` migrates it back to the previous version's revision
  with the newer image (`python -m app.db downgrade --to <rev>`; the data is kept) before it
  starts the previous version. Only if that fails does it print the command that restores the
  backup the upgrade took (what was done since the upgrade is then lost).
* **"The database was upgraded by a newer Estimator (revision X; this version knows up to
  Y)"** in the log of a version that does not start: an older image was started on a
  database a newer one migrated (by hand, or a rollback whose migration back failed).
  Install the newer version again and run `deploy/ctl.sh rollback`, or restore the backup
  taken before the upgrade.
* **Start-up waits on "database is locked" / takes long.** Another process holds the
  migration lock (a second `app` container, or a `python -m app.db upgrade` someone
  started). It waits up to 10 minutes; check `deploy/ctl.sh status` for duplicates.
* **Restoring an older backup** into a newer version is fine: the database is migrated
  forward at the next start.

## 9. Capacity and sizing (measured)

Measured on 25–26 October 2026 with the production compose file and the documented defaults
(`APP_CPUS=4`, `APP_MEMORY=6g`, `WORKERS=2`, `OCR_WORKERS=2`; Caddy 1 CPU / 256 MB, backup
1 CPU / 1 GB), behind Caddy over HTTPS, AI off. While the analyses ran, three simulated
estimators each signed in and looped every 1–3 s over: their account, the project list, a
project's sheets, one sheet, its image and thumbnail, the takeoff, and every third loop the
Excel and CSV exports (a fresh sign-in every tenth loop); a monitor called both health
endpoints every 10 s. Memory is the container's peak from `docker stats`; the cgroup's own
peak (which also counts reclaimable file cache) is 0.3–0.9 GB higher.

These runs predate the reader processes (section 1, 4.10): the drawings were still read
inside the API process. Reading in separate processes moves the page geometry out of the API
process (~0.6 GB instead of ~2 GB while it analyses) but each reader has its own memory, so
the container totals stay of the same order (4.10 measured ~2.5–3.5 GB for one job on the
client's vector set). The settings below stand; repeat this test on the first production
server.

| Analyses at once | Job time | App memory peak | API p50 / p95 / max during (idle) | Errors |
|---|---|---|---|---|
| 2 synthetic outlined-text sets (3 + 2 sheets) | 111 s, 54 s | 2.3 GB | 17 / 175 / 723 ms (10 / 129 ms) | 0 |
| client set (18 pages, 34 MB, high-res) + synthetic raster set (4 sheets) | 22 min, 9 min | 4.4 GB | 28 / 255 / 3,946 ms (20 / 166 ms) | 0 |
| client set alone (two runs) | 20 min, 24 min | 4.1–4.2 GB | 31–40 / 284–311 / ~3,000 ms (18–20 / 126–210 ms) | 0 |
| client set twice at once | 44 min each | **6.0 GB = the limit** (hit 218 times, ~200 MB swapped) | 46 / 380 / 7,282 ms (21 / 201 ms) | 0 |

* **Memory is what limits `WORKERS`.** One large high-resolution set takes the app to about
  4 GB; two at once reached the 6 GB limit and only got through because the test machine
  had swap (Docker lets a container swap as much again as its limit when the host has swap).
  On a server without swap that run is an out-of-memory kill of the app, which fails both
  analyses. Idle, the app uses ~0.2 GB; Caddy peaked at 30 MB, the backup container at a few
  MB between runs.
* **CPU is what limits speed.** The app sat at 3.5–3.7 of its 4 CPUs throughout. Two large
  sets at once took 44 min for the pair, no faster than one after the other (20–24 min each):
  on 4 vCPU a second worker only lets small jobs through while a big one runs (no 20-minute
  wait behind it). `OCR_WORKERS=2` is what the app picks by itself for 4 CPUs (2 onnxruntime
  threads each); more reading processes cannot go faster on 4 CPUs and cost memory.
* **The site stays usable.** No request failed in any run; the median stayed under 50 ms and
  95 % of requests under 400 ms even with two large sets; under 1 % took over a second (the
  Excel export and the project list are the slowest, up to a few seconds at the worst moment).
  The health endpoints never failed.
* **Test conditions.** Docker Desktop on Apple silicon (arm64 image), so absolute times will
  differ on an x86 server; the host was shared with other heavy jobs (load average 20–90), so
  the job times are on the pessimistic side, while the memory figures do not depend on it. The
  container limits above were applied; the host itself could not be shrunk to 4 vCPU / 8 GB
  (Docker Desktop's VM size is global and had swap).

**Recommended settings**

| Server | `APP_CPUS` | `APP_MEMORY` | `WORKERS` | `OCR_WORKERS` | Notes |
|---|---|---|---|---|---|
| 4 vCPU / 8 GB (recommended minimum for large sets) | 4 | 6g | 2 | 2 (or empty) | **Needs swap** (bootstrap adds 4 GB on servers with 8 GB or less). Without swap, or when two large high-resolution sets are often uploaded at the same moment, use `WORKERS=1`: the pair finishes as fast, at the cost of small sets waiting behind a big one. Don't raise `APP_MEMORY` above 6g: the OS, Docker, Caddy and backups need the rest. |
| 2 vCPU / 4 GB (minimum) | 2 | 3g | 1 | 1 (or empty) | Not measured. Small and medium sets only; one large set needs ~4 GB and would swap heavily. Bootstrap adds 4 GB swap. |
| 8 vCPU / 16 GB (several large sets a day) | 8 | 12g | 2–3 | empty (= 4) | Not measured; extrapolated from the above (~4 GB per large set, roughly linear speed-up with CPUs). |

Watch `docker stats` (or `deploy/ctl.sh status` and the `OOMKilled` check in 4.1) for the
first weeks; if the app's memory goes above ~5 GB regularly, lower `WORKERS` or grow the
server.

## 10. Operations rehearsal (results)

Rehearsed on 26 October 2026 on a local Docker with stand-ins: `DOMAIN=estimator.localhost`
(Caddy issues it from its internal CA, no ACME; HTTP redirects to HTTPS), the off-site bucket
replaced by an rclone WebDAV server on the same machine (`RCLONE_CONFIG_OFFSITE_TYPE=webdav`),
AI off. Times are wall-clock with the image already built unless stated.

| Step | Command | Time | Site down | Result |
|---|---|---|---|---|
| Install (manual route) | `cp deploy/env.example deploy/.env`, edit, `deploy/ctl.sh up` | 94 s incl. build (warm cache) | — | Admin created from `ADMIN_EMAIL`/`ADMIN_PASSWORD`; status all ok. |
| Bootstrap script | `deploy/bootstrap.sh` with apt, ufw, systemd, DNS and Docker stubbed | seconds | — | Arguments checked, `deploy/.env` + `.env.backup` written mode 600, password shown once and removed, re-run keeps `.env`. |
| Status | `deploy/ctl.sh status` | 1 s | no | All 7 checks; backups "copied off-site" once configured. |
| Nightly backup | backup service at 02:30 UTC | 3 s (67 MB) | no | Ran on schedule. |
| Off-site set up | `RCLONE_REMOTE` + `.env.backup`, `deploy/ctl.sh up` | 117 s (rebuilt the image) | app restarted (not timed) | App **and** backup recreated: a running analysis would fail (see notes; now `deploy/ctl.sh up backup`). |
| Backup now | `deploy/ctl.sh backup` | 6 s (16 MB, 105 files) | no | Verified, copied off-site, `last-run.json` ok. |
| Lose the server | `deploy/ctl.sh compose down -v` | 2 s | — | All volumes gone; off-site copy kept. |
| Fresh install | new admin password in `deploy/.env`, `deploy/ctl.sh up` | 10 s | 12 s in all | New empty site. |
| List off-site archives | `deploy/ctl.sh compose run --rm --no-deps --entrypoint rclone backup lsl offsite:estimator` (now `deploy/ctl.sh offsite`) | 1 s | no | Names, sizes, dates. |
| Fetch | `deploy/ctl.sh fetch <archive>` | 2 s | no | Archive in the backups volume. |
| Restore | `deploy/ctl.sh restore <archive>`, type `RESTORE` | 16 s + typing | ~8 s (502) | Safety backup, verify, restore, restart. Projects, sheets, sheet images, takeoff lines, history and accounts identical to before; the old admin password works, the fresh install's admin is gone. |
| Upgrade | `deploy/ctl.sh upgrade` (to a new commit; it now installs a release tag) | 119 s (backup ~5 s, image build ~110 s) | ~5 s (502) | New revision running, old image kept as `previous`, data unchanged. |
| Roll back | `deploy/ctl.sh rollback` | 9 s | ~6 s (502) | Previous revision running again, data unchanged. |

Notes for whoever does this next:

* **Answering `restore` from a script** (`echo RESTORE | deploy/ctl.sh restore ...`) did not
  work in the rehearsal (a `docker compose run` inside it swallowed the piped answer and the
  command exited with status 1 and no message). Fixed: the containers `ctl.sh` starts no
  longer read its input, and a missing answer says "cancelled".
* **Which archive to fetch after losing a server:** in the rehearsal a fresh install backed
  itself up at its first start and `restore` took a safety backup first; both were copied
  off-site, so right after a recovery the newest off-site archives were small empty ones.
  Fixed: an empty install's backup is named `...-empty` and not copied off-site (except by
  `deploy/ctl.sh backup`), safety backups are named `...-pre-restore` / `...-pre-upgrade`,
  and `deploy/ctl.sh offsite` lists the remote with notes on each.
* **`deploy/ctl.sh up` rebuilt and restarted** in the rehearsal: every change to
  `deploy/.env` (off-site, backup or monitoring settings included) recreated the app
  container, failing running analyses, and `up` after a `git pull` deployed the new code
  without the backup `upgrade` takes. Fixed: `up` no longer rebuilds (`up --build` does),
  refuses when the checkout is not the commit the image was built from (pointing to
  `upgrade --no-checkout`), asks before restarting the app while analyses run, and
  `up backup` applies backup settings without touching the app (section 6).
* **A rollback lasted until the next `deploy/ctl.sh up` or `upgrade`**, which rebuilt the
  version rolled back from. Fixed: `rollback` puts the code back with the image when the
  upgrade recorded it, `up` keeps the rolled-back image, and `upgrade` refuses to install the
  rolled-back version again until it is given `--force` (another release is fine).
* **Every build re-installed the system and Python packages** in the rehearsal (about
  2 minutes, needing the Debian and PyPI mirrors), even when only documentation changed: the
  image's revision label was set at the top of the Dockerfile. Fixed: it is set last, so a new
  commit reuses the cached packages (a rebuild with only a new revision takes ~1 s; changed app
  code re-runs the OCR self-check and the steps after it). Changed `requirements*.txt` or a
  new base image still re-install.
* `DOMAIN=localhost` style test installs: use a name under `.localhost` (Caddy's internal CA,
  nothing leaves the machine); `bootstrap.sh` refuses single-label names, so use the manual
  route. Ports 80/443 are fixed in `docker-compose.prod.yml` (a different port needs an
  override file).

## 11. Backup encryption

Backups hold every drawing, every takeoff and every account (password hashes included), so they
are encrypted for a key the business holds. The backup service encrypts each archive with
[age](https://age-encryption.org) (BSD-3-Clause, in the Docker image) for the public keys in
`BACKUP_AGE_RECIPIENTS` before it is kept or copied off-site (`...tar.gz.age`). The server has
only the public key: it can write backups but cannot read them, and neither can anyone who gets
into the bucket. The private key (`AGE-SECRET-KEY-1...`) opens them and is needed for every
restore. Who holds it is the client's decision; the recommendation is the business owner or IT
lead, in the business's password manager **and** a second place (a sealed printout in the safe,
or a second person's password manager). Without it no encrypted backup can be restored, by
anyone.

**Turning it on**

```bash
# Best on the key holder's own computer (age for Windows / macOS / Linux: age-encryption.org):
age-keygen -o estimator-backup-key.txt          # prints "Public key: age1..."
# or on the server, then move the file off it:
deploy/ctl.sh backup-key new estimator-backup-key.txt
```

Put the public key in `deploy/.env` (`BACKUP_AGE_RECIPIENTS=age1...`), run
`deploy/ctl.sh up backup` and `deploy/ctl.sh backup`; `deploy/ctl.sh backups` shows a
`.tar.gz.age` archive and the health report says *encrypted*. Store the private key in its two
places, delete it from the server (`shred -u estimator-backup-key.txt`) and check it once:
`deploy/ctl.sh verify <newest archive> --identity <key file>` (bring the key, run it, delete it
again). Archives made before encryption was turned on stay unencrypted until `BACKUP_KEEP` and
`OFFSITE_KEEP_DAYS` remove them; delete them by hand to be rid of them sooner
(`deploy/ctl.sh offsite` marks them *NOT encrypted*).

**Two keys.** `BACKUP_AGE_RECIPIENTS` takes several public keys (space separated): each archive
can then be opened by any one of the private keys. Two keys held by two people remove the single
point of failure of one lost key.

**Checking.** `deploy/ctl.sh backup-key check <key file>` says whether a private key's public
key is in `BACKUP_AGE_RECIPIENTS` (it opens new backups); `deploy/ctl.sh verify <archive>
--identity <key file>` decrypts an archive into a private temporary folder, checks it as a
restore would and deletes the copy. Do the second quarterly (section 7).

**Rotating the key** (a key holder leaves, or yearly):

1. Make a new pair (as above) and store its private key in two places.
2. Replace the old public key in `BACKUP_AGE_RECIPIENTS` with the new one, `deploy/ctl.sh up
   backup`, `deploy/ctl.sh backup`, then `deploy/ctl.sh verify <that archive> --identity <new key>`.
3. Keep the **old** private key until every archive made with it is gone: `BACKUP_KEEP` runs on
   the server (14 nights by default) and `OFFSITE_KEEP_DAYS` (30) off-site, longer with bucket
   versioning or object lock. Then destroy it.

**A private key is exposed** (pasted into `deploy/.env`, a chat or a ticket): rotate at once as
above, then delete the archives made for the old key on the server and off-site once a backup
with the new key exists: whoever has the old key can read those.

**A private key is lost:** the archives made only for it can no longer be restored. The live
data is not affected: make a new pair at once and take a backup (`deploy/ctl.sh backup`), so
there is a restorable backup again.

**What is not covered:** the live data on the server's disk (the `estimator_data` volume) is not
encrypted by the app; use the host's disk encryption (most cloud providers encrypt volumes by
default). During each run the plain archive exists next to the encrypted one, readable by the
backup service's user only, for as long as it takes to write and check it, and is then deleted.
Archive names, sizes and `last-run.json` are not secret.

## 12. Recovery objectives (RPO and RTO)

**Recovery point (RPO): how much work can be lost.** Backups run nightly at `BACKUP_TIME`, and
the off-site copy is made straight after each one, so up to **24 hours** of work (everything
entered or uploaded since the last backup) can be lost, whether the data is damaged or the whole
server is lost. A failed backup or off-site copy raises an alert (section 4.4), so the window
does not silently grow.

**More frequent backups.** `BACKUP_INTERVAL_HOURS` (1, 2, 3, 4, 6, 8 or 12) runs the backup that
often, counted from `BACKUP_TIME` (for example every 4 hours: 02:30, 06:30 ... 22:30), which
makes the RPO that many hours; set `BACKUP_MAX_AGE_HOURS` to a little over the interval so the
alert matches. Each run is a full archive (about 0.8 x the data; drawings and sheet images are
already compressed), so storage grows with the number of runs kept:

| Interval | RPO | Archives per day | Local disk (`BACKUP_KEEP`) | Off-site (`OFFSITE_KEEP_DAYS`) |
|---|---|---|---|---|
| 24 h (default) | 24 h | 1 | 14 archives = 14 nights | 30 days = 30 archives |
| 4 h | 4 h | 6 | e.g. 18 = 3 days | e.g. 14 days = 84 archives |
| 1 h | 1 h | 24 | e.g. 24 = 1 day | e.g. 7 days = 168 archives |

For an install of 50 projects (about 7.5 GB at ~150 MB per project, section 5, so ~6 GB per
archive) hourly backups mean ~145 GB a day to the bucket; every 4 hours ~36 GB a day. Hourly
backups suit a small install; for a large one every 4-6 hours is the practical floor until
incremental backups exist ([`BACKLOG.md`](BACKLOG.md)). Each run also takes about a minute per GB
of the backup service's one CPU (below), during which the server is busier.

**Measured times** (27 October 2026, Docker Desktop on an arm64 Mac, the backup container's
production limits of 1 CPU and 1 GB, synthetic data that is 70 % incompressible like drawings
and sheet images; other work was running on the machine, so treat them as upper bounds, and
re-measure on the target host):

| Data | Backup, verified (plain) | Backup, verified and encrypted | Archive | Verify with the key | Restore with the key |
|---|---:|---:|---:|---:|---:|
| 1.0 GB | 44 s | 48 s | 0.8 GB | 11 s | 19 s |
| 3.9 GB | 133-155 s | 226 s | 3.1 GB | 72 s | 174 s |
| 67 MB (rehearsal, section 10) | 3 s | | | | 16 s for `ctl.sh restore` (site down ~8 s) |

So, per GB of data: about **1 minute to back up** (encryption adds ~5-25 %), up to **20 s to check
an archive with the key** and up to **45 s to restore**.

**Recovery time (RTO): how long until people work again.**

| What happened | Steps | Time for ~7.5 GB of data |
|---|---|---|
| Data damaged or deleted, server fine | `deploy/ctl.sh restore <archive> --identity <key>`: checks the key and archive (~20 s/GB), safety backup of the current data (~1 min/GB), restore (~45 s/GB), app restart | ~15-20 min, the site down for the last ~6 min |
| Server lost | New server and `deploy/bootstrap.sh` (image built from scratch, ~10 min, not measured on the target host), DNS pointed at it, `deploy/ctl.sh fetch` (~6 GB: ~8 min at 100 Mbit/s), `restore` with the key (~6 min; the safety backup of the empty install takes seconds) | ~30-45 min of machine time, plus provisioning the server and reaching the key holder |

The time people need to notice, decide and reach the server and the key holder usually exceeds
all of the above. **Proposed objectives for the client to agree** (the agreement itself is the
client's decision, together with who holds the backup key and who restores out of hours:
[`REMAINING_WORK.md`](REMAINING_WORK.md) › Needs the client #12):

* **RPO 24 hours** with nightly backups (or 4 hours with `BACKUP_INTERVAL_HOURS=4`, at the
  storage cost above);
* **RTO 1 business hour** to restore on a working server, **4 business hours** after losing the
  server.

Once agreed, write the figures here, set `BACKUP_INTERVAL_HOURS`, `BACKUP_KEEP`,
`OFFSITE_KEEP_DAYS` and `BACKUP_MAX_AGE_HOURS` to match, and repeat the measurements on the
target host during the quarterly restore test.
