#!/usr/bin/env bash
# One-command install of the whole app on a fresh Ubuntu server (Oracle Cloud Always Free, arm64 or x86).
# Run from the repo checkout:   bash deploy/setup.sh            (first install, or again to update)
# Optional: GEMINI_API_KEY=... bash deploy/setup.sh   for real AI answers (free Gemini key).
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v docker >/dev/null; then
  echo ">> installing Docker"
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi
# Small servers (e.g. the 1 GB VM.Standard.E2.1.Micro) need swap to build and run everything.
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$mem_mb" -lt 4000 ] && ! swapon --show | grep -q /swapfile; then
  echo ">> ${mem_mb} MB memory: adding 4 GB swap"
  sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q /swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

DOCKER="docker"; docker info >/dev/null 2>&1 || DOCKER="sudo docker"

# Oracle's Ubuntu images block everything but SSH in iptables, on top of the cloud security list.
if sudo iptables -S INPUT 2>/dev/null | grep -q REJECT && ! sudo iptables -S INPUT | grep -q "dport 443"; then
  echo ">> opening ports 80 and 443 in the server firewall"
  sudo iptables -I INPUT 5 -p tcp --dport 80 -m state --state NEW -j ACCEPT
  sudo iptables -I INPUT 5 -p tcp --dport 443 -m state --state NEW -j ACCEPT
  sudo sh -c 'command -v netfilter-persistent >/dev/null && netfilter-persistent save || iptables-save > /etc/iptables/rules.v4' || true
fi

if [ ! -f .env ]; then
  echo ">> writing deploy/.env with fresh secrets"
  ip=$(curl -fsS https://api.ipify.org)
  {
    site="${SITE_ADDRESS:-${ip//./-}.sslip.io}"
    echo "SITE_ADDRESS=$site"
    echo "PUBLIC_URL=https://$site"
    echo "PG_OWNER_PASSWORD=$(openssl rand -hex 24)"
    echo "PG_APP_PASSWORD=$(openssl rand -hex 24)"
    echo "TAXAI_MASTER_KEY=$(openssl rand -base64 32)"
    echo "TAXAI_ENV=demo"
    echo "TAXAI_MFA_DISABLED=true"
    echo "TAXAI_GEMINI_API_KEY=${GEMINI_API_KEY:-}"
  } > .env
  chmod 600 .env
  echo "   keep a copy of deploy/.env: TAXAI_MASTER_KEY is needed to read the stored files"
fi

echo ">> building and starting (first build takes 5-10 minutes)"
$DOCKER compose up -d --build
$DOCKER compose ps
site=$(grep '^SITE_ADDRESS=' .env | cut -d= -f2)
echo ">> done: https://$site  (the HTTPS certificate may take a minute on first start)"
