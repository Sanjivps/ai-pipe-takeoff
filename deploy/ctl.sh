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
#   deploy/ctl.sh upgrade [<tag>]    backup, check out the latest release tag (or <tag>), rebuild,
#                                    restart; keeps the old image (--no-checkout: rebuild as is)
#   deploy/ctl.sh releases           list the release tags (newest first) and the one running
#   deploy/ctl.sh rollback           go back to the image (and code) from before the last upgrade
#                                    (image names: ESTIMATOR_IMAGE, ESTIMATOR_PREVIOUS_IMAGE in deploy/.env)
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
# A one-off container that never reads this script's stdin (a piped answer stays for 'read').
run_once() { compose run --rm --no-deps -T "$@" </dev/null; }
env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | tr -d '"'"'"; }
# Image names: the shell's value, else deploy/.env's, else the default (as docker compose does).
image() { local v="${ESTIMATOR_IMAGE:-}"; [ -n "$v" ] || v="$(env_value ESTIMATOR_IMAGE)"; echo "${v:-estimator:latest}"; }
prev_image() {
    local v="${ESTIMATOR_PREVIOUS_IMAGE:-}"
    [ -n "$v" ] || v="$(env_value ESTIMATOR_PREVIOUS_IMAGE)"
    echo "${v:-estimator:previous}"
}
# Untagged leftovers of this app's own builds only (the Dockerfile labels every image), never
# other projects' images on the same host.
prune_old_images() { docker image prune -f --filter "label=org.opencontainers.image.title=Estimator" >/dev/null || true; }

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

# --- releases (git tags vMAJOR.MINOR.PATCH on the checkout in $ROOT) -------------------------
is_git() { git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; }
# Where the upgrade records the code it replaced, for rollback (inside .git: never committed).
prev_ref_file() {
    local p
    p="$(git -C "$ROOT" rev-parse --git-path estimator-previous-ref)"
    case "$p" in /*) echo "$p" ;; *) echo "$ROOT/$p" ;; esac
}
current_release() { git -C "$ROOT" describe --tags --always 2>/dev/null || echo unknown; }
# Release tags, newest first; pre-releases (v1.2.0-rc1) are left out of the default.
release_tags() { git -C "$ROOT" tag -l 'v[0-9]*' --sort=-v:refname | grep -v -- '-' || true; }
require_clean() {
    local changed
    changed="$(git -C "$ROOT" status --porcelain --untracked-files=no)"
    [ -z "$changed" ] || die "the checkout in $ROOT has local changes to tracked files; commit, stash or discard them first:
$changed"
}
# Check out a tag or commit (detached) or a branch name, as recorded by upgrade.
checkout_ref() {
    if git -C "$ROOT" show-ref --verify --quiet "refs/heads/$1"; then
        git -C "$ROOT" checkout --quiet "$1"
    else
        git -C "$ROOT" -c advice.detachedHead=false checkout --quiet --detach "$1"
    fi
}

# One block, parsed in full before it runs: upgrade and rollback check out other code, which
# rewrites this file while it runs.
{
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
        run_once backup estimator-backup-loop once
        ;;
    backups)
        run_once --entrypoint sh backup -c 'ls -lh /backups; echo; cat /backups/last-run.json 2>/dev/null || true'
        ;;
    fetch)
        [ $# -eq 1 ] || die "usage: ctl.sh fetch <estimator-backup-YYYYMMDD-HHMMSS.tar.gz>"
        remote="$(env_value RCLONE_REMOTE)"
        [ -n "$remote" ] || die "RCLONE_REMOTE is not set in deploy/.env"
        run_once --entrypoint rclone backup copy "$remote/$1" /backups/
        ;;
    restore)
        [ $# -eq 1 ] || die "usage: ctl.sh restore <archive name in the backups volume>"
        archive="$(basename "$1")"
        run_once --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive not found (deploy/ctl.sh backups lists them; fetch one from off-site first)"
        echo "This REPLACES all current data (projects, drawings, accounts) with $archive."
        answer=""
        read -r -p "Type RESTORE to continue: " answer || true
        [ "$answer" = "RESTORE" ] || die "cancelled: nothing was changed"
        echo "Safety backup of the current data first ..."
        # BACKUP_KEEP=0: this backup must not prune old archives (the one being restored may
        # be the oldest); the next nightly run prunes back to BACKUP_KEEP.
        run_once -e BACKUP_KEEP=0 backup estimator-backup-loop once \
            || echo "warning: safety backup failed" >&2
        run_once --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive disappeared during the safety backup: nothing was changed"
        compose stop app backup
        # As root: restore stages files inside /data (cheap renames, checks free space first); then
        # hands them back. On failure bring the site back up (the archive is verified before
        # anything is touched, so that is normally the pre-restore data).
        if ! run_once --user root app \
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
    releases)
        is_git || die "$ROOT is not a git checkout: releases are git tags"
        git -C "$ROOT" fetch --quiet --tags || echo "warning: could not fetch tags; showing the local ones" >&2
        echo "running code: $(current_release)"
        git -C "$ROOT" tag -l 'v[0-9]*' --sort=-v:refname | head -n 20
        ;;
    upgrade)
        target="" checkout=1
        while [ $# -gt 0 ]; do
            case "$1" in
                --no-checkout) checkout=0 ;;
                --pull) ;;  # older name for the default (latest release tag)
                -*) die "usage: ctl.sh upgrade [<tag>] [--no-checkout]" ;;
                *) [ -z "$target" ] || die "usage: ctl.sh upgrade [<tag>] [--no-checkout]"; target="$1" ;;
            esac
            shift
        done
        if [ "$checkout" = 1 ] && ! is_git; then
            echo "$ROOT is not a git checkout: rebuilding the files as they are (--no-checkout)."
            [ -z "$target" ] || die "cannot check out $target without git; copy that release here and run 'ctl.sh upgrade --no-checkout'"
            checkout=0
        fi
        [ "$checkout" = 1 ] || [ -z "$target" ] || die "--no-checkout and a tag cannot be combined"
        prev_ref=""
        if [ "$checkout" = 1 ]; then
            # Resolve the release before anything changes, so a typo or no network costs nothing.
            require_clean
            git -C "$ROOT" fetch --quiet --tags || die "could not fetch release tags from $(git -C "$ROOT" remote get-url origin 2>/dev/null || echo 'the remote'): nothing was changed"
            if [ -z "$target" ]; then
                target="$(release_tags | head -n 1)"
                [ -n "$target" ] || die "no release tags (v1.2.3) found: nothing was changed. 'ctl.sh upgrade --no-checkout' rebuilds the current code"
            fi
            git -C "$ROOT" rev-parse --quiet --verify "refs/tags/$target^{commit}" >/dev/null \
                || die "no release tag '$target' (ctl.sh releases lists them): nothing was changed"
            prev_ref="$(git -C "$ROOT" symbolic-ref --quiet --short HEAD || git -C "$ROOT" rev-parse HEAD)"
            echo "Upgrading $(current_release) -> $target"
            if [ "$(git -C "$ROOT" rev-parse "refs/tags/$target^{commit}")" != "$(git -C "$ROOT" rev-parse HEAD)" ] \
                && git -C "$ROOT" merge-base --is-ancestor "refs/tags/$target" HEAD; then
                echo "warning: $target is older than the running code. The database is not migrated back:" \
                     "if the older version does not start, restore a backup from when it ran." >&2
            fi
        fi
        echo "Backup before upgrading ..."
        run_once -e BACKUP_KEEP=0 backup estimator-backup-loop once || die "backup failed: not upgrading"
        if docker image inspect "$(image)" >/dev/null 2>&1; then
            docker tag "$(image)" "$(prev_image)"
        fi
        if [ -n "$prev_ref" ]; then
            echo "$prev_ref" > "$(prev_ref_file)"
            checkout_ref "refs/tags/$target^{commit}"
        elif is_git; then
            # Rebuilding the code as it is: estimator:previous is now built from this same
            # checkout, so a code ref left by an earlier upgrade must not be restored by rollback.
            rm -f "$(prev_ref_file)"
        fi
        if ! build; then
            if [ -n "$prev_ref" ]; then
                checkout_ref "$prev_ref"
                rm -f "$(prev_ref_file)"
            fi
            die "the build failed: the site still runs the previous version, the code is back on $(current_release)"
        fi
        compose up -d --remove-orphans
        if wait_healthy; then
            echo "Upgraded to $(current_release)."
            prune_old_images
        else
            die "the new version is not healthy: 'deploy/ctl.sh rollback' returns to the previous image and code"
        fi
        ;;
    rollback)
        prev="$(prev_image)"
        docker image inspect "$prev" >/dev/null 2>&1 || die "no previous image ($prev) to roll back to"
        if is_git && [ -f "$(prev_ref_file)" ]; then
            # Put the code back too, so compose file and a later 'ctl.sh up' match the old image.
            require_clean
            prev_ref="$(cat "$(prev_ref_file)")"
            checkout_ref "$prev_ref"
            rm -f "$(prev_ref_file)"
            echo "Code back on $(current_release)."
        fi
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
        # The comment block at the top of this file.
        awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
        ;;
esac
exit
}
