#!/bin/bash
# First start of an empty database volume only: least-privilege roles, then their generated passwords.
set -euo pipefail
psql=(psql -X -q -v ON_ERROR_STOP=1 -U postgres -d postgres)
"${psql[@]}" -v db=digiyatra -v migrator=dy_migrator -v runtime=dy_runtime -v sync=dy_sync -v harden_cluster=1 \
  -f "${DY_BOOTSTRAP_SQL:-/opt/digiyatra/bootstrap.sql}" >/dev/null
# Read from the environment inside psql, so the passwords are never in a process list or a server log.
"${psql[@]}" >/dev/null <<'SQL'
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET password_encryption = 'scram-sha-256';
\getenv m DY_MIGRATOR_PASSWORD
\getenv r DY_RUNTIME_PASSWORD
\getenv s DY_SYNC_PASSWORD
ALTER ROLE dy_migrator PASSWORD :'m';
ALTER ROLE dy_runtime PASSWORD :'r';
ALTER ROLE dy_sync PASSWORD :'s';
SQL
# The superuser is reachable only from inside this container, never over the network.
sed -i '1i host all postgres all reject' "$PGDATA/pg_hba.conf"
echo "digiyatra: roles and database created"
