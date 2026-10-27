#!/usr/bin/env bash
# The CI checks on this machine, so GitHub Actions minutes are not needed for every change.
#
#   scripts/ci_local.sh            everything: backend, postgres, accuracy, frontend, licences, audit, docker
#   scripts/ci_local.sh backend frontend     only the named jobs
#
# audit: known vulnerabilities in the dependencies. pip-audit (backend/requirements-dev.txt;
# PIP_AUDIT overrides the command) on the Python requirements the image and the tests install,
# and `npm audit` on the web app: high or critical in what the built app ships fails, the full
# report (build and test tooling too) is printed for information.
#
# Same commands as .github/workflows/ci.yml. The postgres and docker jobs need Docker running
# (skipped with a note otherwise); shellcheck runs when it is installed. Run from anywhere; `make ci`.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/backend/.venv/bin/python"
JOBS=("$@")
[ ${#JOBS[@]} -eq 0 ] && JOBS=(backend postgres accuracy frontend licences audit docker)

export LLM_DISABLED=1 ANTHROPIC_API_KEY="" PYTHONUNBUFFERED=1 OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"

declare -a RESULTS=()
FAILED=0
run() {  # run <job> <command...>
  local job=$1; shift
  local start=$SECONDS
  echo; echo "=== $job ==="
  if "$@"; then RESULTS+=("ok      $job ($((SECONDS - start)) s)")
  else RESULTS+=("FAILED  $job ($((SECONDS - start)) s)"); FAILED=1; fi
}
skip() { RESULTS+=("skipped $1 ($2)"); }
have_docker() { docker info >/dev/null 2>&1; }

dwg_converter() {  # build tools/dwg2dxf for this machine when missing or older than its sources
  local rid exe
  rid=$("$PY" -c 'from app.pipeline.dwg_convert import runtime_id; print(runtime_id() or "")' 2>/dev/null) || rid=""
  [ -n "$rid" ] || return 0
  exe="$ROOT/tools/dwg2dxf/out/$rid/estimator-dwg2dxf"
  if [ ! -x "$exe" ] || [ -n "$(find "$ROOT/tools/dwg2dxf" -maxdepth 1 -newer "$exe" \( -name '*.cs' -o -name '*.csproj' -o -name packages.lock.json \))" ]; then
    if command -v dotnet >/dev/null || have_docker; then
      "$ROOT/tools/dwg2dxf/build.sh" "$rid" >/dev/null || echo "(DWG converter build failed: its tests skip)"
    else
      echo "(no .NET SDK or Docker: the DWG converter tests skip)"
    fi
  fi
}

backend_job() {
  (cd "$ROOT/backend" && dwg_converter)
  if grep -rnE '^\s*(import (fitz|pymupdf)|from (fitz|pymupdf)\b)' "$ROOT"/backend/{app,tests,scripts}; then
    echo "PyMuPDF (AGPL) must not be imported; use app.pipeline.pdf_engine (PDFium)"; return 1
  fi
  (cd "$ROOT/backend" && "$PY" -m pytest -o addopts="" -q -p no:cacheprovider -o faulthandler_timeout=240)
}

postgres_job() {
  local name="estimator-ci-pg-$$" port=55433 ok=1
  docker run -d --rm --name "$name" -e POSTGRES_USER=estimator -e POSTGRES_PASSWORD=pgtest \
    -e POSTGRES_DB=estimator -p "127.0.0.1:$port:5432" postgres:17-alpine >/dev/null || return 1
  for _ in $(seq 1 60); do docker exec "$name" pg_isready -U estimator >/dev/null 2>&1 && break; sleep 1; done
  (cd "$ROOT/backend" && TEST_POSTGRES_URL="postgresql+psycopg://estimator:pgtest@127.0.0.1:$port/estimator" \
    "$PY" -m pytest -o addopts="" -q -p no:cacheprovider -p tests.postgres_plugin \
    tests/test_migrations.py tests/test_auth.py tests/test_history_admin.py tests/test_password_rules.py tests/test_quotas.py) || ok=0
  docker stop "$name" >/dev/null 2>&1
  [ $ok = 1 ]
}

accuracy_job() { "$PY" "$ROOT/backend/scripts/check_accuracy.py"; }

frontend_job() {
  (cd "$ROOT/frontend" && npm run typecheck && npm run lint && npm run test && npm run build)
}

licences_job() {
  (cd "$ROOT" && "$PY" scripts/generate_licenses.py --check) || return 1
  # The version in the code matches a release tag on this commit (and the web app's).
  (cd "$ROOT" && "$PY" scripts/check_release.py)
}

audit_job() {
  local pip_audit=${PIP_AUDIT:-"$PY -m pip_audit"} ok=1
  if ! $pip_audit --version >/dev/null 2>&1; then
    echo "pip-audit is not installed: $PY -m pip install -r backend/requirements-dev.txt"; return 1
  fi
  (cd "$ROOT/backend" && $pip_audit --progress-spinner off \
    -r requirements-dev.txt -r requirements-postgres.txt -r requirements-monitoring.txt) || ok=0
  (cd "$ROOT/frontend" && npm audit --omit=dev --audit-level=high) || ok=0
  echo "--- full npm audit, build and test tooling included (information only) ---"
  (cd "$ROOT/frontend" && npm audit) || true
  [ $ok = 1 ]
}

docker_job() {
  (
    set -e
    cd "$ROOT"
    if command -v shellcheck >/dev/null; then shellcheck -x deploy/*.sh deploy/backup/*.sh
    else echo "(shellcheck not installed: shell scripts not linted)"; fi
    tmp_env=$(mktemp); cp deploy/env.example "$tmp_env"
    docker compose --env-file "$tmp_env" -f docker-compose.prod.yml config --quiet
    COMPOSE_PROFILES=postgres docker compose --env-file "$tmp_env" -f docker-compose.prod.yml config --quiet
    docker compose -f docker-compose.yml config --quiet
    rm -f "$tmp_env"
    docker run --rm -e DOMAIN=takeoff.example.com -e ACME_EMAIL=ops@example.com \
      -v "$PWD/deploy/caddy/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2.11.7-alpine \
      caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    docker build -q -t estimator:ci-local --build-arg APP_REVISION="$(git rev-parse HEAD)" \
      --build-arg APP_RELEASE="$(git describe --tags --match 'v[0-9]*' 2>/dev/null || true)" . >/dev/null
    name="estimator-ci-smoke-$$"
    docker run -d --rm --name "$name" -e ALLOWED_HOSTS=localhost,127.0.0.1 -e LLM_DISABLED=1 estimator:ci-local >/dev/null
    trap 'docker stop "$name" >/dev/null 2>&1' EXIT
    for _ in $(seq 1 30); do
      docker exec "$name" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" 2>/dev/null && break
      sleep 2
    done
    docker exec "$name" python -c "import json, urllib.request; r = json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/health?deep=1', timeout=20)); assert r['checks']['database']['status'] == 'ok' and r['checks']['ocr']['status'] == 'ok', r; print('image healthy')"
    # Encrypted backups: age is in the image; a key pair, an encrypted backup, a check with the key.
    docker exec "$name" sh -c 'age-keygen -o /tmp/key.txt 2>/dev/null && BACKUP_AGE_RECIPIENTS="$(age-keygen -y /tmp/key.txt)" python scripts/backup.py backup --out /tmp/e --verify >/dev/null && python scripts/backup.py verify /tmp/e/estimator-backup-*.tar.gz.age --identity /tmp/key.txt'
    docker exec "$name" python -m app.pipeline.dwg_convert --self-check
    "$PY" scripts/generate_licenses.py --check-image estimator:ci-local
  )
}

for job in "${JOBS[@]}"; do
  case $job in
    backend)  run backend backend_job ;;
    postgres) if have_docker; then run postgres postgres_job; else skip postgres "Docker is not running"; fi ;;
    accuracy) run accuracy accuracy_job ;;
    frontend) run frontend frontend_job ;;
    licences) run licences licences_job ;;
    audit)    run audit audit_job ;;
    docker)   if have_docker; then run docker docker_job; else skip docker "Docker is not running"; fi ;;
    *) echo "unknown job: $job (backend postgres accuracy frontend licences audit docker)"; exit 2 ;;
  esac
done

echo; echo "=== summary ==="
printf '%s\n' "${RESULTS[@]}"
exit $FAILED
