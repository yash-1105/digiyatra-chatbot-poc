#!/bin/bash
# Add, check or remove the Digi Yatra site in a shared Nginx. Run as root.
#   publish-site.sh baseline              record the other applications (read-only; run it before building anything)
#   publish-site.sh compare               compare them with the record (read-only)
#   publish-site.sh http|https HOST       install step 1 (certificate request only) or step 2 (the HTTPS site)
#   publish-site.sh remove                take the site offline
# It writes only sites-available/digiyatra and its link in sites-enabled. It shows the difference and asks first, runs
# `nginx -t`, reloads (never restarts), then compares the other applications and undoes its own change on any difference.
set -euo pipefail
umask 022
HERE=$(cd "$(dirname "$0")/.." && pwd -P)
NGINX=/etc/nginx
AVAILABLE=$NGINX/sites-available/digiyatra
ENABLED=$NGINX/sites-enabled/digiyatra
NEIGHBOURS=$HERE/../../.cache/selfhost/neighbours.txt # private: one address per line
RECORD=/root/digiyatra-baseline.txt
PORT=$(sed -n 's/^DY_FRONTEND_PORT=//p' "$HERE/.env" 2>/dev/null || true)
PORT=${PORT:-18740}
MARK="# Digi Yatra site, installed by publish-site.sh"
WORK=$(mktemp -d)
trap 'rm -rf -- "${WORK:?}"' EXIT
die() { echo "STOPPED: $*" >&2; exit 1; }

snapshot() {
  local url page info ids
  while read -r url; do
    case "$url" in http*) ;; *) continue ;; esac
    info=$(curl -sk -m 10 -o "$WORK/page" -w '%{http_code} %{redirect_url}' "$url" || true)
    page=$(grep -aoiE -m1 '<title>[^<]*' "$WORK/page" 2>/dev/null | head -1 || true)
    echo "url $url $info $page cert=$(curl -sk -m 10 -o /dev/null -w '%{certs}' "$url" | sha256sum | cut -c1-16)"
    : >"$WORK/page"
  done <"$NEIGHBOURS"
  docker ps -aq --no-trunc >"$WORK/ids" || die "Docker does not answer"
  ids=$(cat "$WORK/ids")
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086
    docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}} container {{.Name}} {{.Id}} {{.State.Status}} started={{.State.StartedAt}} restarts={{.RestartCount}}' $ids |
      grep -vE '^digiyatra |container /buildx_buildkit_digiyatra-build' | sort || true
  fi
  # Private keys and password files are left out: they are not read, not even for a checksum.
  find "$NGINX" \( -type f -o -type l \) ! -name 'digiyatra*' ! -iname '*key*' ! -iname '*passw*' -print0 | sort -z | xargs -0 sha256sum | sed 's/^/nginx-file /'
  # Public listeners, and the loopback ports in the list above. The same process ID means: not restarted.
  # Nginx replaces its workers on every reload, so only its master process is compared.
  ss -ltnpH | awk -v ours="$PORT" -v list="$(grep -oE ':[0-9]+/' "$NEIGHBOURS" | tr -d ':/' | tr '\n' ' ')" '
    BEGIN {n=split(list, l, " "); for (i=1; i<=n; i++) want[l[i]]=1}
    {port=$4; sub(/.*:/, "", port); loop=($4 ~ /^(127\.|\[::1\])/)
     if (port==ours || (loop && !want[port])) next
     who=$0; if (who ~ /"nginx"/) who="nginx"; else if (match(who, /\("[^"]*",pid=[0-9]+/)) who=substr(who, RSTART+1, RLENGTH-1); else who="-"
     print "listener", $4, who}' | sort
  echo "nginx-master $(cat /run/nginx.pid)"
}

compare() {
  [ -s "$RECORD" ] || die "no record yet: run 'publish-site.sh baseline' first"
  local try
  for try in 1 2 3; do
    snapshot >"$WORK/now"
    if diff "$RECORD" "$WORK/now" >"$WORK/diff"; then return 0; fi
    [ "$try" = 3 ] || sleep 3
  done
  echo "Difference from the record (< before, > now):" >&2
  cut -c1-220 "$WORK/diff" >&2
  return 1
}

reload() { nginx -t && systemctl reload nginx && sleep 2; }

undo() { # back to what was there before this run
  [ -f "$WORK/was-enabled" ] || rm -f "$ENABLED"
  if [ -f "$WORK/before" ]; then cp "$WORK/before" "$AVAILABLE"; else rm -f "$AVAILABLE"; fi
  if reload; then echo "The Digi Yatra change was undone." >&2; else echo "UNDO FAILED: read the nginx message above." >&2; fi
}

own_site_ok() {
  local code
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code} %{redirect_url}' "http://$2/" || true)
  if [ "$1" = http ]; then [ "$code" = "404 " ]; return; fi
  [ "$code" = "301 https://$2/" ] || { echo "unexpected answer on port 80: $code" >&2; return 1; }
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' "https://$2/" || true) # no -k: the certificate must be trusted
  [ "$code" = 401 ] || { echo "expected the pilot password prompt (401) with a trusted certificate, got: $code" >&2; return 1; }
}

ours() { # never touch a file that this script did not write
  local f
  for f in "$AVAILABLE" "$ENABLED"; do
    if [ -e "$f" ] || [ -L "$f" ]; then head -1 "$f" 2>/dev/null | grep -qxF "$MARK" || die "$f exists and is not ours"; fi
  done
}

case "${1:-}" in
baseline)
  [ -s "$NEIGHBOURS" ] || die "missing list of the other applications: $NEIGHBOURS"
  [ ! -e "$RECORD" ] || die "$RECORD already exists. Move it away to record again."
  snapshot >"$WORK/now"
  install -m 600 "$WORK/now" "$RECORD"
  grep -E '^url' "$RECORD" | sed 's/ cert=.*//'
  echo "Recorded $(grep -c ' container ' "$RECORD" || true) containers and $(grep -c '^nginx-file' "$RECORD") Nginx files in $RECORD"
  ;;
compare) compare && echo "Unchanged: every other address, certificate, container, listening process and Nginx file." ;;
http | https)
  mode=$1 host=${2:-}
  [[ $host =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] || die "usage: $0 http|https HOST"
  ours
  compare || die "the other applications already differ from the record. Nothing was changed."
  # -T prints every loaded file. Only names are examined, and our own file is skipped.
  nginx -T 2>/dev/null >"$WORK/all" || die "the current Nginx configuration is not valid. Nothing was changed."
  awk -v own="$ENABLED:" '/^# configuration file /{skip=($4==own); next} !skip{sub(/(^|[ \t])#.*/, ""); print}' "$WORK/all" |
    tr '\n;{}' ' \n\n\n' | awk '$1=="server_name"{for (i=2; i<=NF; i++) print tolower($i)}' | tr -d "\"'" >"$WORK/names"
  : >"$WORK/all"
  if grep -qxF "$host" "$WORK/names"; then die "$host is already assigned to another site"; fi
  if [ "$mode" = https ]; then
    [ -s "/etc/letsencrypt/live/$host/fullchain.pem" ] || die "no certificate for $host yet"
    [ -s "$NGINX/digiyatra-pilot.htpasswd" ] || die "no pilot password file yet"
    curl -s -m 10 "http://127.0.0.1:$PORT/api/v1/health" | grep -q '"publication_id"' || die "the Digi Yatra stack is not healthy on 127.0.0.1:$PORT"
    template=$HERE/nginx/digiyatra.conf
  else
    template=$HERE/nginx/digiyatra-http.conf
  fi
  { echo "$MARK"; sed -e "s/__HOST__/$host/g" -e "s/127\.0\.0\.1:18740/127.0.0.1:$PORT/" "$template"; } >"$WORK/new"
  [ ! -f "$AVAILABLE" ] || cp "$AVAILABLE" "$WORK/before"
  [ ! -L "$ENABLED" ] || touch "$WORK/was-enabled"
  echo "--- change to $AVAILABLE (no other file is written)"
  diff -u "$([ -f "$WORK/before" ] && echo "$WORK/before" || echo /dev/null)" "$WORK/new" || true
  read -rp "Install this and reload Nginx? Type yes: " answer
  [ "$answer" = yes ] || die "nothing was changed"
  trap 'undo; rm -rf -- "${WORK:?}"; exit 1' INT TERM
  install -m 644 "$WORK/new" "$AVAILABLE"
  [ -L "$ENABLED" ] || ln -s "$AVAILABLE" "$ENABLED"
  if ! reload; then undo; die "Nginx did not accept the configuration"; fi
  if ! compare; then undo; die "another application changed"; fi
  if ! own_site_ok "$mode" "$host"; then undo; die "the Digi Yatra address did not answer as expected"; fi
  echo "OK: step '$mode' is active for $host. The other applications are unchanged."
  ;;
remove)
  ours
  rm -f "$ENABLED"
  reload && echo "The Digi Yatra site is offline. Its containers and data were not touched."
  ;;
*) sed -n '2,8p' "$0"; exit 2 ;;
esac
