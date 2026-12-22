#!/usr/bin/env bash
# Delete what provision.sh built (task T02): the watchdog service, both containers with all
# shop data, the network, the event database and the backups. This cannot be undone.
# LXD itself and the code in /opt/omega stay, so provision.sh can build it again.
#
#   sudo bash provision/teardown.sh          # asks first
#   sudo bash provision/teardown.sh --yes
set -euo pipefail

APP_DIR=/opt/omega

[ "$(id -u)" -eq 0 ] || { echo "ERROR: run this with sudo" >&2; exit 1; }

if [ "${1:-}" != "--yes" ]; then
  read -r -p "Delete containers web and db, all orders, incidents and backups? [y/N] " answer
  [[ "$answer" =~ ^[Yy]$ ]] || { echo "Nothing deleted"; exit 1; }
fi

# First the watchdog, or it would restore the containers from a backup
systemctl disable --now omega-watchdog 2>/dev/null || true
rm -f /etc/systemd/system/omega-watchdog.service
systemctl daemon-reload

if command -v lxc >/dev/null; then
  for name in web db; do
    if lxc info "$name" >/dev/null 2>&1; then lxc delete "$name" --force; fi
  done
  if lxc network show omegabr0 >/dev/null 2>&1; then lxc network delete omegabr0; fi
fi

rm -f "$APP_DIR"/omega.db "$APP_DIR"/omega.db-*
rm -rf "$APP_DIR/backups"
echo "Everything deleted. Build it again with: sudo bash provision/provision.sh"
