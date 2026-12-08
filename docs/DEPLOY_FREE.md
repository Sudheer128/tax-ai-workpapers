# Free hosted demo: Vercel + Render + Neon + Cloudflare R2

For showing the product with **synthetic sample documents only** (data/sample-docs or `python -m taxai.synthetic`).
Not for real client data: MFA is off, ClamAV is off, rule packs are unreviewed drafts (see OPEN_ITEMS.md).

```
browser ──► Vercel (web, Next.js) ──/v1/* proxy──► Render (API, Docker, free) ──► Neon (Postgres)
                                                                          └──► Cloudflare R2 (encrypted files)
```

The browser only talks to the Vercel address; Vercel forwards `/v1/*` to the API, so the login cookie works.
There is no background worker on the free plan: documents are processed during the upload request
(`TAXAI_JOBS_INLINE=true`). Render's free API sleeps after ~15 minutes idle; the first request after that takes
about a minute, so open the site a couple of minutes before a demo. Upload a few files at a time.

All four sign-ups below can use "Continue with GitHub".

## 1. Neon (database)
1. https://neon.tech → New project `taxai`, region **AWS Asia Pacific (Singapore)**, Postgres 16+.
2. Roles → **New role** named exactly `taxai_app` → copy its password.
3. Connection details → turn **Connection pooling OFF** (row-level security needs direct connections).
   Copy the connection string for `neondb_owner` and for `taxai_app`.
4. Change the scheme of both from `postgresql://` to `postgresql+psycopg://` (keep `?sslmode=require`):
   - `TAXAI_OWNER_DATABASE_URL` = `postgresql+psycopg://neondb_owner:<pw>@<host>/neondb?sslmode=require`
   - `TAXAI_DATABASE_URL` = `postgresql+psycopg://taxai_app:<pw>@<host>/neondb?sslmode=require`

The API creates the tables, grants and row-level security itself on every start (`python -m taxai.migrate`).

## 2. Cloudflare R2 (file storage, 10 GB free)
1. https://dash.cloudflare.com → R2 → enable R2 (Cloudflare may ask for a card to activate; the free tier is not charged).
2. Create bucket `taxai-demo`.
3. R2 → Manage API tokens → Create token with **Object Read & Write** on that bucket → copy Access Key ID,
   Secret Access Key and the S3 endpoint `https://<account id>.r2.cloudflarestorage.com`.

No card? Supabase Storage (free, S3-compatible) works the same way: use its S3 endpoint and keys.

## 3. Render (API)
1. https://render.com → New → **Blueprint** → pick this GitHub repo. It reads `render.yaml` (service `taxai-api`).
2. Fill the secret values it asks for:

| Key | Value |
|---|---|
| `TAXAI_DATABASE_URL` / `TAXAI_OWNER_DATABASE_URL` | from step 1 |
| `TAXAI_S3_ENDPOINT`, `TAXAI_S3_BUCKET`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | from step 2 |
| `TAXAI_MASTER_KEY` | `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"` (keep a copy: files cannot be read without it) |
| `TAXAI_WEB_ORIGIN` | leave `https://example.vercel.app` for now; set after step 4 |
| `TAXAI_GEMINI_API_KEY` | optional, the free Gemini key, for real AI answers |

3. Deploy, then open `https://taxai-api.onrender.com/health` (your service URL) → `{"ok":true}`.

## 4. Vercel (web)
1. https://vercel.com → Add New → Project → import this repo.
2. **Root Directory: `apps/web`** (framework Next.js is detected).
3. Environment variables:
   - `NEXT_PUBLIC_API_URL` = `same-origin`
   - `API_PROXY_TARGET` = your Render URL, e.g. `https://taxai-api.onrender.com`
4. Deploy → note the address, e.g. `https://taxai-demo.vercel.app`.
5. Back in Render: set `TAXAI_WEB_ORIGIN` to that address (used in share links and emails) → Save (redeploys).

## 5. First use
1. Open the Vercel address → **Create firm account** (no MFA in this demo).
2. Optional AI: Settings → AI → accept the data-handling terms (needs `TAXAI_GEMINI_API_KEY`).
3. Clients → New client → engagement **Income tax, FY 2025-26** → Documents → tick the client data consent →
   upload from `data/sample-docs/demo` (not `truth.json`).
4. Anyone can also try the no-signup demo on the home page.

## Updating
Push to the GitHub branch: Render and Vercel both redeploy automatically.
