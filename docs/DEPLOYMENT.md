# Deploying Estimator

How to run Estimator for a team: user accounts, HTTPS, backups and (optionally) PostgreSQL.
For a single estimator on their own machine none of this is needed: `make dev` or
`docker compose up` answer only on `localhost` and need no sign-in.

**For a server, use the production kit:** [`deploy/README.md`](../deploy/README.md) installs
Estimator on a fresh Ubuntu VPS with one command (`deploy/bootstrap.sh`): the app, Caddy with
automatic HTTPS, nightly verified backups with an optional off-site copy, health checks,
JSON logs and restart policies, all from `docker-compose.prod.yml`. It applies the checklist
below for you. Running it day to day (monitoring, alerts, logs, scaling, key rotation):
[`OPERATIONS.md`](OPERATIONS.md). This page explains the pieces underneath: accounts,
PostgreSQL and the backup tool.

## 1. Checklist

1. **Host name and HTTPS.** Put the app behind an HTTPS reverse proxy (Caddy, nginx, a cloud
   load balancer) and set `ALLOWED_HOSTS=takeoff.example.com` (every name the app is reached
   by) and `PUBLIC_ORIGIN=https://takeoff.example.com` (the address people open; changes are
   accepted only from pages on it). Leave `CORS_ORIGINS` empty. Uvicorn trusts the proxy's forwarded headers (`--proxy-headers`, already in the
   Docker image), so the app knows the request came over HTTPS and marks the session cookie
   `Secure`. Set the proxy body limit a little above `MAX_UPLOAD_MB` (nginx
   `client_max_body_size 201m`).
2. **Accounts.** Set `AUTH_REQUIRED=true`, start the app and create the first admin on the
   setup page — or set `ADMIN_EMAIL` / `ADMIN_PASSWORD` for a headless start (section 2).
3. **API explorer off**: `API_DOCS=0`.
4. **Backups** on a schedule, copied off the machine (section 4).
5. **Server size.** One large high-resolution drawing set needs ~4 GB of memory and about
   20–25 minutes on 4 vCPU while it is analysed; two at once fill the production kit's 6 GB
   app limit. 4 vCPU / 8 GB with swap and `WORKERS=2` suits a team analysing one large set
   at a time; without swap use `WORKERS=1`. Measured numbers and settings per server size:
   [`OPERATIONS.md`](OPERATIONS.md) › Capacity and sizing. Uploaded files are read in
   separate processes with time and memory limits (`PAGE_TIMEOUT_S`, `OCR_PAGE_TIMEOUT_S`,
   `READER_MEMORY_MB`, `JOB_TIMEOUT_MIN` and others; defaults suit the client's sets):
   [`OPERATIONS.md`](OPERATIONS.md) › 4.10.
6. **Only then open the port.** `docker-compose.yml` publishes `127.0.0.1:8000`; point the
   proxy at it on the same host, or change the binding once the proxy is in front.

A minimal `backend/.env` for a hosted install:

```ini
ALLOWED_HOSTS=takeoff.example.com
PUBLIC_ORIGIN=https://takeoff.example.com
AUTH_REQUIRED=true
API_DOCS=0
# Optional headless bootstrap (remove after the first start and change the password in the app):
# ADMIN_EMAIL=you@example.com
# ADMIN_PASSWORD=<a long password>
```

## 2. User accounts

Everyone signs in with their own email and password. There are three roles:

| Role | Can |
|---|---|
| **Admin** | Everything, plus managing users and deleting projects (Users page in the account menu: users and the install's activity). |
| **Estimator** | Create projects, add drawings, review and correct takeoffs, approve, export. Cannot delete a project (*"Only an admin can delete a project."*). |
| **View only** | Read and export only. Every change is refused by the server ("View-only accounts can't make changes."); the app shows a *View only* badge. |

**First admin.** While no account exists the app runs as before. With `AUTH_REQUIRED=true`
the app shows a *Set up Estimator* page instead, where the first admin is created (and
signed in). Without it, an admin can be created any time from **Set up sign-in** in the top
bar. For a headless deploy set `ADMIN_EMAIL` and `ADMIN_PASSWORD`: the account is created at
start-up when no account exists yet, and the variables are ignored afterwards.

**Activity (audit log).** Users page › *Activity*, for admins: accounts added or changed,
sign-ins and sign-outs, failed sign-ins to existing accounts (with address and browser) and
lockouts, and deleted projects (who, when, the project's name and client and what it held).
These events are install-wide: deleting a project removes its own change history but not
the record of its deletion. Attempts on unknown emails and attempts while an account is
locked are not in the activity (so password guessing cannot flood it): they appear only in
the server's request log (`POST /api/auth/login 401` or `429`, with the client address). The
server log also has an `Account locked …` warning each time an account is locked.

**Adding people.** Admin > account menu > **Manage users** > **Add user** (name, email,
role). The app shows a temporary password once; give it to the person. They choose their own
password at first sign-in. There is no email sending (no third-party services); share the
temporary password the way you share any credential.

**Forgotten password / locked out.** An admin uses **Reset password** on the Users page:
a new temporary password, the account is unlocked and signed out everywhere. If no admin can
sign in, use the command line on the server:

```bash
cd backend
.venv/bin/python -m app.auth.cli list
.venv/bin/python -m app.auth.cli reset-password you@example.com      # prints a temporary password
.venv/bin/python -m app.auth.cli create-admin ops@example.com "Ops"  # asks for a password
# Docker: docker compose exec estimator python -m app.auth.cli reset-password you@example.com
```

**Leaving the team.** **Deactivate** signs the person out everywhere and blocks sign-in; the
account is kept (never deleted) so their name stays on the history of their work, and it can
be reactivated.

### How sign-in works

- Passwords are hashed with Argon2id (`argon2-cffi`). The rules follow NIST SP 800-63B (length
  and a block list; no composition rules and no forced expiry): at least `PASSWORD_MIN_LENGTH`
  (12) characters; not on the bundled list of the 30,000 most common leaked passwords
  (`backend/app/auth/data/common_passwords.txt.gz`, from the zxcvbn project, MIT licence; checked
  offline, nothing is sent anywhere), also with numbers or symbols added and the usual letter
  swaps (`P@ssw0rd2024!`); not a keyboard or alphabet run or a repeated chunk (`qwertyuiopas`,
  `abcabcabcabc`); not the account's own email or name, the product's name or a word in
  `PASSWORD_BLOCKED_WORDS`. The rules apply to every new password (first-run setup, a password
  an admin sets, changing your own).
- **Existing accounts after the rules get stricter** (upgrading from 1.0.0, where the minimum
  was 8, or raising `PASSWORD_MIN_LENGTH`): nothing changes until the person signs in. If the
  password they sign in with breaks the rules, the app asks for a new one before anything else
  opens (the Users page shows *New password needed*). Accounts with a good password are not
  asked.
- Sessions are stored on the server (`auth_sessions` table, only a SHA-256 of the token). The
  browser holds a random token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` over HTTPS).
  A session lasts `SESSION_DAYS` (14) days from its last use (sliding), and never more than
  `SESSION_MAX_DAYS` (30) days after signing in, however often it is used (absolute): everyone
  signs in again at least once a month. Changing your password signs out your other sessions;
  an admin reset or deactivation signs out all of them.
- **Cross-site request forgery:** a state-changing request carrying a session must come from
  the app's own origin (`Origin`/`Referer` matching the `Host` the request was sent to,
  `PUBLIC_ORIGIN`, an entry in `CORS_ORIGINS`, or loopback-to-loopback for the Vite dev proxy).
  Together with the `SameSite=Lax` cookie this needs no token handling in the web app.
- **Other sites:** `CORS_ORIGINS` is empty by default, so no other web site can call the API
  with a user's session. `make dev` allows the Vite dev server (`http://localhost:5173`) for
  development only; a server that requires sign-in logs a warning if `CORS_ORIGINS` still
  lists a `localhost` address, and `*` is refused at start-up.
- **Password guessing:** after `LOGIN_MAX_FAILURES` (5) wrong passwords an account is locked
  for `LOGIN_LOCKOUT_MINUTES` (15); unknown emails behave the same so accounts can't be
  discovered. Each client address is also limited to 30 failed attempts per 15 minutes (per
  server process). Behind a proxy, run uvicorn with `--forwarded-allow-ips` set to the
  proxy's address so the real client address is used.
- Every API request except `/api/health` and the sign-in endpoints needs a session once an
  account exists; the web app's own files stay public so the sign-in page can load. When a
  session ends mid-work the app shows the sign-in page and returns to the same page after
  signing in.

### Settings

| Variable | Default | Purpose |
|---|---|---|
| `AUTH_REQUIRED` | empty (auto) | Empty: sign-in is required as soon as one account exists. `true`: also before the first account (shows first-run setup). `false`: requests without a session are let through even when accounts exist (local development only; viewers who sign in are still read-only). |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_NAME` | empty, empty, `Administrator` | Create the first admin at start-up when no account exists. Half the pair, or a pair the account rules reject, stops the server from starting (instead of leaving the first-run setup page open). |
| `DISPLAY_TIMEZONE` | `America/Chicago` | Time zone of the dates in exports, approval stamps and messages (IANA name, e.g. `America/Denver`, `UTC`). Stored times stay UTC. |
| `SESSION_DAYS` | `14` | Sessions end after this many days without use. |
| `SESSION_MAX_DAYS` | `30` | ...and at the latest this many days after signing in (absolute lifetime). `0` = no absolute limit. |
| `PASSWORD_MIN_LENGTH` | `12` | Shortest new password (8-128). Raising it asks people with a shorter password for a new one at their next sign-in. Generated temporary passwords are 16 characters, or this length when it is higher. |
| `PASSWORD_CHECK_COMMON` | `true` | Turn down passwords on the bundled common/leaked-password list. |
| `PASSWORD_BLOCKED_WORDS` | empty | Words a password may not be, alone or with numbers and symbols added (comma-separated): the company's name, its town. |
| `API_READS_PER_MINUTE`, `API_WRITES_PER_MINUTE` | `3000`, `3000` | Requests per minute per signed-in account and server process (`0` = no limit); 429 with `Retry-After` over it. Keep changes at 1000 or more: undoing a bulk edit sends one change per item (the web app waits and retries on 429, so a lower limit only slows it down). |
| `UPLOADS_PER_USER_PER_DAY`, `UPLOAD_MB_PER_USER_PER_DAY` | `200`, `10000` | Uploads per account in any 24 hours, counted from the upload history (`0` = no limit). |
| `SESSION_COOKIE_SECURE` | empty (auto) | Force the cookie's `Secure` flag on/off; auto = on for HTTPS requests. |
| `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES` | `5`, `15` | Account lockout after repeated failed sign-ins. |
| `PUBLIC_ORIGIN` | empty | The address people open the app at (`https://takeoff.example.com`, no path). Changes are accepted from pages on it, on the request's own host, or on a `CORS_ORIGINS` entry. The deploy kit sets it to `https://$DOMAIN`. |
| `CORS_ORIGINS` | empty | Other origins whose pages may call the API with the user's session (comma-separated `scheme://host[:port]`). Production: empty. |
| `CONTENT_SECURITY_POLICY` | empty (built-in) | Replace the browser security policy (below); `off` sends none — only to debug a proxy that sets its own. |

### Browser security headers

The app sends these on every response (`app/security_headers.py`); the deploy kit's Caddy adds
HSTS. Nothing is loaded from other sites, so the policy only allows the app's own origin:

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
  img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; object-src 'none';
  base-uri 'self'; form-action 'self'; frame-ancestors 'none'
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=() ... (all off)
Cross-Origin-Opener-Policy: same-origin
X-Content-Type-Options: nosniff · Referrer-Policy: strict-origin-when-cross-origin · X-Frame-Options: DENY
```

No inline or third-party scripts can run, and no other site can frame the app. Inline *styles*
are allowed: dialogs and menus add small style elements at run time, and the comparison
report preview carries its own stylesheet (the report keeps its own, stricter policy). The
interactive API docs (`/api/docs`, `API_DOCS=1`, off in production) get no policy because
Swagger UI loads from a CDN. If you put another proxy in front that sets its own
`Content-Security-Policy`, browsers apply both: keep it at least as permissive as the one above.

### The old shared password (`APP_PASSWORD`)

Installs protected by `APP_PASSWORD` (one shared password, browser prompt) keep working
unchanged **until the first account is created**: accounts supersede it. To switch, sign in
with the shared password, choose **Set up sign-in** in the top bar and create the admin
account; from then on everyone uses their own account and `APP_PASSWORD` is ignored (remove
it from the environment). Only someone who knows the shared password can create that first
admin.

## 3. PostgreSQL (optional)

SQLite (the default, `DATA_DIR/app.db`) is fine for a team on one server. To use PostgreSQL
instead:

```bash
backend/.venv/bin/pip install -r backend/requirements-postgres.txt   # psycopg 3 (the Docker image includes it)
DATABASE_URL=postgresql+psycopg://estimator:<password>@db-host:5432/estimator
```

The schema is created (and later migrated) at start-up, as for SQLite (section 6). Uploaded
files and sheet images still live in `DATA_DIR`,
so keep that on persistent storage too. The test-suite runs against PostgreSQL with an
opt-in plugin (it empties the database's `public` schema, so use a throwaway database):

```bash
docker run -d --name estimator-pg -e POSTGRES_USER=estimator -e POSTGRES_PASSWORD=pgtest \
    -e POSTGRES_DB=estimator -p 127.0.0.1:55432:5432 postgres:17-alpine
cd backend
TEST_POSTGRES_URL=postgresql+psycopg://estimator:pgtest@127.0.0.1:55432/estimator \
    .venv/bin/python -m pytest -p tests.postgres_plugin tests/test_migrations.py tests/test_api.py \
    tests/test_auth.py tests/test_orchestrator.py
```

CI runs `test_migrations.py`, `test_auth.py`, `test_history_admin.py`, `test_password_rules.py` and `test_quotas.py` this way against
PostgreSQL 17 (pull requests, the nightly run and `make ci`, which starts a throw-away PostgreSQL
container).

## 4. Backups

`backend/scripts/backup.py` writes one `.tar.gz` with the database and every file in
`DATA_DIR` (uploaded drawings, sheet images, analysis and AI caches). It is safe to run while
the server is up: SQLite is copied with its online backup API (a consistent snapshot even
mid-write) and checked with `PRAGMA integrity_check`; PostgreSQL is dumped with `pg_dump`
(install the client tools of the server's major version).

```bash
cd backend
.venv/bin/python scripts/backup.py backup --out /srv/backups --keep 14   # newest 14 kept
.venv/bin/python scripts/backup.py verify /srv/backups/estimator-backup-20261021-020000.tar.gz
```

`--label <word>` adds a word to the archive name (`...-pre-restore.tar.gz`); `--verify` checks
the archive before it takes its final name.

**Encryption.** With `BACKUP_AGE_RECIPIENTS` set (one or more [age](https://age-encryption.org)
public keys, `age1...`, separated by spaces or commas) the archive is encrypted with `age`
(BSD-3-Clause; installed in the Docker image) and written as `...tar.gz.age`; only the public
keys are on the server. `verify` and `restore` of an encrypted archive need the private key:
`--identity <key file>` (or `BACKUP_AGE_IDENTITY_FILE`). `age-keygen -o key.txt` makes a key
pair (`age-keygen -y key.txt` prints its public key); any one of the listed keys opens an
archive. Set `AGE_BIN` if `age` is not on `PATH`. Key handling and rotation:
[`OPERATIONS.md`](OPERATIONS.md) › Backup encryption.

```bash
BACKUP_AGE_RECIPIENTS=age1... .venv/bin/python scripts/backup.py backup --out /srv/backups --verify
.venv/bin/python scripts/backup.py verify  /srv/backups/<name>.tar.gz.age --identity ~/client-backup-key.txt
.venv/bin/python scripts/backup.py restore /srv/backups/<name>.tar.gz.age --identity ~/client-backup-key.txt
```

A SQLite install
with no projects and at most one account is written as `...-empty.tar.gz` (PostgreSQL
installs never are), so a fresh install's backup is never taken for the latest real one.

The production kit schedules this for you (the `backup` container: nightly at
`BACKUP_TIME` or every `BACKUP_INTERVAL_HOURS`, verified, encrypted when
`BACKUP_AGE_RECIPIENTS` is set, `BACKUP_KEEP` kept, copied off-site with rclone when
`RCLONE_REMOTE` is set, status in `last-run.json` for the health check; see
[`deploy/README.md`](../deploy/README.md) › Backups and restore). Without it, schedule it
yourself (cron, systemd timer) and copy the archives to another machine or bucket: a
backup on the same disk doesn't survive losing the disk. Example crontab line:

```cron
0 2 * * * cd /opt/estimator/backend && .venv/bin/python scripts/backup.py backup --out /srv/backups --keep 14
```

With Docker, mount a backup directory and run the script in the container:

```bash
docker compose exec estimator python scripts/backup.py backup --out /data/backups --keep 14
```

(Archives under `DATA_DIR` are skipped by later backups; still copy them off the host.)

### Restore

1. Stop the server.
2. Point `DATA_DIR` / `DATABASE_URL` at where the data should go (an empty directory, and
   for PostgreSQL an existing, empty database).
3. Restore and start the server:

```bash
cd backend
.venv/bin/python scripts/backup.py restore /srv/backups/estimator-backup-20261021-020000.tar.gz
# replacing an existing install's data instead (everything since the backup is lost):
.venv/bin/python scripts/backup.py restore <archive> --force
```

`restore` verifies the archive first (checksums, integrity; an encrypted one is decrypted
inside `DATA_DIR` first, after a free-space check, so a wrong key changes nothing) and refuses to overwrite
existing data without `--force`. Accounts and passwords are part of the database, so
everyone signs in as before (existing sessions from after the backup are gone).
Test a restore into a scratch directory now and then: `DATA_DIR=/tmp/restore-test
.venv/bin/python scripts/backup.py restore <archive>`.

## 5. Monitoring and logs

Everything is opt-in through the environment (the production compose file sets the first
two); details and alert responses in [`OPERATIONS.md`](OPERATIONS.md).

| Variable | Default | Purpose |
|---|---|---|
| `LOG_FORMAT` | `text` | `json`: one JSON object per log line (app, uvicorn, one line per request with `request_id`, `status`, `duration_ms`, `user_id`; job start/done/failed/stopped with timings). Responses carry `X-Request-ID`. |
| `LOG_LEVEL` | `INFO` | Root log level in JSON mode. |
| `LOG_REQUESTS` | auto | Request log lines: on in JSON mode, off in text mode; `1`/`0` forces it. |
| `BACKUP_DIR` | empty | Folder the health check watches for `estimator-backup-*.tar.gz` / `*.tar.gz.age` and `last-run.json`; the report says whether the newest is encrypted. |
| `BACKUP_MAX_AGE_HOURS` | `26` | Warn when the newest backup is older (fail at 3×). |
| `DISK_WARN_FREE_GB`, `DISK_FAIL_FREE_GB`, `DISK_WARN_FREE_PCT`, `DISK_FAIL_FREE_PCT` | `5`, `1`, `10`, `3` | Data-disk thresholds. |
| `QUEUE_WAIT_WARN_MINUTES`, `JOB_STUCK_MINUTES` | `15`, `120` | Analysis-queue warnings. |
| `HEALTH_TOKEN` | empty | Header `X-Health-Token` that unlocks the detailed `GET /api/health?deep=1` report for remote monitors. |
| `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_TRACES_SAMPLE_RATE` | empty, `production`, `0` | Error reporting to Sentry or a Sentry-compatible service (needs `sentry-sdk`: in the Docker image, `pip install -r backend/requirements-monitoring.txt` otherwise). |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | uvicorn: proxies whose `X-Forwarded-*` headers are trusted (the production compose file sets `*`, as only Caddy can reach the app). |

`GET /api/health` stays a cheap liveness check (Docker's health check uses it);
`GET /api/health?deep=1` checks the database, disk space, OCR models, the job queue, backup
age and off-site status, and the AI key/cap, and answers 503 when something fails, so any
external uptime monitor can alert on it.

## 6. Database migrations

The database schema is versioned with [Alembic](https://alembic.sqlalchemy.org) (MIT). The
revisions live in `backend/alembic/versions/`; the database records the one it is at in its
`alembic_version` table.

**Nothing to do on an upgrade.** The app applies pending revisions itself at start-up, before
it serves requests, on SQLite and PostgreSQL alike. A database already at the newest revision
costs one query. The work runs in a single transaction holding a lock (`BEGIN IMMEDIATE` on
SQLite, `pg_advisory_xact_lock` on PostgreSQL), so two processes starting together (the app
and a CLI command, or two containers by mistake) never migrate twice: the second waits, up
to 10 minutes, then finds the database up to date. If a revision fails, the transaction is
rolled back, the app doesn't start, and the log says why (see
[`OPERATIONS.md`](OPERATIONS.md) › Upgrades and database migrations).

**Going back.** Every revision has a `downgrade()`. `deploy/ctl.sh rollback` asks the previous
image for its newest revision and migrates the database back to it with the newer image
before it starts the previous one. A version started on a database newer than it knows stops
with one message that says so and how to recover (restore the pre-upgrade backup, or roll back
from the newer version), instead of Alembic's "Can't locate revision". Every new revision must
keep a working `downgrade()`: `tests/test_migrations.py` migrates down to the baseline and up again.

The same from the command line (with the app's `DATABASE_URL` / `backend/.env`):

```bash
cd backend
.venv/bin/python -m app.db current     # the database's revision and the newest one
.venv/bin/python -m app.db upgrade     # apply pending revisions (what start-up does)
.venv/bin/python -m app.db check       # exit 1 unless the database is up to date
.venv/bin/python -m app.db head        # the newest revision this code knows
.venv/bin/python -m app.db downgrade --to 0002   # back to an older release's revision (data kept)
# Docker: docker compose exec estimator python -m app.db current
# Production kit: deploy/ctl.sh compose exec app python -m app.db current
```

**Databases from before migrations existed** (created by versions that called
`create_all` and added late columns by hand) are adopted automatically on the first start of
this version: missing tables, columns and indexes are created, `audit_events.project_id` is
allowed to be empty so user administration is recorded in the history (SQLite rebuilds that
table, keeping every row), and the database is stamped with the baseline revision `0001`.
Nothing is dropped. `tests/test_migrations.py` checks this against the schemas three earlier
versions created (`tests/fixtures/legacy_schemas/`), on SQLite and on PostgreSQL.

**Rolling back.** A revision may change the database in a way the previous version doesn't
understand. To go back to an older version after an upgrade that applied a revision,
restore the backup taken before the upgrade (`deploy/ctl.sh upgrade` takes one first).
Downgrade functions exist for development, not for production use.

### Changing the schema (developers)

Every change to a model in `app/models*.py` or `app/auth/models.py` comes with a revision in
the same commit:

1. Bring a scratch database to the newest revision with the current code:
   `cd backend && export DATABASE_URL=sqlite:////tmp/estimator-migrate.db && .venv/bin/python -m app.db upgrade`
2. Change the model.
3. Generate the revision, numbered after the newest one (`.venv/bin/python -m app.db current`):
   `.venv/bin/alembic revision --autogenerate --rev-id 0002 -m "fittings: add install_height"`
4. Read and edit the generated file in `backend/alembic/versions/`:
   * autogenerate writes `op.batch_alter_table(...)` blocks: keep them. SQLite cannot alter
     or drop a column in place, and batch mode rebuilds the table there (copying all rows
     and indexes); on PostgreSQL it emits plain `ALTER TABLE`. A table with
     `sqlite_autoincrement` (`audit_events`) needs
     `batch_alter_table("audit_events", table_kwargs={"sqlite_autoincrement": True})`;
   * a new `NOT NULL` column on a table with rows needs a `server_default` (or add it
     nullable, fill it with `op.execute(...)`, then make it `NOT NULL`);
   * fill or convert existing data with SQL in the revision (`op.execute`), never by
     importing the ORM models: a revision must keep working after the models move on;
   * write a `downgrade()` where reasonable (for development; production restores a backup);
   * describe the change in the docstring, including anything slow (a table rebuild on a
     large table) that an operator should expect.
5. Apply it (`.venv/bin/python -m app.db upgrade`) and run the tests:
   `.venv/bin/pytest -o addopts="" -q tests/test_migrations.py`, and against PostgreSQL with
   the plugin (section 3). `test_fresh_database_is_migrated_to_exactly_the_models` fails when
   the migrated schema and the models differ, i.e. a model change without a revision or a
   revision that doesn't match the model.

Never edit a revision that has been released (installs already ran it); fix it with a new
one. Keep one line of history: two branches that each add a revision must be renumbered
onto each other before merging (the test checks there is a single head). The baseline
`0001` (the schema at the time Alembic was introduced) is never edited either.

## 7. DWG drawings

Nothing to configure: the Docker image builds Estimator's DWG converter, `estimator-dwg2dxf`
([`tools/dwg2dxf`](../tools/dwg2dxf/README.md), ACadSharp and .NET, both MIT), in a separate build
stage and installs it as `/usr/local/bin/estimator-dwg2dxf`; the build fails if it cannot convert a
test drawing both ways. That stage uses Microsoft's .NET SDK image (`mcr.microsoft.com/dotnet/sdk`,
pinned in the `Dockerfile`, never shipped) and the NuGet packages pinned with their hashes in
`tools/dwg2dxf/packages.lock.json` (from nuget.org), so the build machine needs to reach
`mcr.microsoft.com` and `api.nuget.org` the first time. The converter adds about 14 MB to the image
and needs no .NET install at run time. It is built for the platform the image is built for (x86-64
or arm64) without emulation.

Without Docker (a source install), build it once with `tools/dwg2dxf/build.sh` (a .NET 10 SDK or
Docker on the machine); the backend finds it in `tools/dwg2dxf/out/`. To use the ODA File
Converter or LibreDWG instead, see [`ADMIN_GUIDE.md`](ADMIN_GUIDE.md) › DWG files.
