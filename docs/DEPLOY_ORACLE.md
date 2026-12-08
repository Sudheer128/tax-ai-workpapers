# Free always-on demo on Oracle Cloud (Always Free)

The whole app (web, API, worker, Postgres, Redis, HTTPS) runs on one free Oracle Cloud server with Docker,
the same way it runs locally. Cost: ₹0 on "Always Free" resources. For **synthetic sample documents only**:
MFA is off and the rule packs are unreviewed drafts (see OPEN_ITEMS.md).

```
browser ─https─► Caddy ─► web (Next.js)          free HTTPS address: https://<ip-with-dashes>.sslip.io
                       └─/v1─► API ─► Postgres, Redis, encrypted files (Docker volume)
                               worker (processes uploads)
```

## 1. Create the account (about 15 minutes)
1. https://signup.cloud.oracle.com → Free Tier sign-up. Choose a **home region** close to you
   (e.g. India West (Mumbai) or India South (Hyderabad); you cannot change it later).
2. A card is asked for identity verification only. Do **not** click "Upgrade to Pay As You Go".

## 2. Create the server (about 10 minutes)
1. Menu → Compute → Instances → **Create instance**.
2. Name `taxai`. Image: **Canonical Ubuntu 22.04**. Shape: **Ampere → VM.Standard.A1.Flex**, 2 OCPU, 12 GB
   memory (up to 4 OCPU / 24 GB is free). It must show the "Always Free-eligible" label.
3. Networking: keep the default new VCN with a **public IPv4 address**.
4. SSH keys: **Generate a key pair for me** → download the private key (keep it safe).
5. Create. "Out of capacity"? Try another availability domain, fewer OCPUs, or again later.
6. Note the **Public IP address**.

## 3. Open the web ports (5 minutes)
Instance → Primary VNIC → Subnet → Default Security List → **Add Ingress Rules**:
source CIDR `0.0.0.0/0`, IP protocol TCP, destination port **80**; add another for **443**.

## 4. Install the app (one command, about 10 minutes)
Connect: `ssh -i <downloaded-key> ubuntu@<public-ip>`, then:

```bash
git clone https://github.com/<owner>/<repo>.git taxai     # private repo: use a GitHub token as the password
cd taxai
GEMINI_API_KEY=<optional free Gemini key> bash deploy/setup.sh
```

The script installs Docker, opens ports 80/443 in the server firewall, writes `deploy/.env` with fresh secrets,
builds and starts everything, and prints the address: `https://<ip-with-dashes>.sslip.io`.
**Keep a copy of `deploy/.env`**: its `TAXAI_MASTER_KEY` is needed to read the stored files.

## 5. First use
Open the address → Create firm account → Clients → New client → engagement **Income tax, FY 2025-26** →
Documents → tick the client data consent → upload `data/sample-docs/demo` files (not `truth.json`).
For real AI answers, set the Gemini key (step 4) and accept the terms in Settings → AI.
Anyone can also try the no-signup demo on the home page.

## Updating and operating
```bash
cd ~/taxai && git pull && bash deploy/setup.sh      # rebuild and restart with the latest code
docker compose -f deploy/docker-compose.yml logs -f api worker    # logs
docker compose -f deploy/docker-compose.yml --profile clamav up -d   # optional virus scanner (~1 GB RAM)
```
Data lives in Docker volumes (`pgdata`, `files`) and survives restarts and updates.
Oracle may reclaim an Always Free server that stays almost idle for 7 days; re-running steps 2-4 rebuilds it.

## No Oracle capacity? Free demo on GitHub Codespaces
Free ARM servers are often "Out of capacity" in Indian regions. Meanwhile the same Docker setup runs in a
GitHub Codespace (free monthly hours on a personal account, no card; sleeps when idle):
1. GitHub repo → **Code → Codespaces → Create codespace on main** (2-core, 8 GB).
2. In its terminal: `bash deploy/codespace.sh` (first build 10-15 minutes).
3. **Ports** tab → port 80 → right-click → **Port visibility → Public**, then share the
   `https://<codespace>-80.app.github.dev` address. Before a demo, start the codespace (github.com/codespaces)
   and run `bash deploy/codespace.sh` again (about a minute).

