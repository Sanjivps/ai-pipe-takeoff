# Production install (one server, HTTPS, nightly backups)

Everything needed to run Estimator for a team on a single Linux server:

| Piece | What it does |
|---|---|
| `docker-compose.prod.yml` | Three containers: **app** (the Estimator image: API, web app, analysis workers; reachable only from Caddy), **caddy** (HTTPS reverse proxy on ports 80/443 with automatic Let's Encrypt certificates, HSTS, compression, upload size limit) and **backup** (nightly backup, verification, retention, optional off-site copy). Optional **db** (PostgreSQL) profile. |
| `deploy/env.example` | Every setting, commented. Copied to `deploy/.env` (git-ignored, secrets). |
| `deploy/bootstrap.sh` | One command from a fresh Ubuntu server to a running HTTPS site. |
| `deploy/ctl.sh` | Day-to-day: `up`, `status`, `logs`, `backup`, `backups`, `offsite`, `fetch`, `verify`, `restore`, `backup-key`, `upgrade`, `releases`, `rollback`, `reset-password`, `down`, `compose` (`deploy/ctl.sh help` lists them with their options). |
| `deploy/caddy/Caddyfile` | The proxy configuration. |
| `deploy/backup/backup-loop.sh` | The backup schedule (runs inside the backup container). |

Day-2 operations (alerts, logs, scaling, rotating keys, common failures) are in
[`docs/OPERATIONS.md`](../docs/OPERATIONS.md); accounts, PostgreSQL and the backup tool
itself in [`docs/DEPLOYMENT.md`](../docs/DEPLOYMENT.md).

## Server

* **Ubuntu 22.04 or 24.04** (any Linux with Docker Engine 24+ and Compose v2.20+ works with
  the manual route).
* **4 vCPU, 8 GB RAM, 80 GB SSD** recommended for a team analysing 10–20 sheet sets. The
  minimum is 2 vCPU / 4 GB (analysis of large outlined-text sets is slower). The bootstrap
  adds a 4 GB swap file on servers with 8 GB RAM or less that have no swap yet (`--no-swap`
  skips it; on a container server, or one whose file system refuses a swap file, it goes on
  without and says so: then use `WORKERS=1`): two large sets analysed at once can use more
  than 6 GB (docs/OPERATIONS.md §9). Drawings, sheet images and backups grow by roughly
  50–150 MB per project.
* A **host name** (for example `takeoff.yourcompany.com`) with a DNS **A** (and AAAA, if the
  server has IPv6) record pointing at the server, and **ports 80 and 443** open to the internet
  (Let's Encrypt validates over them; port 80 then only redirects to HTTPS).
* Optional: an S3-compatible bucket for off-site backups (AWS S3, Backblaze B2, Wasabi,
  Cloudflare R2, MinIO), an uptime monitor, a Sentry/GlitchTip project.

## Install in about 10 minutes

1. **DNS.** Create the A record for your host name → the server's public IP. Check with
   `dig +short takeoff.yourcompany.com`.
2. **Code on the server.** The repository is private: clone it with a read-only deploy key,
   or copy a release archive.

   ```bash
   sudo mkdir -p /opt/estimator && sudo chown "$USER" /opt/estimator
   git clone git@github.com:<org>/estimator.git /opt/estimator      # or: scp/rsync a release
   cd /opt/estimator
   git checkout "$(git tag -l 'v[0-9]*' --sort=-v:refname | grep -v -- - | head -n 1)"  # latest release
   ```
3. **Bootstrap** (installs Docker, a firewall allowing only SSH/80/443, automatic security
   updates, swap on small servers; writes `deploy/.env`; builds and starts everything):

   ```bash
   sudo deploy/bootstrap.sh --domain takeoff.yourcompany.com \
        --email ops@yourcompany.com --admin you@yourcompany.com --admin-name "Your Name"
   ```

   The first build takes 3–6 minutes, plus a minute or two to download the .NET SDK image that
   builds the DWG converter (later builds reuse it). At the end it prints the admin sign-in **once** (the
   password is then removed from `deploy/.env`) and the health-check token. `--admin` must be
   a full e-mail address (`you@company.com`); if the app rejects the admin (a bad address or a
   weak password in the manual route) it refuses to start rather than open a public
   first-run setup page, and bootstrap stops with the password still in `deploy/.env`
   (`deploy/ctl.sh logs app` says why).
4. **Sign in** at `https://takeoff.yourcompany.com`, change the password (account menu), and
   add the team under *Manage users* (admin, estimator or view-only).
5. **Off-site backups** (strongly recommended: a backup on the same disk does not survive
   losing the server). `RCLONE_REMOTE` goes in `deploy/.env`; the bucket's keys go in
   `deploy/.env.backup` (from `deploy/env.backup.example`; bootstrap creates it, `chmod 600`),
   which only the backup service loads, so the internet-facing app never holds them:

   ```ini
   # deploy/.env
   RCLONE_REMOTE=offsite:your-bucket/estimator
   # deploy/.env.backup
   RCLONE_CONFIG_OFFSITE_TYPE=s3
   RCLONE_CONFIG_OFFSITE_PROVIDER=AWS            # Backblaze: B2 type, or S3 provider "Other" + endpoint
   RCLONE_CONFIG_OFFSITE_ACCESS_KEY_ID=...
   RCLONE_CONFIG_OFFSITE_SECRET_ACCESS_KEY=...
   RCLONE_CONFIG_OFFSITE_REGION=us-east-1
   # RCLONE_CONFIG_OFFSITE_ENDPOINT=https://<account>.r2.cloudflarestorage.com   # R2 / MinIO / Wasabi
   ```

   then `deploy/ctl.sh up backup` (applies them to the backup service only) and
   `deploy/ctl.sh backup` to test it (`deploy/ctl.sh status`
   then shows "copied off-site"). Use a key that can only write to that bucket; bucket
   versioning or object lock protects against a compromised server deleting backups.
   **Encrypt the backups** with a key the business keeps (strongly recommended: the archives
   hold every drawing and account). Make a key pair, keep the private half off the server,
   put the public half in `deploy/.env`:

   ```bash
   deploy/ctl.sh backup-key new client-backup-key.txt   # prints "Public key: age1..."
   # store client-backup-key.txt in the business's password manager or safe (two places),
   # then remove it from the server: shred -u client-backup-key.txt
   echo 'BACKUP_AGE_RECIPIENTS=age1...' >> deploy/.env   # the printed public key
   deploy/ctl.sh up backup && deploy/ctl.sh backup       # the new archive ends in .tar.gz.age
   ```

   From then on every archive (on the server and off-site) is encrypted; restoring one needs
   the private key (`--identity`). Details, rotation and a lost key:
   [`docs/OPERATIONS.md`](../docs/OPERATIONS.md) › Backup encryption.
6. **Uptime monitor.** Point any external monitor (Uptime Kuma, UptimeRobot, Better Stack,
   Pingdom ...) at `https://takeoff.yourcompany.com/api/health?deep=1`, every 1–5 minutes,
   alerting on any status other than 200 (GET or HEAD both work). Optionally add a heartbeat
   check for the backups (`BACKUP_HEARTBEAT_URL` in `deploy/.env.backup`, e.g. a
   Healthchecks.io check with a 1-day period and 2-hour grace).
   See [`docs/OPERATIONS.md`](../docs/OPERATIONS.md) › Monitoring.

`deploy/ctl.sh status` shows the containers and every health check:

```
overall: OK  (version 1.0.0, up 0.4 h)
  database  ok    sqlite answered in 0.9 ms
  disk      ok    71.3 GB free (89%) on the data disk
  ocr       ok    OCR engine and 3 models present
  jobs      ok    0 running, 0 queued, 0 failed in the last 24 h
  backups   ok    Newest backup 0.4 h old, encrypted (1 kept, copied off-site)
  ai        ok    AI assists off (no_key)
  auth      ok    Sign-in with user accounts
```

### Manual route (any Linux with Docker)

```bash
cp deploy/env.example deploy/.env && chmod 600 deploy/.env
$EDITOR deploy/.env          # DOMAIN, ACME_EMAIL, ADMIN_EMAIL, ADMIN_PASSWORD, HEALTH_TOKEN (openssl rand -hex 24)
deploy/ctl.sh up             # builds the image (first time), starts, waits until healthy
# after the first start: blank ADMIN_PASSWORD in deploy/.env (the account exists now)
cp deploy/env.backup.example deploy/.env.backup && chmod 600 deploy/.env.backup   # off-site keys
```

The app refuses to start when `ADMIN_EMAIL` / `ADMIN_PASSWORD` is half set or rejected (an
address without a dot in the domain, a password under 12 characters or a common one) and no account exists
yet: `deploy/ctl.sh up` then shows the logs. Leave both empty to create the admin on the
first-run setup page instead (`deploy/ctl.sh status` warns until it exists).

`deploy/ctl.sh compose <args>` runs any other `docker compose` command against the
production file, e.g. `deploy/ctl.sh compose ps`.

### Settings worth knowing

All in `deploy/.env` (documented in `deploy/env.example`), except the backup service's
secrets in `deploy/.env.backup` (`deploy/env.backup.example`); apply changes with
`deploy/ctl.sh up`. It starts the image as built (`up --build` rebuilds it from the checkout,
e.g. for a new base image), and refuses when the checkout is not the commit the image was
built from (new code goes in with `upgrade`, which backs up first; `up --upgrade` does that
itself, and `deploy/bootstrap.sh` uses it, so running bootstrap again after a `git pull`
installs the pulled code with a backup first). A change to `deploy/.env`
restarts the app, so `up` asks first while analyses are running (`--force` skips the
question); `deploy/ctl.sh up backup` applies backup and off-site settings without restarting
the app.

| Setting | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY`, `LLM_MAX_CALLS_PER_DAY` | empty, 300 | Vision-AI assists (docs/LLM.md). |
| `MAX_UPLOAD_MB` / `MAX_REQUEST_BODY` | 200 / 210MB | Largest upload (keep the proxy limit a little higher). |
| `WORKERS` | 2 | Parallel analysis jobs. |
| `APP_CPUS`, `APP_MEMORY` | 4, 6g | Container limits for the app. |
| `BACKUP_TIME`, `BACKUP_KEEP`, `OFFSITE_KEEP_DAYS` | 02:30, 14, 30 | Backup schedule (UTC) and retention. |
| `BACKUP_INTERVAL_HOURS` | 24 | 1, 2, 3, 4, 6, 8 or 12: back up that often from `BACKUP_TIME` (shorter recovery point; full archives, so mind the storage: docs/OPERATIONS.md section 12). |
| `BACKUP_AGE_RECIPIENTS` | empty | age public keys: encrypt every backup for a key the business holds (step 5 above; docs/OPERATIONS.md section 11). |
| `HEALTH_TOKEN` | generated | Unlocks the detailed health report for remote monitors. |
| `SENTRY_DSN` | empty | Error reporting (Sentry or GlitchTip). |
| `COMPOSE_PROFILES=postgres`, `POSTGRES_PASSWORD`, `DATABASE_URL` | off | PostgreSQL instead of SQLite. |
| `API_DOCS` | 0 | 1 serves the interactive API docs at `/api/docs`. |
| `CORS_ORIGINS` | empty | Other sites whose pages may call the API with a user's session. Leave empty: the site itself (`https://$DOMAIN`) is always allowed. |
| `CONTENT_SECURITY_POLICY` | built-in | The browser security policy; `off` only to debug a proxy (docs/DEPLOYMENT.md › Browser security headers). |
| `PAGE_TIMEOUT_S`, `OCR_PAGE_TIMEOUT_S`, `READER_MEMORY_MB`, `JOB_TIMEOUT_MIN` … | 300, 1800, 6144, 240 | Limits of the processes that read uploaded drawings, and of a whole analysis (docs/OPERATIONS.md › 4.10 lists them all). |
| `ESTIMATOR_IMAGE`, `ESTIMATOR_PREVIOUS_IMAGE` | `estimator:latest`, `estimator:previous` | The image the app and backups run, and the name `upgrade` gives the image it replaces (what `rollback` returns to). `ESTIMATOR_IMAGE` is in `env.example`; add `ESTIMATOR_PREVIOUS_IMAGE` to `deploy/.env` only to use another name. |

The compose file fixes the security settings for a hosted install: `AUTH_REQUIRED=true`,
`ALLOWED_HOSTS=$DOMAIN`, `PUBLIC_ORIGIN=https://$DOMAIN` (changes are accepted only from pages
on the site itself), secure cookies, the app's port not published, JSON logs.

## Upgrade

Releases are git tags named `vMAJOR.MINOR.PATCH` (for example `v1.0.0`); what changed in each
is in [`CHANGELOG.md`](../CHANGELOG.md). The server runs a release tag, not the tip of `main`.

```bash
cd /opt/estimator
deploy/ctl.sh releases           # the release tags, newest first, and the code running now
deploy/ctl.sh upgrade            # the latest release (pre-releases such as v1.2.0-rc1 are skipped)
deploy/ctl.sh upgrade v1.0.1     # a named release instead (also a pre-release, or an older one)
```

`upgrade` first fetches the tags and checks that the release exists and that nobody edited
tracked files on the server (it stops, changing nothing, otherwise; `deploy/.env` is not
tracked). Then it takes a backup (and stops if that fails), keeps the running image as
`estimator:previous` (`ESTIMATOR_PREVIOUS_IMAGE`), checks out the release, builds the new
image, restarts and waits for the health check. Once the new version is healthy it deletes
this app's untagged old images (never other images on the host, and never
`estimator:previous`). If the build fails the code goes back to what was running and the site is not
touched. The new version migrates the database at start-up (docs/DEPLOYMENT.md › Database
migrations; check with `deploy/ctl.sh compose exec app python -m app.db current`). If it is not
healthy:

```bash
deploy/ctl.sh rollback           # back to estimator:previous and the code it was built from
```

When the newer version had migrated the database, `rollback` first migrates it back with
the newer image (every migration has a downgrade, so the data is kept), then starts the
previous version. If that is not possible it still puts the previous image and code back,
shows the app's log, and prints the exact command that restores the backup `upgrade` took
(`echo RESTORE | deploy/ctl.sh restore estimator-backup-...-pre-upgrade.tar.gz`; everything
done since the upgrade is lost). After a rollback, `deploy/ctl.sh up` keeps the rolled-back version, and
`upgrade` refuses to install the version you rolled back from again until you add `--force`
(a different release installs normally). `upgrade` also asks first, or stops when not run
from a terminal, while analyses are running (the restart fails them); `--force` skips that. Choosing an older tag is allowed and `upgrade` warns about it: the database is
not migrated back, so if the older version does not start, restore a backup from when it ran.

`upgrade --pull` (an older spelling) does the same as `upgrade`. Without git on the server,
copy the new release over the checkout (keep `deploy/.env`) and run
`deploy/ctl.sh upgrade --no-checkout`, which rebuilds the files as they are (also the default
when the folder is not a git checkout).

## Backups and restore

* **What:** the database (SQLite online snapshot with an integrity check, or `pg_dump`) and
  every file in the data volume (uploaded drawings, sheet images, analysis and AI caches), in
  one `estimator-backup-<UTC time>.tar.gz` with a checksum manifest. Accounts and history are
  included. With `BACKUP_AGE_RECIPIENTS` set it is encrypted with
  [age](https://age-encryption.org) and named `...tar.gz.age`: the server holds only the
  public key, so neither the server nor the bucket can read it; the private key the client
  keeps opens it.
* **When:** nightly at `BACKUP_TIME` (or every `BACKUP_INTERVAL_HOURS`), at start-up when the
  newest backup is older than that, before every upgrade and restore, and on demand with
  `deploy/ctl.sh backup`.
* **Where:** the `estimator_backups` Docker volume (newest `BACKUP_KEEP` kept), and the
  off-site remote when configured (older than `OFFSITE_KEEP_DAYS` pruned).
* **Names:** `estimator-backup-<UTC time>.tar.gz`; the backups `upgrade` and `restore` take
  end in `-pre-upgrade` and `-pre-restore` (a restore's is the data it replaced, not the
  latest real backup). A SQLite install with no projects and at most one account (a fresh
  install) is backed up as `...-empty.tar.gz` and not copied off-site, except by `deploy/ctl.sh backup`,
  so after a disaster recovery the off-site copies still end with the last real backup
  (a PostgreSQL install's backups are always copied).
* **Checked:** each archive is re-read and verified after writing (before it is encrypted); the
  result (and the off-site copy's) is in `last-run.json`, which the health check reads: a
  missing or stale backup or a failed off-site copy raises an alert, and the report says
  whether the newest backup is encrypted.

```bash
deploy/ctl.sh backups                                    # list archives + last run
deploy/ctl.sh offsite                                    # list the off-site archives (name, size, date)
deploy/ctl.sh verify estimator-backup-20261021-023000.tar.gz.age --identity client-backup-key.txt
deploy/ctl.sh restore estimator-backup-20261021-023000.tar.gz.age --identity client-backup-key.txt
deploy/ctl.sh restore estimator-backup-20261020-023000.tar.gz   # an unencrypted one needs no key
```

`--identity` names the private key file on the server (bring it for the restore, delete it
afterwards); the key is mounted read-only into the one-off container that needs it and never
copied into a volume. With a key, `restore` first checks that the key opens the archive and
that the archive is sound, before anything is stopped: a wrong key changes nothing.
`verify` does only that check (the quarterly restore test without restoring).

`restore` asks you to type `RESTORE` (and warns first when the archive is an `-empty` one),
takes a safety backup of the current data (`...-pre-restore`, without pruning,
so the archive being restored is never deleted; if that backup fails it stops unless you type
`RESTORE` a second time), stops the app, verifies the archive, checks
there is room to unpack it next to the current data, restores it and starts the app again.
Everyone signs in again. If the restore step fails the site is started again on the data it
had (nothing is deleted before the archive is verified and unpacked).

**From off-site** (the server's own copies are gone):

```bash
deploy/ctl.sh offsite                                           # pick the archive: newest first
deploy/ctl.sh fetch estimator-backup-20261021-023000.tar.gz     # rclone copy into the backups volume
deploy/ctl.sh restore estimator-backup-20261021-023000.tar.gz
```

**Disaster recovery on a new server:**

1. Install with `bootstrap.sh` as above (same domain, re-point DNS).
2. Put the old off-site settings back: `RCLONE_REMOTE` and `BACKUP_AGE_RECIPIENTS` in
   `deploy/.env`, the bucket keys in `deploy/.env.backup` (from your password manager), then
   `deploy/ctl.sh up backup`. Bring the backup private key (from the client's password
   manager) as a file, e.g. `client-backup-key.txt`, `chmod 600`.
3. `deploy/ctl.sh offsite` lists the archives, newest first, with sizes and dates. Take the
   newest one from before the loss; skip names ending in `-empty` (a fresh install) and
   be sure you want a `-pre-restore` one (the data a restore replaced).
4. `deploy/ctl.sh fetch <name>`, then `deploy/ctl.sh restore <name> --identity
   client-backup-key.txt` (type `RESTORE`; no `--identity` for an unencrypted `.tar.gz`). The
   restored database replaces the bootstrap admin with the old accounts. Then delete the key
   file from the server (`shred -u client-backup-key.txt`).

**Test a restore** every few months: on a scratch machine, run the manual route with a
throw-away domain, or with a name under `.localhost` (e.g. `DOMAIN=estimator.localhost`:
Caddy issues it from its own internal CA, nothing is requested from Let's Encrypt, and
browsers resolve `*.localhost` to the machine itself; accept the certificate warning or
trust Caddy's root). Ports 80 and 443 must be free on that machine (they are fixed in
`docker-compose.prod.yml`). Then `offsite`, `fetch` + `restore` the latest archive, and open
a project.

## Uninstall

```bash
deploy/ctl.sh down                         # stop, keep data
deploy/ctl.sh compose down -v              # stop and DELETE all data, backups and certificates
```
