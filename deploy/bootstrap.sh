#!/usr/bin/env bash
# One-command install of Estimator on a fresh Ubuntu 22.04 / 24.04 server.
#
#   sudo deploy/bootstrap.sh --domain takeoff.example.com --email ops@example.com \
#        --admin you@example.com [--admin-name "Your Name"] [--no-firewall] [--no-swap]
#
# Run it from the source checkout on the server (e.g. /opt/estimator). Before running:
# point the domain's DNS A (and AAAA) record at this server. It then:
#   1. installs Docker Engine + Compose from Docker's apt repository, unattended security
#      updates, and (unless --no-firewall) a ufw firewall allowing only SSH, 80 and 443;
#   2. adds a 4 GB swap file when the server has 8 GB RAM or less and no swap (--no-swap skips):
#      two large sets analysed at once can fill the app's 6 GB limit (docs/OPERATIONS.md › Capacity);
#   3. writes deploy/.env (domain, e-mail, first admin with a random password, a random
#      health-check token) and deploy/.env.backup (off-site bucket keys, empty), readable by
#      root only. Existing files are kept;
#   4. builds the image and starts app + Caddy (HTTPS) + nightly backups;
#   5. waits until the site answers over HTTPS, checks the admin account was created, prints
#      its password ONCE and removes it from deploy/.env.
# Re-running it is safe, also after a 'git pull' (the new code is installed as by
# 'deploy/ctl.sh upgrade --no-checkout'). Details and the manual route: deploy/README.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/deploy/.env"
DOMAIN="" EMAIL="" ADMIN="" ADMIN_NAME="Administrator" FIREWALL=1 SWAP=1

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
die() { echo "error: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --domain) DOMAIN="${2:-}"; shift 2 ;;
        --email) EMAIL="${2:-}"; shift 2 ;;
        --admin) ADMIN="${2:-}"; shift 2 ;;
        --admin-name) ADMIN_NAME="${2:-}"; shift 2 ;;
        --no-firewall) FIREWALL=0; shift ;;
        --no-swap) SWAP=0; shift ;;
        -h|--help) usage 0 ;;
        *) echo "unknown option: $1" >&2; usage 2 ;;
    esac
done

[ "$(id -u)" -eq 0 ] || die "run as root (sudo deploy/bootstrap.sh ...)"
[ -f "$ROOT/docker-compose.prod.yml" ] || die "run from the Estimator source checkout"
if [ ! -f "$ENV_FILE" ]; then
    if [ -z "$DOMAIN" ] || [ -z "$EMAIL" ] || [ -z "$ADMIN" ]; then usage 2; fi
    [[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || die "--domain must be a host name like takeoff.example.com"
    [[ "$EMAIL" == *@* ]] || die "--email must be an e-mail address"
    # The app's own rule (app/auth/service.py): a bad address would stop the app at start-up.
    [[ "$ADMIN" =~ ^[^@[:space:]]{1,64}@[^@[:space:]]+\.[^@[:space:]]+$ ]] \
        || die "--admin must be an e-mail address like you@example.com"
fi
# shellcheck source=/dev/null
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || echo "warning: tested on Ubuntu 22.04/24.04; this is ${PRETTY_NAME:-unknown}" >&2

step "System packages and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg openssl ufw unattended-upgrades dnsutils
dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    step "Docker Engine and Compose (Docker's apt repository)"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker >/dev/null

if [ "$FIREWALL" -eq 1 ]; then
    step "Firewall: SSH, HTTP and HTTPS only"
    ufw allow OpenSSH >/dev/null
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
    ufw allow 443/udp >/dev/null
    ufw --force enable >/dev/null
    ufw status | sed 's/^/    /'
fi

# Rounded (an "8 GB" server reports ~7.6 GiB of MemTotal). 8 GB servers get swap too: two
# large drawing sets analysed at once took the app to its 6 GB limit in the capacity test.
mem_gb=$(awk '/MemTotal/ {printf "%d", $2 / 1024 / 1024 + 0.5}' /proc/meminfo)
if [ "$SWAP" -eq 1 ] && [ "$mem_gb" -le 8 ] && [ -z "$(swapon --show --noheadings 2>/dev/null)" ]; then
    step "4 GB swap file (server has ${mem_gb} GB RAM)"
    if systemd-detect-virt --container --quiet 2>/dev/null; then
        # Swap of a container (LXC, OpenVZ) is set by the host, not inside it.
        echo "warning: this server is a container: no swap file added (ask the provider for swap, or use WORKERS=1)" >&2
    elif [ -e /swapfile ]; then
        echo "warning: /swapfile exists but is not in use: left alone, no swap added (turn it on with 'swapon /swapfile')" >&2
    elif fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
        grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    else
        # Not fatal: the install goes on without swap, and fstab never names a broken file.
        rm -f /swapfile
        echo "warning: could not add a swap file (the file system or host does not allow it): continuing without swap; use WORKERS=1 (docs/OPERATIONS.md section 9)" >&2
    fi
fi

FIRST_RUN=0
if [ ! -f "$ENV_FILE" ]; then
    step "Writing deploy/.env"
    FIRST_RUN=1
    password="$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-20)"
    token="$(openssl rand -hex 24)"
    cp "$ROOT/deploy/env.example" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    set_var() {  # key value (value must not contain '|'; '&' and '\' are escaped for sed)
        local v; v="$(printf '%s' "$2" | sed 's/[\\&]/\\&/g')"
        if grep -q "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$v|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi
    }
    set_var DOMAIN "$DOMAIN"
    set_var ACME_EMAIL "$EMAIL"
    set_var ADMIN_EMAIL "$ADMIN"
    set_var ADMIN_NAME "$ADMIN_NAME"
    set_var ADMIN_PASSWORD "$password"
    set_var HEALTH_TOKEN "$token"
else
    echo "deploy/.env exists: keeping it"
    DOMAIN="$(sed -n 's/^DOMAIN=//p' "$ENV_FILE" | tail -n 1)"
    # A first run that stopped early (build or start failed) left the admin password in
    # deploy/.env: finish that job now (check the account, print the sign-in, remove it).
    password="$(sed -n 's/^ADMIN_PASSWORD=//p' "$ENV_FILE" | tail -n 1)"
    if [ -n "$password" ]; then
        FIRST_RUN=1
        ADMIN="$(sed -n 's/^ADMIN_EMAIL=//p' "$ENV_FILE" | tail -n 1)"
    fi
fi
if [ ! -f "$ROOT/deploy/.env.backup" ]; then
    # Off-site bucket keys and the heartbeat URL: loaded by the backup service only.
    (umask 077 && cp "$ROOT/deploy/env.backup.example" "$ROOT/deploy/.env.backup")
fi

step "Checking DNS for $DOMAIN"
public_ip="$(curl -fsS -4 --max-time 5 https://api.ipify.org 2>/dev/null || true)"
resolved="$(dig +short A "$DOMAIN" | tail -n 1 || true)"
if [ -n "$public_ip" ] && [ "$resolved" != "$public_ip" ]; then
    echo "warning: $DOMAIN resolves to '${resolved:-nothing}', this server is $public_ip." >&2
    echo "         HTTPS certificates will fail until DNS points here (Caddy keeps retrying)." >&2
fi

step "Building and starting (first build takes a few minutes)"
# Run again after a 'git pull': the new code is installed the way an upgrade does it (backup
# first, the old image kept for rollback) instead of 'up' refusing it.
"$ROOT/deploy/ctl.sh" up --upgrade

step "Waiting for https://$DOMAIN"
ok=0
for _ in $(seq 1 36); do
    if curl -fsS --max-time 10 "https://$DOMAIN/api/health" >/dev/null 2>&1; then ok=1; break; fi
    sleep 5
done

if [ "$FIRST_RUN" -eq 1 ]; then
    # Only once the admin account really exists: then don't leave its password on disk.
    if ! "$ROOT/deploy/ctl.sh" compose exec -T app python -c \
        "import sys; from app.auth.service import auth_mode; sys.exit(auth_mode() != 'accounts')"; then
        echo "error: the admin account was not created; ADMIN_PASSWORD is still in deploy/.env." >&2
        echo "       See why with: deploy/ctl.sh logs app" >&2
        exit 1
    fi
    sed -i "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=|" "$ENV_FILE"
fi

echo
if [ "$ok" -eq 1 ]; then
    echo "Estimator is up: https://$DOMAIN"
else
    echo "The app is running, but https://$DOMAIN did not answer yet (DNS or certificate still pending)."
    echo "Check: deploy/ctl.sh logs caddy"
fi
if [ "$FIRST_RUN" -eq 1 ]; then
    cat <<EOF

  Sign in as:      $ADMIN
  Password:        $password      (shown once: change it after signing in)
  Health token:    $(sed -n 's/^HEALTH_TOKEN=//p' "$ENV_FILE")  (in deploy/.env)

Next steps (deploy/README.md):
  * off-site backups: set RCLONE_REMOTE in deploy/.env and the bucket keys (RCLONE_CONFIG_OFFSITE_*)
                      in deploy/.env.backup, then deploy/ctl.sh up backup
  * uptime monitor:   https://$DOMAIN/api/health?deep=1  (alert on non-200)
  * status:           deploy/ctl.sh status
EOF
fi
