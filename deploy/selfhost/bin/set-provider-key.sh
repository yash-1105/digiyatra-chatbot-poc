#!/bin/bash
# Store one AI provider value for the backend. The value is typed at a hidden prompt: it is never an argument, never
# printed and never in the shell history.   set-provider-key.sh SARVAM_API_KEY
set -euo pipefail
umask 077
name=${1:-}
case "$name" in SARVAM_API_KEY | ANTHROPIC_API_KEY | ANTHROPIC_WORKSPACE_ID | NOVITA_API_KEY) ;; *)
  echo "usage: $0 SARVAM_API_KEY|ANTHROPIC_API_KEY|ANTHROPIC_WORKSPACE_ID|NOVITA_API_KEY" >&2; exit 2 ;;
esac
file=${DY_SECRETS_DIR:-$(cd "$(dirname "$0")/.." && pwd -P)/secrets}/backend.env
[ -w "$file" ] || { echo "Run init-secrets.sh first, as the same user (root)." >&2; exit 1; }
IFS= read -rsp "$name (hidden): " value; echo
[[ $value =~ ^[A-Za-z0-9._~+/=:-]{8,512}$ ]] || { echo "Not saved: empty, too short or contains unexpected characters." >&2; exit 1; }
{ grep -v "^$name=" "$file" || true; printf '%s=%s\n' "$name" "$value"; } >"$file.new"
mv "$file.new" "$file"
echo "$name saved. Apply it with: docker compose up -d backend"
