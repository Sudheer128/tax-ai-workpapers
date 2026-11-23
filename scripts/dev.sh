#!/usr/bin/env bash
# Start the full dev stack: services, schema, API, worker, web. Ctrl+C stops the app processes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/c/Users/User/AppData/Local/Programs/DockerDesktop/resources/bin:$PATH"
PY="$ROOT/.venv/Scripts/python"

docker.exe compose -f "$ROOT/infra/docker-compose.yml" up -d
(cd "$ROOT/services/api" && "$PY" -m taxai.migrate)

(cd "$ROOT/services/api" && "$PY" -m uvicorn taxai.main:app --reload --port 8000) &
API=$!
(cd "$ROOT/services/api" && "$PY" -m taxai.worker) &
WORKER=$!
if [ -d "$ROOT/apps/web/node_modules" ]; then
  (cd "$ROOT/apps/web" && npm run dev) &
  WEB=$!
fi
trap 'kill $API $WORKER ${WEB:-} 2>/dev/null' INT TERM EXIT
echo "API http://localhost:8000/docs  ·  Web http://localhost:3000"
wait
