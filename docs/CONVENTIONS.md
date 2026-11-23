# Engineering conventions (read before writing code)

Source of truth for features: `docs/BUILD_PLAN.md` + the Excel tracker. Every feature's
"Acceptance / Definition of Done" (Excel column K) must become an automated test.

## Repo
```
services/api/taxai/        Python backend package (FastAPI + workers)
services/api/tests/        pytest suites (one file per module: test_<module>.py)
apps/web/                  Next.js web app
apps/mobile/               Expo React Native app
packages/shared-ts/        shared TS types + API client
packages/rulepacks/        JSON rule packs (also loaded by backend)
data/synthetic/            generated sample packs (gitignored output; generator is in taxai/synthetic)
docs/                      plans, contracts, decisions, open items
```

## Running
- Services: `docker compose -f infra/docker-compose.yml up -d` (Postgres :5433, Redis :6380, ClamAV :3310).
  Docker CLI path (not on PATH): `export PATH="/c/Users/User/AppData/Local/Programs/DockerDesktop/resources/bin:$PATH"` then `docker.exe ...`.
- Python: `C:/Users/User/Tax_AI_Project/.venv/Scripts/python` (Python 3.14). Install new deps with that interpreter's pip
  AND add them to `services/api/requirements.txt`.
- Tests: `cd services/api && <venv python> -m pytest -q -p no:warnings tests/test_<yours>.py`.
  Each run creates its own throwaway database; parallel runs are safe. Jobs run inline in tests.
- API dev server: `cd services/api && <venv python> -m uvicorn taxai.main:app --reload --port 8000`.

## Backend module pattern (auto-discovered, no shared-file edits)
Create `services/api/taxai/<module>/` with any of:
- `models.py`: SQLAlchemy models on `taxai.models.Base`. Use helpers `pk()`, `firm_fk()`, `created()`.
  **Any table with `firm_id` automatically gets row-level security.** Never add tenant tables without `firm_id`.
- `api.py`: `router = APIRouter(tags=[...])`, mounted at `/v1`. Use `c: Ctx = Depends(ctx)` (raw DB access: `Depends(get_db, scope="function")` so the commit happens BEFORE the response is sent) and
  `c.require("write" | "review" | "approve" | "admin")`. Use `taxai.tenancy.service.get_engagement(c, id)` to load
  engagements (it enforces client-role scoping). Return plain dicts with string ids and ISO dates.
- `jobs.py`: `@taxai.jobs.handler("kind")` functions `(db, firm_id, payload)`. **Must be idempotent**:
  delete-then-insert derived rows. Enqueue with `taxai.jobs.enqueue(db, firm_id, kind, key, payload)`.
- `hooks.py`: `@taxai.hooks.on("event")` listeners. Events: `engagement_created(db, engagement)`,
  `before_upload(c, engagement_id, n_files)`, `document_processed(db, doc)`, `document_superseded(db, doc)`,
  `recon_completed(db, run)`, `exception_resolved(db, exc)`, `workpaper_status_changed(db, wp)`.
  Add new events by calling `taxai.hooks.fire(...)` and documenting them here.
- `stages.py`: `@taxai.pipeline.stage(order, "name")` functions `(db, doc, state)`. `state["data"]` holds the
  decrypted bytes after stage 10. Raise `taxai.pipeline.Reject(reason)` to reject. Set `state["needs_review"]=True`.

Core files are owned by the integrator. **Do not edit** `taxai/models.py`, `db.py`, `deps.py`, `jobs.py`, `pipeline.py`,
`registry.py`, `main.py`, `migrate.py`, `security.py`, `storage.py`, or `tests/conftest.py`. Put any change you need
in your module, or list it in your final report under "core change requests". `tests/helpers.py` may be extended
with new helper functions (append only).

## Non-negotiables
1. Money: integer paise (`*_paise`, BIGINT) and `decimal.Decimal`. Never float for money. Parse "1,23,456.78" → 12345678.
2. Provenance: every extracted value/transaction carries `document_id`, `page_no`, `bbox` [x0,y0,x1,y1] (PDF points,
   origin top-left, same as PyMuPDF words), `snippet`, `parser_version`. Unknown → null, never guessed.
3. LLMs never compute or alter money. They classify, extract with evidence, explain, draft. All AI calls go through
   `taxai.ai.gateway` (redaction, allowlist, metering). Tests use `TAXAI_AI_PROVIDER=offline` (deterministic).
4. Audit every state change: `taxai.audit.record(db, firm_id, actor_id, action, entity_type, entity_id, before, after)`.
5. AI output is always labelled draft; no auto-send, no auto-file, no auto-approve.
6. Versioning: rule pack code+version, parser_version, template code+version, engine_version stored on outputs.
7. Untrusted file parsing runs in `taxai.sandbox.run(task, data, **params)` (child process). Add tasks as
   `"taxai.<module>.<file>:<function>"` (function signature `(data: bytes, params: dict) -> dict`).
8. Synthetic data only in tests/demo. No real personal data in the repo.
9. Tax law: engagements carry `tax_law` = `ITA1961` (FY ≤ 2025-26) or `ITA2025` (tax year ≥ 2026-27).

## Document types (canonical `documents.doc_type` values)
`bank_statement, ledger, form16, ais, tis, form26as, gstr2b, purchase_register, sales_register, invoice,
salary_slip, capital_gains, rent_receipt, investment_proof, other`. `None`/`"unknown"` = not yet known.

## Transactions `source_kind`
`bank, ledger, ais, tis, 26as, form16, gstr2b, purchase, sales, invoice`.

## Pipeline stage numbers (ownership)
10 scan (core) · 20 text/OCR (docai) · 30 quality AI-09 (docai) · 40 classify (docai) · 50 near-dup/version (docai)
· 60 parse → fields + transactions (parsers) · 62 LLM fallback extraction for missing fields (docai)
· 65 normalize canonical (parsers) · 75 confidence routing + tamper hints (docai) · 80 rename (docai).

## Testing style
- Use `helpers.new_firm(app)`, `helpers.invite(app, admin, role)`, `helpers.new_engagement(actor)`.
- Name tests after the feature/QA id they prove, e.g. `test_F022_bank_vs_books_mismatch_rows_visible`.
- No network in tests. No sleeping.

## Frontend
- Web: Next.js (App Router) + TypeScript + Tailwind. API base `NEXT_PUBLIC_API_URL` (default http://localhost:8000).
  Cookie auth (`credentials: "include"`).
- Mobile: Expo (React Native, TypeScript). Bearer token auth stored in expo-secure-store.
- Both use `packages/shared-ts` for types and the API client.
- Show every number with a way to open its evidence (F-011). Label AI text "AI draft".
