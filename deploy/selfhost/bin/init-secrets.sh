#!/bin/bash
# Generate the deployment's own passwords. Run once, as root. Never overwrites and never prints a value.
set -euo pipefail
umask 077
DIR=${DY_SECRETS_DIR:-$(cd "$(dirname "$0")/.." && pwd -P)/secrets}
mkdir "$DIR" || { echo "Nothing changed: the secrets directory already exists or cannot be created." >&2; exit 1; }
cd "$DIR"
new() { openssl rand -hex 32; }
m=$(new) r=$(new) s=$(new) proxy=$(new)
printf 'POSTGRES_PASSWORD=%s\nDY_MIGRATOR_PASSWORD=%s\nDY_RUNTIME_PASSWORD=%s\nDY_SYNC_PASSWORD=%s\n' "$(new)" "$m" "$r" "$s" >db.env
printf 'MIGRATION_DATABASE_URL=postgresql://dy_migrator:%s@db:5432/digiyatra\n' "$m" >migrate.env
printf 'DATABASE_URL=postgresql://dy_sync:%s@db:5432/digiyatra\n' "$s" >sync.env
printf 'PROXY_SHARED_SECRET=%s\n' "$proxy" >frontend.env
printf 'DATABASE_URL=postgresql://dy_runtime:%s@db:5432/digiyatra\nPROXY_SHARED_SECRET=%s\n' "$r" "$proxy" >backend.env
new >backup.pass
echo "Created $DIR (owner $(id -un), mode 700). Next: set-provider-key.sh for each AI provider."
