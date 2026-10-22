#!/usr/bin/env bash
# Day-to-day control of a production install (docker-compose.prod.yml + deploy/.env).
#
#   deploy/ctl.sh up                 build the image and start everything (waits until healthy)
#   deploy/ctl.sh status             containers + the detailed health report
#   deploy/ctl.sh logs [service]     follow logs (app, caddy, backup)
#   deploy/ctl.sh backup             take a backup now (also copied off-site when configured)
#   deploy/ctl.sh backups            list the backups on the server
#   deploy/ctl.sh fetch <archive>    copy an archive back from the off-site remote
#   deploy/ctl.sh restore <archive>  replace ALL data with a backup (asks first; backs up first)
#   deploy/ctl.sh upgrade [--pull]   backup, (git pull), rebuild, restart; keeps the old image
#   deploy/ctl.sh rollback           go back to the image from before the last upgrade
#   deploy/ctl.sh reset-password <email>   temporary password for a locked-out user
#   deploy/ctl.sh down               stop everything (data volumes are kept)
#   deploy/ctl.sh compose <args...>  any other docker compose command
#
# See deploy/README.md (install, upgrade, restore) and docs/OPERATIONS.md (runbook).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/deploy/.env"
COMPOSE_FILE="$ROOT/docker-compose.prod.yml"

die() { echo "error: $*" >&2; exit 1; }
[ -f "$ENV_FILE" ] || die "deploy/.env is missing: copy deploy/env.example to deploy/.env and edit it (or run deploy/bootstrap.sh)"

compose() { docker compose --project-directory "$ROOT" --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"; }
env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | tr -d '"'"'"; }
image() { local v; v="$(env_value ESTIMATOR_IMAGE)"; echo "${v:-estimator:latest}"; }

wait_healthy() {
    local id state
    for _ in $(seq 1 60); do
        id="$(compose ps -q app 2>/dev/null || true)"
        state="$( [ -n "$id" ] && docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || echo starting)"
        [ "$state" = "healthy" ] && { echo "app is healthy"; return 0; }
        sleep 5
    done
    echo "app did not become healthy within 5 minutes; recent logs:" >&2
    compose logs --tail 60 app >&2 || true
    return 1
}

deep_health() {
    compose exec -T app python - <<'PY'
import json, urllib.request, urllib.error
try:
    body = urllib.request.urlopen("http://127.0.0.1:8000/api/health?deep=1", timeout=20).read()
except urllib.error.HTTPError as e:  # 503 = a failing check; the body still has the report
    body = e.read()
r = json.loads(body)
print(f"overall: {r['status'].upper()}  (version {r['version']}, up {r['uptime_s'] / 3600:.1f} h)")
for name, c in r["checks"].items():
    print(f"  {name:9} {c['status']:5} {c.get('detail') or ''}")
for a in r.get("alerts", []):
    print(f"  ALERT: {a}")
PY
}

build() {
    local rev
    rev="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    APP_REVISION="$rev" compose build app
}

cmd="${1:-help}"; shift || true
case "$cmd" in
    up)
        build
        compose up -d --remove-orphans
        wait_healthy
        ;;
    down)
        compose down
        ;;
    status)
        compose ps
        echo
        deep_health
        ;;
    logs)
        compose logs -f --tail 200 "$@"
        ;;
    backup)
        compose run --rm --no-deps backup estimator-backup-loop once
        ;;
    backups)
        compose run --rm --no-deps --entrypoint sh backup -c 'ls -lh /backups; echo; cat /backups/last-run.json 2>/dev/null || true'
        ;;
    fetch)
        [ $# -eq 1 ] || die "usage: ctl.sh fetch <estimator-backup-YYYYMMDD-HHMMSS.tar.gz>"
        remote="$(env_value RCLONE_REMOTE)"
        [ -n "$remote" ] || die "RCLONE_REMOTE is not set in deploy/.env"
        compose run --rm --no-deps --entrypoint rclone backup copy "$remote/$1" /backups/
        ;;
    restore)
        [ $# -eq 1 ] || die "usage: ctl.sh restore <archive name in the backups volume>"
        archive="$(basename "$1")"
        compose run --rm --no-deps --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive not found (deploy/ctl.sh backups lists them; fetch one from off-site first)"
        echo "This REPLACES all current data (projects, drawings, accounts) with $archive."
        read -r -p "Type RESTORE to continue: " answer
        [ "$answer" = "RESTORE" ] || die "cancelled"
        echo "Safety backup of the current data first ..."
        # BACKUP_KEEP=0: this backup must not prune old archives (the one being restored may
        # be the oldest); the next nightly run prunes back to BACKUP_KEEP.
        compose run --rm --no-deps -e BACKUP_KEEP=0 backup estimator-backup-loop once \
            || echo "warning: safety backup failed" >&2
        compose run --rm --no-deps --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive disappeared during the safety backup: nothing was changed"
        compose stop app backup
        # As root: restore stages files inside /data (cheap renames, checks free space first); then
        # hands them back. On failure bring the site back up (the archive is verified before
        # anything is touched, so that is normally the pre-restore data).
        if ! compose run --rm --no-deps -T --user root app \
            sh -c "python scripts/backup.py restore '/backups/$archive' --force && chown -R estimator:estimator /data"; then
            echo "error: restore failed; restarting the site (safety backup: see 'deploy/ctl.sh backups')" >&2
            compose up -d
            wait_healthy || true
            exit 1
        fi
        compose up -d
        wait_healthy
        echo "Restored $archive. Everyone signs in again."
        ;;
    upgrade)
        if [ "${1:-}" = "--pull" ]; then
            git -C "$ROOT" pull --ff-only
        fi
        echo "Backup before upgrading ..."
        compose run --rm --no-deps -e BACKUP_KEEP=0 backup estimator-backup-loop once || die "backup failed: not upgrading"
        if docker image inspect "$(image)" >/dev/null 2>&1; then
            docker tag "$(image)" "${ESTIMATOR_PREVIOUS_IMAGE:-estimator:previous}"
        fi
        build
        compose up -d --remove-orphans
        if wait_healthy; then
            echo "Upgraded to $(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo 'the new build')."
            docker image prune -f >/dev/null || true
        else
            die "the new version is not healthy: 'deploy/ctl.sh rollback' returns to the previous image"
        fi
        ;;
    rollback)
        prev="${ESTIMATOR_PREVIOUS_IMAGE:-estimator:previous}"
        docker image inspect "$prev" >/dev/null 2>&1 || die "no previous image ($prev) to roll back to"
        docker tag "$prev" "$(image)"
        compose up -d --no-build --remove-orphans
        wait_healthy
        echo "Rolled back. If the database was changed by the failed version, restore the pre-upgrade backup (ctl.sh backups)."
        ;;
    reset-password)
        [ $# -eq 1 ] || die "usage: ctl.sh reset-password <email>"
        compose exec -T app python -m app.auth.cli reset-password "$1"
        ;;
    compose)
        compose "$@"
        ;;
    help|-h|--help|*)
        sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'
        ;;
esac
