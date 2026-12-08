#!/usr/bin/env bash
# Start the whole app inside a GitHub Codespace (free demo link). Run from the repo: bash deploy/codespace.sh
# Codespaces gives port 80 an HTTPS address; Caddy serves plain HTTP behind it.
set -euo pipefail
cd "$(dirname "$0")"
: "${CODESPACE_NAME:?run this inside a GitHub Codespace}"
url="https://${CODESPACE_NAME}-80.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}"

if [ ! -f .env ]; then
  {
    echo "SITE_ADDRESS=:80"
    echo "PUBLIC_URL=$url"
    echo "PG_OWNER_PASSWORD=$(openssl rand -hex 24)"
    echo "PG_APP_PASSWORD=$(openssl rand -hex 24)"
    echo "TAXAI_MASTER_KEY=$(openssl rand -base64 32)"
    echo "TAXAI_ENV=demo"
    echo "TAXAI_MFA_DISABLED=true"
    echo "TAXAI_GEMINI_API_KEY=${GEMINI_API_KEY:-}"
  } > .env
  chmod 600 .env
fi

echo ">> building and starting (first time 10-15 minutes; later starts take about a minute)"
docker compose up -d --build
# Let anyone with the link open it (otherwise only your GitHub account can).
gh codespace ports visibility 80:public -c "$CODESPACE_NAME" 2>/dev/null \
  || echo "   Ports tab -> right-click port 80 -> Port Visibility -> Public"
echo ">> ready (give it a minute to start): $url"
