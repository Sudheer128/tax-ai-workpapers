# Web E2E tests (Playwright, real API)

The tests drive the production web build against the **real** FastAPI backend on a throwaway Postgres database.
Nothing is mocked: documents go through the real pipeline (scan → classify → parsers → reconciliation → workpaper),
AI runs on the deterministic `offline` provider.

## Prerequisites
- Dev stack running: `docker compose -f infra/docker-compose.yml up -d` (Postgres on 5433).
- Python env with the API requirements (`services/api/requirements.txt`). The runner uses `TAXAI_PYTHON`, else the
  nearest `.venv` above `apps/web`, else `python`.
- `cd apps/web && npm ci && npx playwright install chromium` (Playwright is pinned to 1.64.1).

## Run

```bash
cd apps/web
npm run e2e                      # next build (NEXT_PUBLIC_API_URL=http://localhost:8766) + playwright test
npm run e2e -- workflow.spec.ts  # one file; E2E_SKIP_BUILD=1 reuses the last build
```

Playwright starts two servers and stops them afterwards:
1. `e2e/support/e2e_api.py serve` — creates `taxai_e2e_<random>` as the owner role, grants CONNECT to `taxai_app`,
   runs `python -m taxai.migrate` and serves uvicorn on `E2E_API_PORT` (8766) with `TAXAI_JOBS_INLINE=true`,
   `TAXAI_AI_PROVIDER=offline`, a temp `TAXAI_STORAGE_DIR` and `TAXAI_WEB_ORIGIN=http://localhost:3766` (CORS).
2. `next start -p 3766` (`E2E_WEB_PORT`).

Global setup writes the synthetic `demo` pack (`python -m taxai.synthetic --pack demo`) to `e2e/.synthetic/`;
global teardown drops every `taxai_e2e_*` database. Reports: `e2e/.report/`, traces of failures: `e2e/.results/`.

## What is covered
| Spec | Flow |
|---|---|
| `demo.spec.ts` | (a) T-010 anonymous 3-step demo from the landing page → the downloaded file is a real xlsx workpaper |
| `workflow.spec.ts` | (b) signup → MFA enrol (TOTP computed from the displayed secret) → client + engagement → upload synthetic bank statement + ledger → both documents `ready` → bank_vs_books → open an exception → evidence page image with the highlight box → resolve with a reason → generate the bank tie-out workpaper → submit → self-approval refused with the four-eyes message → an invited reviewer approves |
| `portal.spec.ts` | (c) a client-role user sees only their own engagement and request, uploads into it, and cannot open another client's engagement (UI redirect + API 404) |
| `public-tools.spec.ts` | (d) bank reconciliation checker on the sample; document checklist (+ CSV download) |
