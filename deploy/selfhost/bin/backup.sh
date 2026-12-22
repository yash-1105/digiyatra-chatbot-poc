#!/bin/bash
# Encrypted backup of the Digi Yatra database and approved corpus. Run as root, daily.
# It never deletes anything: old backups are counted, and removing them is an operator decision (see the runbook).
set -euo pipefail
umask 077
HERE=$(cd "$(dirname "$0")/.." && pwd -P)
SECRETS=${DY_SECRETS_DIR:-$HERE/secrets}; OUT=${DY_BACKUP_DIR:-$HERE/backups}
mkdir -p "$OUT"
exec 9>"$OUT/.lock"; flock -n 9 || { echo "another backup is running" >&2; exit 1; }
name=digiyatra-$(date -u +%Y%m%dT%H%M%SZ)
seal() { gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$SECRETS/backup.pass" --symmetric --cipher-algo AES256 -o "$1"; }
# Fixed ".partial" names: a failed run leaves at most these two files, and the next run overwrites them.
docker compose -f "$HERE/compose.yaml" exec -T db pg_dump -U postgres -Fc digiyatra | seal "$OUT/db.partial"
tar -C "$HERE/../../knowledge" -cf - deploy | seal "$OUT/corpus.partial"
[ "$(stat -c %s "$OUT/db.partial")" -gt 2000 ] || { echo "backup is implausibly small; not kept" >&2; exit 1; }
mv "$OUT/corpus.partial" "$OUT/$name.corpus.tar.gpg"
mv "$OUT/db.partial" "$OUT/$name.dump.gpg"
(cd "$OUT" && sha256sum "$name.corpus.tar.gpg" "$name.dump.gpg" >"$name.sha256")
echo "backup ok: $OUT/$name.dump.gpg ($(find "$OUT" -name '*.dump.gpg' | wc -l) kept, $(du -sh "$OUT" | cut -f1))"
