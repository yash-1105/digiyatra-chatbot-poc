#!/bin/sh
# Container start-up (Railway). Idempotent: safe on every restart/redeploy.
set -eu
# RUN_MIGRATIONS=0 (self-hosted Compose): a separate one-shot service migrates with the schema-owner login, so the
# running API never holds those credentials.
if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  echo "[start] applying database migrations"
  python -m app.cli db-upgrade
fi
echo "[start] ensuring knowledge index (rebuilds from the bundled approved corpus if missing/stale)"
python -m app.cli ensure-index
echo "[start] serving on ${HOST:-0.0.0.0}:${PORT:-8000}"
# HOST defaults to 0.0.0.0 inside the container; set HOST=127.0.0.1 when running this script on a shared machine.
# --no-proxy-headers: uvicorn must not rewrite the client address from X-Forwarded-For (it trusts 127.0.0.1 by
# default, which is every caller behind a same-host nginx/Next.js); app.security.rate_limit.client_key decides.
# Single worker: rate limiting and conversation memory are in-process (see DEPLOYMENT_HANDOFF.md).
exec uvicorn app.asgi:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --workers 1 --no-server-header --no-proxy-headers --timeout-keep-alive 75
