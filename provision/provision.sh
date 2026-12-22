#!/usr/bin/env bash
# Build everything on a fresh Ubuntu 24.04 VM (task T02). Safe to run again: it keeps
# existing containers and shop data, and updates the code and settings.
#
#   sudo bash provision/provision.sh
#   sudo DB_PASSWORD=secret bash provision/provision.sh    # default: omega (demo only)
#
# Result: containers `db` (10.10.10.20) and `web` (10.10.10.10) on bridge omegabr0,
# the project in /opt/omega, and the watchdog running as a systemd service.
set -euo pipefail

BRIDGE=omegabr0
BRIDGE_ADDR=10.10.10.1/24
DB_IP=10.10.10.20
WEB_IP=10.10.10.10
IMAGE=ubuntu:24.04
MEMORY=512MB
APP_DIR=/opt/omega                 # omega-watchdog.service expects the project here
DB_PASSWORD="${DB_PASSWORD:-omega}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APT=(env DEBIAN_FRONTEND=noninteractive apt-get -qq -o Acquire::Retries=3 -o DPkg::Lock::Timeout=300)

say() { echo; echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run this with sudo"
[[ "$DB_PASSWORD" =~ ^[A-Za-z0-9_.-]+$ ]] || die "DB_PASSWORD may only contain letters, digits and _ . -"
cd /
# `lxc init` reads settings from stdin if that is not a terminal, and would wait forever
# when the script is started by another program. Nothing here needs input.
exec </dev/null

# ---------------------------------------------------------------- host

install_host() {
  say "Host packages"
  "${APT[@]}" update
  "${APT[@]}" install -y python3-pip curl iputils-ping rsync >/dev/null
  snap list lxd >/dev/null 2>&1 || snap install lxd
  lxd waitready --timeout=120
  if [ -z "$(lxc storage list -f csv)" ]; then
    lxd init --auto
  fi
}

install_project() {
  say "Project in $APP_DIR"
  mkdir -p "$APP_DIR"
  if [ "$REPO" != "$APP_DIR" ]; then
    # --delete removes old code; excluded files (database, backups, keys) are never touched
    rsync -r --delete --exclude .git --exclude 'omega.db*' --exclude backups --exclude .env \
      --exclude .venv --exclude venv --exclude __pycache__ --exclude .requirements.sha \
      "$REPO/" "$APP_DIR/"
  fi
  # This VM is only for this project, so we install into the system Python that the
  # watchdog service uses. --ignore-installed: pip cannot replace Ubuntu's own packages.
  local sha
  sha="$(sha256sum < "$APP_DIR/requirements.txt")"
  if [ "$(cat "$APP_DIR/.requirements.sha" 2>/dev/null)" != "$sha" ]; then
    python3 -m pip install -q --root-user-action=ignore --break-system-packages --ignore-installed \
      -r "$APP_DIR/requirements.txt"
    echo "$sha" > "$APP_DIR/.requirements.sha"
  fi
}

# ---------------------------------------------------------------- containers

create_network() {
  say "Network $BRIDGE ($BRIDGE_ADDR)"
  lxc network show "$BRIDGE" >/dev/null 2>&1 ||
    lxc network create "$BRIDGE" ipv4.address="$BRIDGE_ADDR" ipv4.nat=true ipv6.address=none
}

create_container() {   # name ip
  local name=$1 ip=$2
  say "Container $name ($ip)"
  if ! lxc info "$name" >/dev/null 2>&1; then
    lxc init "$IMAGE" "$name" -c limits.memory="$MEMORY"
    # The IP is set on the container itself, so it survives a backup and restore
    lxc config device add "$name" eth0 nic network="$BRIDGE" name=eth0 ipv4.address="$ip"
  fi
  [ "$(lxc list "^$name\$" -f csv -c s)" = RUNNING ] || lxc start "$name"
}

prepare_container() {  # name: wait for first boot, then stop background jobs
  local name=$1
  lxc exec "$name" -- cloud-init status --wait >/dev/null || true   # exit 2 = done with warnings
  # Automatic updates would fill the memory limit and look like a leak to the watchdog
  lxc exec "$name" -- systemctl disable --now --quiet \
    apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service || true
}

copy_dir() {           # source-dir container target-dir (replaces the target)
  lxc exec "$2" -- sh -c 'rm -rf "$1" && mkdir -p "$1"' sh "$3"
  tar -C "$1" --exclude __pycache__ -cf - . |
    lxc exec "$2" -- tar -xf - -C "$3" --no-same-owner --no-same-permissions
}

setup_db() {
  prepare_container db
  lxc exec db -- "${APT[@]}" update
  lxc exec db -- "${APT[@]}" install -y postgresql >/dev/null
  copy_dir "$APP_DIR/db" db /opt/omega-db
  lxc exec db --env DB_PASSWORD="$DB_PASSWORD" -- bash /opt/omega-db/setup.sh
}

setup_web() {
  prepare_container web
  lxc exec web -- "${APT[@]}" update
  lxc exec web -- "${APT[@]}" install -y python3-flask python3-psycopg >/dev/null
  copy_dir "$APP_DIR/shop" web /opt/shop
  printf 'DB_HOST=%s\nDB_PASSWORD=%s\n' "$DB_IP" "$DB_PASSWORD" |
    lxc exec web -- sh -c 'umask 077; cat > /etc/omega-shop.env'
  lxc exec web -- cp /opt/shop/shop.service /etc/systemd/system/shop.service
  lxc exec web -- systemctl daemon-reload
  lxc exec web -- systemctl enable --quiet shop
}

wait_ready() {
  local url="http://$WEB_IP:8080/ready"
  for _ in $(seq 60); do
    if curl -fsS -m 5 "$url" 2>/dev/null; then echo; return 0; fi
    sleep 1
  done
  die "$url did not answer. Look at: lxc exec web -- journalctl -u shop -n 50"
}

# ---------------------------------------------------------------- main

# On a second run the watchdog would "repair" what we are changing
systemctl stop omega-watchdog 2>/dev/null || true

install_host
install_project
create_network
create_container db "$DB_IP"
create_container web "$WEB_IP"

say "Installing PostgreSQL and the shop (a few minutes)"
setup_db & db_job=$!
setup_web & web_job=$!
failed=""
wait "$db_job" || failed="db"
wait "$web_job" || failed="$failed web"
[ -z "$failed" ] || die "setup failed in: $failed. See the messages above; you can run this script again"

# A restart drops the file cache left by apt, which counts as used memory,
# and proves that both services start by themselves
say "Restarting both containers"
lxc restart db web
wait_ready

say "Watchdog service"
cp "$APP_DIR/provision/omega-watchdog.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet omega-watchdog
systemctl restart omega-watchdog

say "Done"
lxc list
echo "Shop:     http://$WEB_IP:8080"
echo "Watchdog: journalctl -u omega-watchdog -f"
