#!/bin/bash
# Prove that a backup restores: into a throwaway PostgreSQL container without network, never into the live database.
#   restore-check.sh [digiyatra-….dump.gpg]     (default: the newest)
set -euo pipefail
umask 077
HERE=$(cd "$(dirname "$0")/.." && pwd -P)
SECRETS=${DY_SECRETS_DIR:-$HERE/secrets}; OUT=${DY_BACKUP_DIR:-$HERE/backups}
file=${1:-$(find "$OUT" -name 'digiyatra-*.dump.gpg' | sort | tail -1)}
image=$(sed -n 's/^ *image: \(postgres:.*\)$/\1/p' "$HERE/compose.yaml")
SQL="SELECT (SELECT version_num FROM alembic_version), (SELECT count(*) FROM official_record), (SELECT count(*) FROM knowledge_revision),
 (SELECT count(*) FROM admin_users), (SELECT digest FROM knowledge_publication WHERE status = 'active')"
(cd "$(dirname "$file")" && sha256sum --quiet -c "$(basename "$file" .dump.gpg).sha256")
trap 'docker stop digiyatra-restore-check >/dev/null 2>&1 || true' EXIT   # started with --rm, data on tmpfs only
docker run -d --rm --name digiyatra-restore-check --network none --memory 512m --cpus 0.5 -e POSTGRES_HOST_AUTH_METHOD=trust \
  --tmpfs /var/lib/postgresql/data "$image" >/dev/null
tmp() { docker exec -i digiyatra-restore-check "$@"; }
for _ in $(seq 60); do tmp pg_isready -q -h 127.0.0.1 -U postgres && break; sleep 1; done
tmp createdb -U postgres restored
gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$SECRETS/backup.pass" --decrypt "$file" |
  tmp pg_restore -U postgres -d restored --no-owner --no-privileges --exit-on-error
restored=$(tmp psql -X -At -U postgres -d restored -c "$SQL")
current=$(docker compose -f "$HERE/compose.yaml" exec -T db psql -X -At -U postgres -d digiyatra -c "$SQL")
echo "restored: $restored"; echo "live:     $current"
if [ -n "$restored" ] && [ "$restored" = "$current" ]; then echo "restore check ok"; else
  echo "DIFFERENT: expected only if knowledge or administrators changed after this backup" >&2; exit 1; fi
