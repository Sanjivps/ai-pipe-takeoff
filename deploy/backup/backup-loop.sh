#!/bin/sh
# Nightly backups for the production compose file (the "backup" service runs this in the
# app image, so it has the same Python, database driver and pg_dump as the server).
#
#   estimator-backup-loop          run forever: one backup a day at BACKUP_TIME (or every
#                                  BACKUP_INTERVAL_HOURS hours, counted from BACKUP_TIME)
#   estimator-backup-loop once     one backup now (deploy/ctl.sh backup)
#   estimator-backup-loop offsite  list the archives on the off-site remote, newest first
#                                  (deploy/ctl.sh offsite)
#
# Each run: scripts/backup.py writes /backups/estimator-backup-<UTC>.tar.gz (database +
# uploaded drawings + renders), verifies it, encrypts it to ...tar.gz.age when
# BACKUP_AGE_RECIPIENTS is set (age; the server holds only the public keys, the client holds
# the private key that opens it), keeps the newest BACKUP_KEEP, optionally copies
# it off-site with rclone and prunes old off-site copies (not an empty install's backup,
# named ...-empty.tar.gz, unless BACKUP_COPY_EMPTY=true), pings an optional heartbeat URL,
# and writes /backups/last-run.json, which the app's health check reads (GET
# /api/health?deep=1 warns when the newest backup is older than BACKUP_MAX_AGE_HOURS or the
# off-site copy failed).
#
# Settings (deploy/.env):
#   BACKUP_TIME=02:30            time of day (container clock, UTC unless TZ is set)
#   BACKUP_INTERVAL_HOURS=24     24: nightly. 1, 2, 3, 4, 6, 8 or 12: that often, at
#                                BACKUP_TIME and every interval after it (a shorter RPO; each
#                                run is a full archive, so raise BACKUP_KEEP and mind the
#                                off-site storage: docs/OPERATIONS.md > Recovery objectives)
#   BACKUP_KEEP=14               archives kept on the server (0 = no pruning on this run:
#                                ctl.sh restore's safety backup; the next run prunes again)
#   BACKUP_ON_START=true         back up at start when the newest archive is over a day old
#   BACKUP_VERIFY=true           re-read the archive and check every checksum after writing
#                                (before it is encrypted)
#   BACKUP_AGE_RECIPIENTS=       age public keys (age1..., space or comma separated): encrypt
#                                every archive, here and off-site (docs/OPERATIONS.md > Backup
#                                encryption); empty = archives are not encrypted
#   RCLONE_REMOTE=               e.g. offsite:my-bucket/estimator (empty = no off-site copy);
#                                the remote itself is configured with RCLONE_CONFIG_OFFSITE_*
#                                variables (deploy/env.example)
#   OFFSITE_KEEP_DAYS=30         off-site archives older than this are deleted (0 = keep all)
#   BACKUP_LABEL=                added to the archive name (ctl.sh: pre-restore, pre-upgrade)
#   BACKUP_COPY_EMPTY=false      true: copy an empty install's backup off-site too (ctl.sh backup)
#   BACKUP_HEARTBEAT_URL=        GET after every successful run, <url>/fail after a failed
#                                one (Healthchecks.io / Uptime Kuma push monitor convention)
set -u

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_TIME="${BACKUP_TIME:-02:30}"
BACKUP_INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-24}"
BACKUP_KEEP="${BACKUP_KEEP:-14}"
BACKUP_ON_START="${BACKUP_ON_START:-true}"
BACKUP_VERIFY="${BACKUP_VERIFY:-true}"
RCLONE_REMOTE="${RCLONE_REMOTE:-}"
OFFSITE_KEEP_DAYS="${OFFSITE_KEEP_DAYS:-30}"
BACKUP_HEARTBEAT_URL="${BACKUP_HEARTBEAT_URL:-}"
BACKUP_LABEL="${BACKUP_LABEL:-}"
BACKUP_COPY_EMPTY="${BACKUP_COPY_EMPTY:-false}"
BACKUP_AGE_RECIPIENTS="${BACKUP_AGE_RECIPIENTS:-}"
export BACKUP_AGE_RECIPIENTS
BACKEND_DIR="${BACKEND_DIR:-/app/backend}"
STATUS="$BACKUP_DIR/last-run.json"

newest_archive() {  # estimator-backup-<UTC stamp>[-label].tar.gz[.age]: no spaces
    # shellcheck disable=SC2012
    ls -1t "$BACKUP_DIR"/estimator-backup-*.tar.gz "$BACKUP_DIR"/estimator-backup-*.tar.gz.age 2>/dev/null | head -n 1
}

encrypted() { [ -n "$(echo "$BACKUP_AGE_RECIPIENTS" | tr -d ' ,\n')" ]; }

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }

ping_heartbeat() {  # $1 = "" or "/fail"
    [ -n "$BACKUP_HEARTBEAT_URL" ] || return 0
    python - "$BACKUP_HEARTBEAT_URL$1" <<'PY' || log "heartbeat ping failed"
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=15).read()
PY
}

write_status() {  # ok offsite archive error started
    STATUS_OK="$1" STATUS_OFFSITE="$2" STATUS_ARCHIVE="$3" STATUS_ERROR="$4" STATUS_STARTED="$5" \
    python - "$STATUS" <<'PY'
import json, os, sys
from datetime import datetime, timezone
path = sys.argv[1]
archive = os.environ["STATUS_ARCHIVE"] or None
data = {
    "started_at": os.environ["STATUS_STARTED"],
    "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "ok": os.environ["STATUS_OK"] == "true",
    "offsite": os.environ["STATUS_OFFSITE"],
    "archive": archive,
    "encrypted": bool(archive and archive.endswith(".age")),
    "error": os.environ["STATUS_ERROR"] or None,
}
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
os.replace(tmp, path)
PY
}

run_backup() {
    started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    keep_arg=""
    label_arg=""
    verify_arg=""
    [ -z "$BACKUP_LABEL" ] || label_arg="--label $BACKUP_LABEL"
    [ "$BACKUP_VERIFY" != "true" ] || verify_arg="--verify"
    if encrypted; then sealing="encrypted"; else sealing="NOT encrypted: BACKUP_AGE_RECIPIENTS is empty"; fi
    if [ "$BACKUP_KEEP" -gt 0 ] 2>/dev/null; then
        keep_arg="--keep $BACKUP_KEEP"
        log "starting (keep $BACKUP_KEEP in $BACKUP_DIR; $sealing)"
    else
        log "starting (no pruning in $BACKUP_DIR; $sealing)"
    fi
    # shellcheck disable=SC2086  # the *_arg variables are empty or one or two words
    out="$(cd "$BACKEND_DIR" && python scripts/backup.py backup --out "$BACKUP_DIR" $keep_arg $label_arg $verify_arg 2>&1)"
    status=$?
    echo "$out"
    if [ "$status" -ne 0 ]; then
        err="$(echo "$out" | tail -n 1)"
        log "FAILED: $err"
        write_status false skipped "" "$err" "$started"
        ping_heartbeat /fail
        return 1
    fi
    # Verified by backup.py before it took its name (--verify), so before it was encrypted.
    archive="$(newest_archive)"
    offsite=skipped
    case "$archive" in
        *-empty.tar.gz|*-empty.tar.gz.age)
            # A fresh install (no projects, only the first admin): after a disaster recovery it
            # would sit off-site as the newest archive, above the real ones.
            if [ -n "$RCLONE_REMOTE" ] && [ "$BACKUP_COPY_EMPTY" != "true" ]; then
                log "not copied off-site: the install is empty (no projects, at most one account)"
                offsite=empty
            fi ;;
    esac
    if [ -n "$RCLONE_REMOTE" ] && [ "$offsite" != empty ]; then
        if rclone -q copy --no-traverse --retries 3 "$archive" "$RCLONE_REMOTE"; then
            offsite=ok
            log "copied $(basename "$archive") to $RCLONE_REMOTE"
            if [ "$OFFSITE_KEEP_DAYS" -gt 0 ] 2>/dev/null; then
                rclone -q delete --min-age "${OFFSITE_KEEP_DAYS}d" --include "estimator-backup-*.tar.gz" \
                    --include "estimator-backup-*.tar.gz.age" "$RCLONE_REMOTE" \
                    || log "pruning old off-site copies failed (the copy itself succeeded)"
            fi
        else
            offsite=failed
            log "off-site copy to $RCLONE_REMOTE FAILED"
        fi
    fi
    write_status true "$offsite" "$(basename "$archive")" "" "$started"
    if [ "$offsite" = failed ]; then ping_heartbeat /fail; else ping_heartbeat ""; fi
    log "done: $(basename "$archive")"
    return 0
}

newest_age_s() {
    newest="$(newest_archive)"
    [ -n "$newest" ] || { echo 999999999; return; }
    echo $(( $(date +%s) - $(stat -c %Y "$newest") ))
}

# "<seconds until the next run> <its local time HH:MM>": BACKUP_TIME, then every
# BACKUP_INTERVAL_HOURS (a divisor of 24, so the times are the same every day). BACKUP_NOW
# (epoch seconds) stands in for the clock in tests.
next_run() {
    python - "$BACKUP_TIME" "$BACKUP_INTERVAL_HOURS" "${BACKUP_NOW:-}" <<'PY'
import sys, time
from datetime import datetime, timedelta
at, every, now = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    hh, mm = (int(x) for x in at.split(":"))
    assert 0 <= hh < 24 and 0 <= mm < 60
except (ValueError, AssertionError):
    print(f"backup: bad BACKUP_TIME '{at}', using 02:30", file=sys.stderr)
    hh, mm = 2, 30
try:
    hours = int(every)
    assert hours in (1, 2, 3, 4, 6, 8, 12, 24)
except (ValueError, AssertionError):
    print(f"backup: bad BACKUP_INTERVAL_HOURS '{every}' (1, 2, 3, 4, 6, 8, 12 or 24), using 24", file=sys.stderr)
    hours = 24
current = datetime.fromtimestamp(float(now) if now else time.time())
slot = current.replace(hour=hh, minute=mm, second=0, microsecond=0) - timedelta(days=1)
while slot <= current:
    slot += timedelta(hours=hours)
print(int((slot - current).total_seconds()) + 1, slot.strftime("%H:%M"))
PY
}

list_offsite() {
    [ -n "$RCLONE_REMOTE" ] || { echo "RCLONE_REMOTE is not set (deploy/.env): no off-site copies" >&2; return 1; }
    listing="$(mktemp)"
    if ! rclone -q lsjson --files-only --include "estimator-backup-*.tar.gz" --include "estimator-backup-*.tar.gz.age" \
            "$RCLONE_REMOTE" > "$listing"; then
        rm -f "$listing"
        echo "could not list $RCLONE_REMOTE (rclone's message above): nothing has been copied there yet, or RCLONE_REMOTE or the keys in deploy/.env.backup are wrong" >&2
        return 1
    fi
    python - "$RCLONE_REMOTE" "$listing" <<'PY'
import json, sys
remote, listing = sys.argv[1], json.load(open(sys.argv[2]))
def size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
notes = {"-pre-restore": "safety backup taken by a restore (the data it replaced)",
         "-pre-upgrade": "taken before an upgrade", "-empty": "empty install (no projects)"}
print(f"Off-site archives in {remote}, newest first:")
for f in sorted(listing, key=lambda f: f["ModTime"], reverse=True):
    sealed = f["Name"].endswith(".age")
    stem = f["Name"][: -len(".tar.gz.age" if sealed else ".tar.gz")]
    note = "; ".join([v for k, v in notes.items() if k in stem] + ([] if sealed else ["NOT encrypted"]))
    print(f"  {f['Name']:62} {size(f['Size']):>9}  {f['ModTime'][:16].replace('T', ' ')} UTC  {note}")
if not listing:
    print("  (none)")
PY
    status=$?
    rm -f "$listing"
    return $status
}

mkdir -p "$BACKUP_DIR"

case "${1:-loop}" in
    offsite)
        list_offsite
        exit $?
        ;;
    once)
        run_backup
        exit $?
        ;;
    next)  # when the loop would run next (for checks and tests)
        next_run
        exit $?
        ;;
    loop)
        interval_s=86400
        case "$BACKUP_INTERVAL_HOURS" in 1|2|3|4|6|8|12) interval_s=$(( BACKUP_INTERVAL_HOURS * 3600 )) ;; esac
        if [ "$BACKUP_ON_START" = "true" ] && [ "$(newest_age_s)" -gt "$interval_s" ]; then
            run_backup || true
        fi
        while true; do
            next="$(next_run)"
            wait_s="${next% *}"
            log "next backup at ${next#* } (in $(( wait_s / 60 )) min)"
            sleep "$wait_s" &
            wait $!
            run_backup || true
        done
        ;;
    *)
        echo "usage: $0 [loop|once|offsite|next]" >&2
        exit 2
        ;;
esac
