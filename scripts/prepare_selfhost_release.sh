#!/bin/sh
# Prepare the self-hosted release from the current commit. Needs no privileges and starts nothing.
#   scripts/prepare_selfhost_release.sh chat.example.in
# Writes .cache/railway-context (audited backend context), .cache/selfhost/<commit>/frontend and
# deploy/selfhost/.env (release, public host and non-secret switches only).
set -eu
cd "$(dirname "$0")/.."
umask 077
ENV=deploy/selfhost/.env
HOST=${1:-$(sed -n 's/^DY_PUBLIC_HOST=//p' "$ENV" 2>/dev/null || true)}
printf '%s' "$HOST" | grep -Eq '^[a-z0-9-]+(\.[a-z0-9-]+)+$' || { echo "usage: $0 <public host name>" >&2; exit 2; }
if [ -n "$(git status --porcelain -- backend frontend deploy scripts .dockerignore)" ]; then
  echo "Commit or stash changes first: a release is always built from a commit." >&2; exit 1
fi
REL=$(git rev-parse --short=12 HEAD)
scripts/make_railway_context.sh
if [ ! -d ".cache/selfhost/$REL/frontend" ]; then
  mkdir -p ".cache/selfhost/$REL"
  git archive HEAD frontend | tar -x -C ".cache/selfhost/$REL"
fi
touch "$ENV"
{ grep -vE '^(DY_RELEASE|DY_PUBLIC_HOST)=' "$ENV" || true; echo "DY_RELEASE=$REL"; echo "DY_PUBLIC_HOST=$HOST"; } >"$ENV.new"
mv "$ENV.new" "$ENV"
echo "Release $REL for https://$HOST is ready to build."

# One package for root. It is installed in a folder that only root can write to, so that no unprivileged account can
# change what root executes or builds later. It has the same layout as the repository.
OUT=.cache/selfhost/package
rm -rf -- "$OUT"
mkdir -p "$OUT/backend/deploy/postgres" "$OUT/.cache/selfhost/$REL"
git archive HEAD deploy/selfhost backend/deploy/postgres/bootstrap.sql | tar -x -C "$OUT"
cp "$ENV" "$OUT/deploy/selfhost/.env"
cp -R .cache/railway-context "$OUT/.cache/"
cp -R .cache/railway-context/knowledge "$OUT/knowledge"   # for bin/backup.sh
cp -R ".cache/selfhost/$REL/frontend" "$OUT/.cache/selfhost/$REL/"
[ ! -f .cache/selfhost/neighbours.txt ] || cp .cache/selfhost/neighbours.txt "$OUT/.cache/selfhost/"
if find "$OUT" -type l -o -name 'secrets' -o -name '*.pem' -o -name '.env.local' | grep -q .; then
  echo "Unexpected link or private file in the package" >&2; exit 1
fi
chmod -R u=rwX,go=rX "$OUT"   # PostgreSQL's own user must read its two mounted set-up files
tar --owner=0 --group=0 -czf ".cache/selfhost/digiyatra-$REL.tar.gz" -C "$OUT" .
(cd .cache/selfhost && sha256sum "digiyatra-$REL.tar.gz")
