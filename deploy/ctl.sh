#!/usr/bin/env bash
# Day-to-day control of a production install (docker-compose.prod.yml + deploy/.env).
#
#   deploy/ctl.sh up [service ...]   start everything, or apply deploy/.env changes, with the
#                                    image as built (waits until healthy); refuses when the
#                                    checkout is not the code the image was built from (use
#                                    upgrade) and asks before restarting the app while analyses
#                                    run. --build: rebuild the image from the checkout first;
#                                    --upgrade: new checked-out code (after a 'git pull') is
#                                    installed with 'upgrade --no-checkout' instead of refused;
#                                    --force: skip both checks. 'up backup' leaves the app alone
#   deploy/ctl.sh status             containers + the detailed health report
#   deploy/ctl.sh logs [service]     follow logs (app, caddy, backup)
#   deploy/ctl.sh backup             take a backup now (also copied off-site when configured)
#   deploy/ctl.sh backups            list the backups on the server
#   deploy/ctl.sh offsite            list the archives on the off-site remote (names, sizes, dates)
#   deploy/ctl.sh fetch <archive>    copy an archive back from the off-site remote
#   deploy/ctl.sh verify <archive> [--identity <key file>]
#                                    check a backup without restoring it (an encrypted
#                                    .tar.gz.age needs the private key)
#   deploy/ctl.sh restore <archive> [--identity <key file>]
#                                    replace ALL data with a backup (checks it and the key,
#                                    asks, backs up the current data first)
#   deploy/ctl.sh backup-key new [<file>]  make a backup encryption key pair: writes the
#                                    private key to <file> (keep it OFF the server) and prints
#                                    the public key for BACKUP_AGE_RECIPIENTS
#   deploy/ctl.sh backup-key check <key file>  is this private key's public key in
#                                    BACKUP_AGE_RECIPIENTS (deploy/.env)?
#   deploy/ctl.sh upgrade [<tag>]    backup, check out the latest release tag (or <tag>), rebuild,
#                                    restart; keeps the old image (--no-checkout: rebuild as is;
#                                    --force: even while analyses run, or the rolled-back version)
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
# An absolute path to an existing key file, for mounting into a one-off container.
key_path() {
    [ -f "$1" ] || die "key file $1 not found"
    echo "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
}
# The archive name and --identity of verify / restore: sets archive and key.
parse_archive_args() {
    local usage="$1"; shift
    archive="" key=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --identity) [ $# -ge 2 ] || die "$usage"; key="$(key_path "$2")"; shift ;;
            --identity=*) key="$(key_path "${1#--identity=}")" ;;
            -*) die "$usage" ;;
            *) [ -z "$archive" ] || die "$usage"; archive="$(basename "$1")" ;;
        esac
        shift
    done
    [ -n "$archive" ] || die "$usage"
    set_key_opts
    case "$archive" in
        *.tar.gz.age)
            [ -n "$key" ] || die "$archive is encrypted: add --identity <key file> (the private key the client keeps, AGE-SECRET-KEY-1...)" ;;
    esac
}
KEY_IN_CONTAINER=/run/estimator-backup-key
key=""
key_opts=()
# docker compose run options that make the key readable in the container (as root: the key
# file is normally readable by its owner only), and the matching backup.py option.
set_key_opts() { key_opts=(); [ -z "$key" ] || key_opts=(--user root -v "$key:$KEY_IN_CONTAINER:ro"); }
key_arg() { [ -z "$key" ] || printf -- '--identity %s' "$KEY_IN_CONTAINER"; }

# Untagged leftovers of this app's own builds only (the Dockerfile labels every image), never
# other projects' images on the same host.
prune_old_images() { docker image prune -f --filter "label=org.opencontainers.image.title=Estimator" >/dev/null || true; }

# Seconds to wait for the app to report healthy (ESTIMATOR_HEALTH_WAIT_S; 5 minutes).
HEALTH_WAIT_S="${ESTIMATOR_HEALTH_WAIT_S:-300}"
wait_healthy() {
    local id state tries i
    tries=$(( HEALTH_WAIT_S / 5 )); [ "$tries" -ge 1 ] || tries=1
    for i in $(seq 1 "$tries"); do
        id="$(compose ps -q app 2>/dev/null || true)"
        state="$( [ -n "$id" ] && docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || echo starting)"
        [ "$state" = "healthy" ] && { echo "app is healthy"; return 0; }
        [ "$i" -ge "$tries" ] || sleep 5
    done
    echo "app did not become healthy within $(( tries * 5 )) seconds; recent logs:" >&2
    compose logs --tail 60 app >&2 || true
    return 1
}
# 'compose up -d': a failure here (the services that wait for a healthy app give up) must not
# end the script before wait_healthy prints the app's logs and what to do next.
start_services() {
    compose up -d "$@" || echo "warning: 'docker compose up' reported a problem; checking the app ..." >&2
}

# --- database revisions (rollback across a migration) ----------------------------------------
# The newest migration image $1 knows (empty when it cannot say).
image_db_head() {
    docker run --rm --entrypoint python "$1" -c 'from app import db; print(db.head_revision())' 2>/dev/null \
        | tail -n 1 || true
}
# The database's revision, read with the installed image (empty when it cannot say).
db_revision() {
    run_once app python -c 'from app import db; print(db.current_revision() or "")' 2>/dev/null | tail -n 1 || true
}
# The newest backup taken before an upgrade (its name in the backups volume), or a placeholder.
newest_pre_upgrade() {
    local name
    name="$(run_once --entrypoint sh backup -c 'ls -t /backups/*-pre-upgrade.tar.gz* 2>/dev/null | head -n 1' 2>/dev/null \
        | tail -n 1 || true)"
    name="${name##*/}"
    echo "${name:-<the newest estimator-backup-...-pre-upgrade archive: deploy/ctl.sh backups>}"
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
    local rev release
    rev="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    # The version the app reports: the release tag (v1.0.1), or how far past one (v1.0.1-3-g...).
    release="$(git -C "$ROOT" describe --tags --match 'v[0-9]*' 2>/dev/null || true)"
    APP_REVISION="$rev" APP_RELEASE="$release" compose build app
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

# Where rollback records the revision it rolled back from, so 'upgrade' does not silently
# install it again (inside .git: never committed).
rolled_back_file() {
    local p
    p="$(git -C "$ROOT" rev-parse --git-path estimator-rolled-back)"
    case "$p" in /*) echo "$p" ;; *) echo "$ROOT/$p" ;; esac
}
# The commit an image was built from (its revision label); empty when it has none.
image_revision() {
    local rev
    rev="$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$1" 2>/dev/null || true)"
    case "$rev" in ''|unknown|'<no value>') echo "" ;; *) echo "$rev" ;; esac
}
# Does commit $1 (full) match revision $2 (full or abbreviated)?
same_commit() { [ -n "$2" ] && case "$1" in "$2"*) true ;; *) false ;; esac; }

# Would 'compose up' replace the running app container (changed settings or image)? Asks
# compose itself (a dry run); when it cannot tell, assume yes.
app_would_restart() {
    local out
    [ -n "$(compose ps -q app 2>/dev/null || true)" ] || return 1
    out="$(compose --dry-run up -d --no-build --no-deps app 2>&1)" || return 0
    printf '%s\n' "$out" | grep -Eq -- '-app-[0-9]+ +Recreate'
}
# Analyses running or queued in the app (empty when it cannot say, e.g. not running).
active_jobs() {
    compose exec -T app python - 2>/dev/null <<'PY' || true
import json, urllib.request, urllib.error
try:
    body = urllib.request.urlopen("http://127.0.0.1:8000/api/health?deep=1", timeout=20).read()
except urllib.error.HTTPError as e:
    body = e.read()
jobs = (json.loads(body).get("checks", {}).get("jobs") or {}).get("data") or {}
print(int(jobs.get("running", 0)) + int(jobs.get("queued", 0)))
PY
}
# Restarting the app fails the analyses in it: stop unless --force ($1 = 1) or the operator
# says yes at the prompt. $2 names the command.
guard_running_jobs() {
    local n answer=""
    n="$(active_jobs)"
    case "$n" in ''|*[!0-9]*|0) return 0 ;; esac
    if [ "$n" = 1 ]; then
        echo "warning: 1 analysis is running or queued; '$2' restarts the app and it fails (the estimator then re-runs it)." >&2
    else
        echo "warning: $n analyses are running or queued; '$2' restarts the app and they fail (estimators then re-run them)." >&2
    fi
    [ "$1" = 1 ] && return 0
    if [ -t 0 ]; then
        read -r -p "Restart the app anyway? [y/N] " answer || true
        case "$answer" in y|Y|yes|YES) return 0 ;; esac
    fi
    die "nothing was changed: run it again when the analyses have finished (deploy/ctl.sh status shows them), or add --force"
}

# One block, parsed in full before it runs: upgrade and rollback check out other code, which
# rewrites this file while it runs.
{
cmd="${1:-help}"; shift || true
case "$cmd" in
    up)
        do_build=0 force=0 upgrade=0 services=()
        while [ $# -gt 0 ]; do
            case "$1" in
                --build) do_build=1 ;;
                --force) force=1 ;;
                --upgrade) upgrade=1 ;;
                -*) die "usage: ctl.sh up [--build] [--upgrade] [--force] [service ...]" ;;
                *) services+=("$1") ;;
            esac
            shift
        done
        if ! docker image inspect "$(image)" >/dev/null 2>&1; then
            echo "No $(image) image yet: building it from the checkout (a few minutes)."
            do_build=1
        elif is_git; then
            # 'up' applies settings; new code goes in with 'upgrade' (which backs up first and
            # keeps the old image for rollback).
            built_from="$(image_revision "$(image)")"
            head="$(git -C "$ROOT" rev-parse HEAD)"
            if [ -n "$built_from" ] && ! same_commit "$head" "$built_from"; then
                msg="the checkout is at $(current_release) but $(image) was built from $built_from"
                if [ "$upgrade" = 1 ] && [ ${#services[@]} -eq 0 ]; then
                    echo "$msg: installing the checked-out code (ctl.sh upgrade --no-checkout)."
                    up_args=(upgrade --no-checkout)
                    [ "$force" = 0 ] || up_args+=(--force)
                    exec bash "$ROOT/deploy/ctl.sh" "${up_args[@]}"
                fi
                [ "$force" = 1 ] || die "$msg: nothing was changed.
  To install the checked-out code: deploy/ctl.sh upgrade --no-checkout (backs up first, keeps the old image)
  To go back to the running code:  git checkout $built_from   (e.g. after a manual 'git pull' or a rollback)
  To start anyway: add --force"
                echo "warning: $msg (--force)" >&2
            fi
        fi
        [ "$do_build" = 0 ] || build
        with_app=1
        if [ ${#services[@]} -gt 0 ]; then
            with_app=0
            for s in "${services[@]}"; do [ "$s" = app ] && with_app=1; done
        fi
        if [ "$with_app" = 1 ] && app_would_restart; then
            guard_running_jobs "$force" "ctl.sh up"
        fi
        if [ ${#services[@]} -gt 0 ]; then
            if [ "$with_app" = 1 ]; then
                start_services --no-build --no-deps "${services[@]}"
            else
                compose up -d --no-build --no-deps "${services[@]}"
            fi
        else
            start_services --no-build --remove-orphans
        fi
        [ "$with_app" = 0 ] || wait_healthy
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
        # Asked for by hand: copied off-site even from an empty install (named ...-empty).
        run_once -e BACKUP_COPY_EMPTY=true backup estimator-backup-loop once
        ;;
    backups)
        run_once --entrypoint sh backup -c 'ls -lh /backups; echo; cat /backups/last-run.json 2>/dev/null || true'
        ;;
    offsite)
        [ -n "$(env_value RCLONE_REMOTE)" ] || die "RCLONE_REMOTE is not set in deploy/.env: there is no off-site copy"
        run_once backup estimator-backup-loop offsite
        ;;
    fetch)
        [ $# -eq 1 ] || die "usage: ctl.sh fetch <estimator-backup-YYYYMMDD-HHMMSS.tar.gz> (ctl.sh offsite lists them)"
        remote="$(env_value RCLONE_REMOTE)"
        [ -n "$remote" ] || die "RCLONE_REMOTE is not set in deploy/.env"
        run_once --entrypoint rclone backup -q copy "$remote/$1" /backups/
        ;;
    verify)
        parse_archive_args "usage: ctl.sh verify <archive name in the backups volume> [--identity <key file>]" "$@"
        run_once ${key_opts[@]+"${key_opts[@]}"} --entrypoint sh backup -c "test -f '/backups/$archive' && python scripts/backup.py verify '/backups/$archive' $(key_arg)" \
            || die "$archive did not pass the check (message above; 'deploy/ctl.sh backups' lists the archives)"
        ;;
    backup-key)
        sub="${1:-}"; shift || true
        case "$sub" in
            new)
                [ $# -le 1 ] || die "usage: ctl.sh backup-key new [<file>]"
                out="${1:-estimator-backup-key-$(date -u +%Y%m%d-%H%M%S).txt}"
                [ ! -e "$out" ] || die "$out exists: choose another file name"
                (umask 077 && run_once --entrypoint age-keygen backup > "$out") || { rm -f "$out"; die "age-keygen failed"; }
                public="$(sed -n 's/^# public key: //p' "$out")"
                [ -n "$public" ] || { rm -f "$out"; die "age-keygen gave no key"; }
                echo "Private key written to $out (readable by you only)."
                echo "  1. Store it where the business keeps its secrets (password manager, safe), in TWO places."
                echo "     Without it no encrypted backup can be restored, by anyone."
                echo "  2. Delete it from this server once stored:  shred -u $out"
                echo "  3. Add the public key to BACKUP_AGE_RECIPIENTS in deploy/.env (space separated; keep an"
                echo "     older key there until its backups have expired), then: deploy/ctl.sh up backup"
                echo
                echo "Public key: $public"
                ;;
            check)
                [ $# -eq 1 ] || die "usage: ctl.sh backup-key check <key file>"
                key="$(key_path "$1")"
                set_key_opts
                public="$(run_once "${key_opts[@]}" --entrypoint age-keygen backup -y "$KEY_IN_CONTAINER")" \
                    || die "$1 is not an age private key (AGE-SECRET-KEY-1...)"
                configured="$(env_value BACKUP_AGE_RECIPIENTS | tr ', ' '\n\n')"
                if printf '%s\n' "$configured" | grep -qx -- "$public"; then
                    echo "OK: $public is in BACKUP_AGE_RECIPIENTS: this key opens the backups made from now on."
                else
                    echo "This key's public key ($public) is NOT in BACKUP_AGE_RECIPIENTS (deploy/.env)." >&2
                    echo "It cannot open backups made now; it may still open older ones." >&2
                    exit 1
                fi
                ;;
            *) die "usage: ctl.sh backup-key new [<file>] | backup-key check <key file>" ;;
        esac
        ;;
    restore)
        parse_archive_args "usage: ctl.sh restore <archive name in the backups volume> [--identity <key file>]" "$@"
        run_once --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive not found (deploy/ctl.sh backups lists them; fetch one from off-site first)"
        if [ -n "$key" ]; then
            # A wrong key or a damaged file should cost nothing: check before stopping anything.
            echo "Checking $archive with the key ..."
            run_once "${key_opts[@]}" --entrypoint sh backup -c "python scripts/backup.py verify '/backups/$archive' $(key_arg)" \
                || die "$archive cannot be restored with this key (message above): nothing was changed"
        fi
        echo "This REPLACES all current data (projects, drawings, accounts) with $archive."
        case "$archive" in
            *-empty.tar.gz|*-empty.tar.gz.age) echo "warning: $archive is the backup of an EMPTY install (no projects, at most one account)." >&2 ;;
        esac
        answer=""
        read -r -p "Type RESTORE to continue: " answer || true
        [ "$answer" = "RESTORE" ] || die "cancelled: nothing was changed"
        echo "Safety backup of the current data first ..."
        # BACKUP_KEEP=0: this backup must not prune old archives (the one being restored may
        # be the oldest); the next nightly run prunes back to BACKUP_KEEP.
        if ! run_once -e BACKUP_KEEP=0 -e BACKUP_LABEL=pre-restore backup estimator-backup-loop once; then
            # The current data may be what is broken, so this can be overridden, but not by default.
            echo "warning: the safety backup FAILED (output above): the current data would not be kept anywhere." >&2
            answer=""
            read -r -p "Type RESTORE again to replace it without a safety backup: " answer || true
            [ "$answer" = "RESTORE" ] || die "cancelled: nothing was changed"
        fi
        run_once --entrypoint sh backup -c "test -f '/backups/$archive'" \
            || die "/backups/$archive disappeared during the safety backup: nothing was changed"
        compose stop app backup
        # As root: restore stages files inside /data (cheap renames, checks free space first); then
        # hands them back. On failure bring the site back up (the archive is verified before
        # anything is touched, so that is normally the pre-restore data).
        if ! run_once --user root ${key_opts[@]+"${key_opts[@]}"} app \
            sh -c "python scripts/backup.py restore '/backups/$archive' --force $(key_arg) && chown -R estimator:estimator /data"; then
            echo "error: restore failed; restarting the site (safety backup: see 'deploy/ctl.sh backups')" >&2
            start_services
            wait_healthy || true
            exit 1
        fi
        start_services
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
        target="" checkout=1 force=0
        while [ $# -gt 0 ]; do
            case "$1" in
                --no-checkout) checkout=0 ;;
                --force) force=1 ;;
                --pull) ;;  # older name for the default (latest release tag)
                -*) die "usage: ctl.sh upgrade [<tag>] [--no-checkout] [--force]" ;;
                *) [ -z "$target" ] || die "usage: ctl.sh upgrade [<tag>] [--no-checkout] [--force]"; target="$1" ;;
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
        if is_git && [ -f "$(rolled_back_file)" ]; then
            rolled_from="$(cut -d' ' -f1 < "$(rolled_back_file)")"
            new_ref="HEAD"
            [ -z "$target" ] || new_ref="refs/tags/$target^{commit}"
            new_commit="$(git -C "$ROOT" rev-parse "$new_ref")"
            if same_commit "$new_commit" "$rolled_from"; then
                [ "$force" = 1 ] || die "this is the version 'ctl.sh rollback' left ($rolled_from, $(cut -d' ' -f2- < "$(rolled_back_file)")): nothing was changed. Fix what made you roll back (or choose another release), then run it again with --force to install it anyway"
                echo "warning: installing $rolled_from again, which was rolled back (--force)" >&2
            fi
        fi
        guard_running_jobs "$force" "ctl.sh upgrade"
        echo "Backup before upgrading ..."
        run_once -e BACKUP_KEEP=0 -e BACKUP_LABEL=pre-upgrade backup estimator-backup-loop once || die "backup failed: not upgrading"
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
        start_services --remove-orphans
        if wait_healthy; then
            echo "Upgraded to $(current_release)."
            ! is_git || rm -f "$(rolled_back_file)"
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
        if [ "$(docker image inspect -f '{{.Id}}' "$prev")" = "$(docker image inspect -f '{{.Id}}' "$(image)" 2>/dev/null || true)" ]; then
            # Already rolled back (run twice, or an upgrade stopped before its build finished): keep the record of what was rolled back from.
            echo "$(image) already is the previous image ($prev): nothing to roll back; making sure it runs."
            start_services --no-build --remove-orphans
            wait_healthy
            exit
        fi
        # The newer version may have migrated the database: the older one cannot start on it.
        # Migrate it back with the newer image, which knows both revisions (every migration has a
        # downgrade, so the data is kept); the pre-upgrade backup is the way out if that fails.
        restore_cmd=""
        old_head="$(image_db_head "$prev")"
        db_rev="$(db_revision)"
        if [ -n "$old_head" ] && [ -n "$db_rev" ] && [ "$db_rev" != "$old_head" ]; then
            echo "The database is at revision $db_rev; the previous version knows up to $old_head: migrating it back (data kept) ..."
            compose stop app || true
            if ! run_once app python -m app.db downgrade --to "$old_head"; then
                restore_cmd="echo RESTORE | deploy/ctl.sh restore $(newest_pre_upgrade)"
                echo "warning: the database could not be migrated back to $old_head (output above)." >&2
            fi
        fi
        rolled_from="$(image_revision "$(image)")"
        docker tag "$prev" "$(image)"
        if is_git && [ -n "$rolled_from" ]; then
            echo "$rolled_from $(date -u +%Y-%m-%dT%H:%MZ)" > "$(rolled_back_file)"
        fi
        start_services --no-build --remove-orphans
        if ! wait_healthy; then
            [ -n "$restore_cmd" ] || restore_cmd="echo RESTORE | deploy/ctl.sh restore $(newest_pre_upgrade)"
            echo "error: the previous version is not healthy (logs above). To bring it back with the data from" \
                 "before the upgrade (what was done since is lost):" >&2
            echo "  $restore_cmd" >&2
            exit 1
        fi
        if [ -n "$restore_cmd" ]; then
            echo "warning: the database was not migrated back; if something is wrong, restore the data from before the upgrade:" >&2
            echo "  $restore_cmd" >&2
        fi
        echo "Rolled back."
        echo "'ctl.sh up' keeps this version; 'ctl.sh upgrade' will not install ${rolled_from:-the rolled-back version} again without --force."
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
