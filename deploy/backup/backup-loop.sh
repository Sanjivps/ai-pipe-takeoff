#!/bin/sh
# Nightly backups for the production compose file (the "backup" service runs this in the
# app image, so it has the same Python, database driver and pg_dump as the server).
#
#   estimator-backup-loop          run forever: one backup a day at BACKUP_TIME
#   estimator-backup-loop once     one backup now (deploy/ctl.sh backup)
#
# Each run: scripts/backup.py writes /backups/estimator-backup-<UTC>.tar.gz (database +
# uploaded drawings + renders), verifies it, keeps the newest BACKUP_KEEP, optionally copies
# it off-site with rclone and prunes old off-site copies, pings an optional heartbeat URL,
# and writes /backups/last-run.json, which the app's health check reads (GET
# /api/health?deep=1 warns when the newest backup is older than BACKUP_MAX_AGE_HOURS or the
# off-site copy failed).
#
# Settings (deploy/.env):
#   BACKUP_TIME=02:30            time of day (container clock, UTC unless TZ is set)
#   BACKUP_KEEP=14               archives kept on the server (0 = no pruning on this run:
#                                ctl.sh restore's safety backup; the next run prunes again)
#   BACKUP_ON_START=true         back up at start when the newest archive is over a day old
#   BACKUP_VERIFY=true           re-read the archive and check every checksum after writing
#   RCLONE_REMOTE=               e.g. offsite:my-bucket/estimator (empty = no off-site copy);
#                                the remote itself is configured with RCLONE_CONFIG_OFFSITE_*
#                                variables (deploy/env.example)
#   OFFSITE_KEEP_DAYS=30         off-site archives older than this are deleted (0 = keep all)
#   BACKUP_HEARTBEAT_URL=        GET after every successful run, <url>/fail after a failed
#                                one (Healthchecks.io / Uptime Kuma push monitor convention)
set -u

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_TIME="${BACKUP_TIME:-02:30}"
BACKUP_KEEP="${BACKUP_KEEP:-14}"
BACKUP_ON_START="${BACKUP_ON_START:-true}"
BACKUP_VERIFY="${BACKUP_VERIFY:-true}"
RCLONE_REMOTE="${RCLONE_REMOTE:-}"
OFFSITE_KEEP_DAYS="${OFFSITE_KEEP_DAYS:-30}"
BACKUP_HEARTBEAT_URL="${BACKUP_HEARTBEAT_URL:-}"
BACKEND_DIR="${BACKEND_DIR:-/app/backend}"
STATUS="$BACKUP_DIR/last-run.json"

newest_archive() {  # archive names are estimator-backup-<UTC stamp>.tar.gz: no spaces
    # shellcheck disable=SC2012
    ls -1t "$BACKUP_DIR"/estimator-backup-*.tar.gz 2>/dev/null | head -n 1
}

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
data = {
    "started_at": os.environ["STATUS_STARTED"],
    "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "ok": os.environ["STATUS_OK"] == "true",
    "offsite": os.environ["STATUS_OFFSITE"],
    "archive": os.environ["STATUS_ARCHIVE"] or None,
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
    if [ "$BACKUP_KEEP" -gt 0 ] 2>/dev/null; then
        keep_arg="--keep $BACKUP_KEEP"
        log "starting (keep $BACKUP_KEEP in $BACKUP_DIR)"
    else
        log "starting (no pruning in $BACKUP_DIR)"
    fi
    # shellcheck disable=SC2086  # keep_arg is empty or two words
    out="$(cd "$BACKEND_DIR" && python scripts/backup.py backup --out "$BACKUP_DIR" $keep_arg 2>&1)"
    status=$?
    echo "$out"
    if [ "$status" -ne 0 ]; then
        err="$(echo "$out" | tail -n 1)"
        log "FAILED: $err"
        write_status false skipped "" "$err" "$started"
        ping_heartbeat /fail
        return 1
    fi
    archive="$(newest_archive)"
    if [ "$BACKUP_VERIFY" = "true" ]; then
        if ! verify="$(cd "$BACKEND_DIR" && python scripts/backup.py verify "$archive" 2>&1)"; then
            log "FAILED verification: $verify"
            write_status false skipped "$(basename "$archive")" "verification failed: $verify" "$started"
            ping_heartbeat /fail
            return 1
        fi
    fi
    offsite=skipped
    if [ -n "$RCLONE_REMOTE" ]; then
        if rclone -q copy --no-traverse --retries 3 "$archive" "$RCLONE_REMOTE"; then
            offsite=ok
            log "copied $(basename "$archive") to $RCLONE_REMOTE"
            if [ "$OFFSITE_KEEP_DAYS" -gt 0 ] 2>/dev/null; then
                rclone -q delete --min-age "${OFFSITE_KEEP_DAYS}d" --include "estimator-backup-*.tar.gz" "$RCLONE_REMOTE" \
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

seconds_until_next() {
    now=$(date +%s)
    target=$(date -d "$BACKUP_TIME" +%s 2>/dev/null) || { log "bad BACKUP_TIME '$BACKUP_TIME', using 02:30"; BACKUP_TIME=02:30; target=$(date -d 02:30 +%s); }
    [ "$target" -gt "$now" ] || target=$(date -d "tomorrow $BACKUP_TIME" +%s)
    echo $(( target - now ))
}

mkdir -p "$BACKUP_DIR"

case "${1:-loop}" in
    once)
        run_backup
        exit $?
        ;;
    loop)
        if [ "$BACKUP_ON_START" = "true" ] && [ "$(newest_age_s)" -gt 86400 ]; then
            run_backup || true
        fi
        while true; do
            wait_s=$(seconds_until_next)
            log "next backup at $BACKUP_TIME (in $(( wait_s / 60 )) min)"
            sleep "$wait_s" &
            wait $!
            run_backup || true
        done
        ;;
    *)
        echo "usage: $0 [loop|once]" >&2
        exit 2
        ;;
esac
