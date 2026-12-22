#!/usr/bin/env bash
# Configure PostgreSQL inside the `db` container (task T04; called by provision.sh, T02).
# Run as root, with PostgreSQL 16 already installed. Safe to run more than once.
#
#   bash setup.sh                      # needs schema.sql and seed.sql in the same folder
#   DB_PASSWORD=secret bash setup.sh   # the default password is for the demo only
set -euo pipefail

DB_ALLOW="${DB_ALLOW:-10.10.10.0/24}"      # who may connect over the network
export DB_PASSWORD="${DB_PASSWORD:-omega}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd /    # the postgres user may not be allowed to read the current folder

psql_admin() { runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qAt "$@"; }

wait_ready() {
  for _ in $(seq 30); do
    if runuser -u postgres -- pg_isready -q; then return 0; fi
    sleep 1
  done
  echo "PostgreSQL did not become ready" >&2
  return 1
}

service postgresql start
wait_ready

# --- user and database `omega`
psql_admin <<'SQL'
\getenv pw DB_PASSWORD
SELECT 'CREATE ROLE omega LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'omega') \gexec
ALTER ROLE omega PASSWORD :'pw';
SELECT 'CREATE DATABASE omega OWNER omega' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'omega') \gexec
SQL

# --- tables and products, created as `omega` so it owns them
{ echo 'SET ROLE omega; SET client_min_messages = warning;'; cat "$HERE/schema.sql" "$HERE/seed.sql"; } \
  | psql_admin -1 -d omega

# --- listen on the container network
HBA="$(psql_admin -c 'SHOW hba_file')"
LINE="host omega omega $DB_ALLOW scram-sha-256"
grep -qxF "$LINE" "$HBA" || echo "$LINE" >> "$HBA"
psql_admin -c "ALTER SYSTEM SET listen_addresses = '*'"
service postgresql restart    # listen_addresses needs a restart, not a reload
wait_ready

echo "db ready: $(psql_admin -d omega -c 'SELECT count(*) FROM products') products, open to $DB_ALLOW"
