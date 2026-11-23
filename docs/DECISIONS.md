# Architecture decisions (ADR log)

| # | Date | Decision | Why | Revisit |
|---|---|---|---|---|
| 1 | 2026-11-23 | Modular monolith: FastAPI API + Redis-queue workers, one Python package `taxai` | Fastest path, one deploy, clear module seams via auto-discovery | When a module needs independent scaling |
| 2 | 2026-11-23 | Tenant isolation with Postgres RLS, applied automatically to every table with `firm_id`; app connects as a non-owner role | Isolation cannot be bypassed by a missing WHERE clause (F-049) | Never weaken |
| 3 | 2026-11-23 | Money as BIGINT paise + Decimal; LLM never computes money | Deterministic, reproducible totals (R-03, AI-07) | Never |
| 4 | 2026-11-23 | Schema bootstrap via `create_all` + idempotent RLS SQL in dev; Alembic baseline generated before first production deploy | Speed during a greenfield build with synthetic data only | Before production |
| 5 | 2026-11-23 | Dev object storage on local disk (envelope-encrypted); S3 (AWS Mumbai, SSE-KMS) in production | The MinIO image is no longer distributed on Docker Hub | n/a |
| 6 | 2026-11-23 | Own Redis list queue instead of RQ/Celery | Works on Windows dev machines (no fork); idempotency lives in `job_runs` | If throughput demands |
| 7 | 2026-11-23 | Untrusted parsing in an isolated child process (`taxai.sandbox`) | A hostile file can only crash the child (F-053); containerised sandbox in production | Production hardening |
| 8 | 2026-11-23 | Claude (`claude-opus-5-5`) behind an internal AI gateway with redaction, allowlist, routing, metering | F-052, AI-12; vendor-neutral routes possible | Per eval results |
| 9 | 2026-11-23 | RAG retrieval with Postgres full-text search, no vector DB | Engagement-scoped corpora are small; fewer vendors | If recall is insufficient |
| 10 | 2026-11-23 | Income-tax Act 2025 support: engagements carry `tax_law` (ITA1961 ≤ FY2025-26, ITA2025 ≥ TY2026-27); rule packs per law/year | New Act effective 1 Apr 2026 (SME to confirm details) | Each Budget |
| 11 | 2026-11-23 | Web: Next.js; Mobile: Expo React Native; shared TS package | Shared types/client, one language for both apps | n/a |
