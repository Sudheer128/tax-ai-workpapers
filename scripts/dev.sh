#!/usr/bin/env bash
# Start the full dev stack: services, schema, API, worker, web. Ctrl+C stops the app processes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/c/Users/User/AppData/Local/Programs/DockerDesktop/resources/bin:$PATH"
PY="$ROOT/.venv/Scripts/python"
API_PORT="${API_PORT:-8000}"   # set API_PORT=8001 if something else holds 8000
export NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://localhost:$API_PORT}"
export TAXAI_PUBLIC_API_URL="${TAXAI_PUBLIC_API_URL:-http://localhost:$API_PORT}"
WEB_PORT="${WEB_PORT:-3000}"   # set WEB_PORT=3002 if something else holds 3000
export TAXAI_WEB_ORIGIN="${TAXAI_WEB_ORIGIN:-http://localhost:$WEB_PORT}"

docker.exe compose -f "$ROOT/infra/docker-compose.yml" up -d
(cd "$ROOT/services/api" && "$PY" -m taxai.migrate)

(cd "$ROOT/services/api" && "$PY" -m uvicorn taxai.main:app --reload --port "$API_PORT") &
API=$!
(cd "$ROOT/services/api" && "$PY" -m taxai.worker) &
WORKER=$!
if [ -d "$ROOT/apps/web/node_modules" ]; then
  (cd "$ROOT/apps/web" && npx next dev -p "$WEB_PORT") &
  WEB=$!
fi
trap 'kill $API $WORKER ${WEB:-} 2>/dev/null' INT TERM EXIT
echo "API http://localhost:$API_PORT/docs  ·  Web http://localhost:$WEB_PORT"
wait
