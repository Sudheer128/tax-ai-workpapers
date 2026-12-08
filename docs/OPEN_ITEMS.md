# Go-live checklist (single source for the final review)

Everything below is open. The product runs today in offline / sandbox / console / fake modes, so nothing blocks
development, but items in A, B and E block real client data or a paid launch. Detail lives in
`docs/open-items/<module>.md` (links in each row). Variable names are in `.env.example` (all prefixed `TAXAI_`).
IDs: F-xxx feature, AI-xx AI requirement, R-xx risk (R-01 = tax correctness, R-06 = integrations untested), G-01 demo guard, D-xx plan decision.

Start the long-lead approvals in A on day one: Meta WhatsApp, TRAI DLT, Google OAuth verification, Apple/Google stores, ITD software id.

## A. Credentials and accounts the owner must create or provide

| Done | What and why | Features | Env var / where | Lead time | Detail |
|---|---|---|---|---|---|
| [ ] | Anthropic API key (without it AI runs offline and deterministic) | AI gateway, F-036, copilot, docai fallback | `TAXAI_ANTHROPIC_API_KEY` | Immediate; ZDR by agreement | [ai](open-items/ai.md) |
| [ ] | Production master key from KMS (32 bytes base64), replaces dev key | encryption at rest | `TAXAI_MASTER_KEY` | Immediate | [platform](open-items/platform.md) |
| [ ] | AWS account (Mumbai): S3 bucket, KMS, Postgres, Redis, ClamAV | storage, scanning | `TAXAI_STORAGE_BACKEND=s3`, `TAXAI_S3_BUCKET`, `TAXAI_DATABASE_URL`, `TAXAI_OWNER_DATABASE_URL`, `TAXAI_REDIS_URL`, `TAXAI_CLAMAV_*` | Days | [platform](open-items/platform.md) |
| [ ] | Production domain, public API URL, web origin | OAuth redirects, CORS, webhooks | `TAXAI_PUBLIC_API_URL`, `TAXAI_WEB_ORIGIN`, `NEXT_PUBLIC_API_URL`, `EXPO_PUBLIC_API_URL` | Immediate | [integrations](open-items/integrations.md) |
| [ ] | Email provider (SES / SendGrid / Postmark) with SPF, DKIM, DMARC on the sending domain | F-043 | `TAXAI_MESSAGING_MODE=live`, `TAXAI_SMTP_*` | DNS propagation, 1-3 days | [platform](open-items/platform.md) |
| [ ] | Meta Business verification, WhatsApp Business number, approved message template | F-043 | `TAXAI_WHATSAPP_TOKEN`, `_PHONE_NUMBER_ID`, `_TEMPLATE`, `_TEMPLATE_LANG` | Weeks (verification plus template approval) | [platform](open-items/platform.md) |
| [ ] | TRAI DLT registration (principal entity id, 6-char header, content template) and an SMS gateway (MSG91 / Gupshup / Kaleyra) | F-043 | `TAXAI_SMS_API_URL`, `_API_KEY`, `_SENDER_ID`, `_DLT_ENTITY_ID`, `_DLT_TEMPLATE_ID` | 1-3 weeks | [platform](open-items/platform.md) |
| [ ] | Expo account, FCM v1 service-account JSON (Android), APNs key (iOS, EAS-managed) | F-043 push, mobile | `TAXAI_EXPO_ACCESS_TOKEN` (optional); `eas credentials` | Days | [mobile README](../apps/mobile/README.md) |
| [ ] | Apple Developer Program ($99/yr) and Google Play Console ($25) accounts; final bundle id / package (placeholder `com.taxai.workpapers`); `eas init` projectId; per-profile API URL in `eas.json` | mobile release | `EXPO_PUBLIC_API_URL`, `app.json`, `eas.json` | Store reviews days; organisation verification can take weeks | [mobile README](../apps/mobile/README.md) |
| [ ] | Razorpay live account with KYC, API keys, webhook to `POST /v1/billing/webhooks/razorpay` (`payment.captured`, `order.paid`, `payment.failed`) | F-055 | `TAXAI_RAZORPAY_MODE=live`, `_KEY_ID`, `_KEY_SECRET`, `_WEBHOOK_SECRET` | KYC days to weeks | [platform](open-items/platform.md) |
| [ ] | Zoho API console app (Server-based, India DC) with redirect URI exactly matching; client admin consent per org | F-046 | `TAXAI_ZOHO_CLIENT_ID`, `_CLIENT_SECRET`, `_REDIRECT_URI` | Immediate; test on a real org | [integrations](open-items/integrations.md) |
| [ ] | Google Cloud project: OAuth consent screen, Drive + Picker APIs, scope `drive.file` only; brand verification (domain, privacy policy, homepage) | F-008 Drive | Google client id used by the web app (Picker) | Verification days to weeks. Gmail scopes would need a CASA assessment (not built) | [integrations](open-items/integrations.md) |
| [ ] | Microsoft Entra multi-tenant app registration, `Mail.Read`, SPA redirect, publisher verification (MPN id) | F-008 Outlook | Entra client id used by the web app (MSAL) | Publisher verification days to weeks; some tenants need admin consent | [integrations](open-items/integrations.md) |
| [ ] | Inbound email provider (Mailgun / SES / SendGrid / Postmark / Cloudflare), subdomain, MX records, Mailgun route or signed relay | F-008 | `TAXAI_INBOUND_EMAIL_DOMAIN`, `_INBOUND_WEBHOOK_SECRET`, `_MAILGUN_SIGNING_KEY` | DNS, 1-3 days | [integrations](open-items/integrations.md) |
| [ ] | Income Tax Department registered software id for ITR JSON | F-047 | `TAXAI_ITD_SOFTWARE_ID` | ITD registration, unknown (weeks) | [integrations](open-items/integrations.md) |
| [ ] | Anonymised real samples: bank statements per bank, TRACES 26AS text, AIS JSON/CSV, GSTR-2B JSON/XLSX, Form 16, per-language scans, Tally Day Book and masters (state target Tally version) | F-009, F-016, F-045, AI-09, F-057 | Not env (files to the team) | Owner to collect; client consent needed | [parsers](open-items/parsers.md), [docai](open-items/docai.md), [integrations](open-items/integrations.md) |
| [ ] | Optional GPU host for the local AI route | AI-12, D-09 | `TAXAI_LOCAL_AI_URL`, `_LOCAL_AI_MODEL` | Cost decision | [ai](open-items/ai.md) |
| [ ] | Tesseract binary and language packs in the image (hin, mar, tam, tel, kan, mal, ben, guj, pan, ori, urd) | F-016, AI-09 | `TAXAI_OCR_LANGS` | Image build | [docai](open-items/docai.md) |
| [ ] | Operator emails and marketplace curator firm ids | F-064, WP marketplace | `TAXAI_PLATFORM_OPERATOR_EMAILS`, `TAXAI_MARKETPLACE_CURATOR_FIRMS` | Immediate | [platform](open-items/platform.md), [workpapers](open-items/workpapers.md) |

## B. Expert sign-offs needed (R-01 release gate unless noted)

CA / tax SME:
- [ ] Rule packs `IN-ITA1961-FY2025-26`, `IN-ITA1961-FY2024-25`, `IN-ITA2025-TY2026-27` (all `draft`; every run reports `sme_approval_required`): amount and date tolerances, TDS aggregation, GSTR-2B matching, severity thresholds (Rs 10k / 1 lakh / 10 lakh), counterparty fallback and account-tie scope. [recon](open-items/recon.md)
- [ ] Income-tax Act 2025 section mapping: TDS 192 to 392, 194A/194J to 393(1), sub-clause granularity, Form 26AS to Form 168, Form 16 renaming, Form 130. Touches rule pack, parsers, WP lookups `tds_sections.ITA2025`, checklist names. [recon](open-items/recon.md), [parsers](open-items/parsers.md), [workpapers](open-items/workpapers.md), [platform](open-items/platform.md)
- [ ] Tax calculator rates `taxcalc/rates/IN-individual.json` (draft) and hand-computed vectors V1 to V14 (rounding, surcharge marginal relief); add a tax year 2026-27 rate block. [ai](open-items/ai.md)
- [ ] Law corpus `corpus/in/*.json` (F-036): 16 seed entries, all unreviewed; replace home-page links with deep links to the exact section, notification or circular; check effective dates; set reviewer; add ITA 2025 renumbered sections. [ai](open-items/ai.md)
- [ ] Checklist templates `taxai/checklist/templates.py` v2026.1. [platform](open-items/platform.md)
- [ ] Workpaper built-in templates (`packages/templates/*.json`: income-tax summary, bank tie-out, TDS schedule, GST 2B schedule): rows, labels, 0-paise tolerances; completeness weights (30/25/25/20) and the cap of 50 on critical gaps; consolidation rules (sign convention, intercompany match +/-7 days). [workpapers](open-items/workpapers.md)
- [ ] ITR-1 JSON mapping `IN-ITR1-JSON@2026.0-draft` (F-047): validate each path against the current ITD schema for the AY, then add schema validation in CI. [integrations](open-items/integrations.md)
- [ ] Eval blocking thresholds (macro-F1 >= 0.90, critical-field accuracy >= 0.95, citation validity >= 0.98, hallucination 0) and critical-field auto-approve threshold 0.9 (F-057). [docai](open-items/docai.md)
- [ ] Which period mismatches block vs go to review (today only a wrong-year Form 26AS/168 blocks). [parsers](open-items/parsers.md)
- [ ] Mobile on-device quality thresholds (resolution 900 px, blur 150, brightness 60, contrast 18), re-tuned on the AI-09 eval set. [mobile README](../apps/mobile/README.md)

Legal / privacy:
- [ ] Retention default of 8 years against Income-tax and GST record-keeping periods, plus a DPDP Act review. [platform](open-items/platform.md)
- [ ] AI consent text for version `2026-11-v1` and exact data-handling wording in `taxai/ai/api.py::DATA_HANDLING`. [ai](open-items/ai.md)
- [ ] Anthropic ZDR contract and India data residency position. [ai](open-items/ai.md)
- [ ] Privacy policy, terms of service, GST invoice requirements for charging customers (also needed for Google verification and Razorpay). [platform](open-items/platform.md)

## C. Product decisions needed (current default in brackets)

- [ ] Should third-party cloud AI be allowed before a firm admin accepts the AI terms? [No: offline/local only until accepted] [ai](open-items/ai.md)
- [ ] Should images and PDFs that cannot be text-redacted be blocked for strict-privacy firms? [No: sent, counted as `unredactable_blocks`] [ai](open-items/ai.md)
- [ ] Should client and person names be redacted before reaching the AI provider? [No: only PAN, Aadhaar, GSTIN, account, email, phone] [ai](open-items/ai.md)
- [ ] Should vision OCR of scanned pages be on by default? [Yes, `docai_vision_ocr` true per firm] [docai](open-items/docai.md)
- [ ] Who may confirm or correct critical fields? [review permission only (reviewer, firm_admin); preparers for non-critical] [docai](open-items/docai.md)
- [ ] Who may accept parser warnings and what must the audit wording say? [review role, reason required] [INTEGRATION_NOTES](INTEGRATION_NOTES.md)
- [ ] Who approves rule packs, and is an admin UI needed? [DB-only, no API on purpose] [recon](open-items/recon.md)
- [ ] Should years without a rule pack stay blocked or get packs for earlier years? [Blocked with HTTP 422; FY2024-25 draft pack exists] [recon](open-items/recon.md)
- [ ] Plan prices and credit rates (F-055)? [Trial 150 credits; Starter Rs 2,999 / 1,500; Professional Rs 9,999 / 6,000; Enterprise Rs 39,999 / 30,000; 1 credit per document, 1 per page, 5 per workpaper version; packs valid for the month bought] [platform](open-items/platform.md)
- [ ] Referral reward? [200 credits per qualified signup within 30 days] [platform](open-items/platform.md)
- [ ] Which Tally version to certify (P7, F-045)? [Import TallyPrime 2.x-5.x and ERP 9; export Accounting Vouchers] [integrations](open-items/integrations.md)
- [ ] Gmail ingestion (needs CASA assessment) or stay with forwarding inbox + Drive + Outlook (F-008)? [Latter] [integrations](open-items/integrations.md)
- [ ] Support Zoho data centres outside India (F-046)? [Refused, for data residency] [integrations](open-items/integrations.md)
- [ ] Pursue vendor tax-software formats (Winman, Genius, Taxmann) via partnerships (F-047)? [Generic mapped CSV/XLSX only] [integrations](open-items/integrations.md)
- [ ] Host a GPU for the local AI model (AI-12, D-09)? [Not provisioned] [ai](open-items/ai.md)
- [ ] Custom-domain TLS approach (Caddy on-demand vs CloudFront + ACM)? [Not built] [platform](open-items/platform.md)
- [ ] Which firms may publish marketplace templates? [None, so nothing can be published] [workpapers](open-items/workpapers.md)
- [ ] Webhook retry schedule (F-048)? [3 attempts, backoff 15 s / 45 s; 6 over about 1 hour suggested] [integrations](open-items/integrations.md)
- [ ] Public tool (F-061) rate limit? [20 requests/min per IP] [recon](open-items/recon.md)

## D. Known limitations / not yet done

AI, copilot, research, taxcalc ([ai](open-items/ai.md))
- [ ] Offline handlers are extractive only; they prove guardrails, not answer quality. No eval harness scores routes yet (`eval_score` is admin-supplied); F-057 wiring pending.
- [ ] Cost metering prices all tokens at Opus 5.5 rates, including fallback-model tokens.
- [ ] Calculator: no capital gains or special-rate income, HRA, 80CCD(2), 80G, 80E, 80TTB, house-property loss; only FY 2024-25 and 2025-26.
- [ ] FTS index `ix_pages_fts_english` exists only on fresh DBs or after `migrate --reset`; needs a migration.

Document AI ([docai](open-items/docai.md))
- [ ] Gold packs are synthetic: 100% scores prove the harness, not real accuracy (R-01, F-009, F-016).
- [ ] Quality heuristics are uncalibrated on real scans; 180-degree rotation not detected (AI-09).
- [ ] Classification is rules + parsers + LLM fallback, not a trained model. Language detection is script-based (Konkani/Nepali default to Hindi).
- [ ] Anomaly hints need at least 3 other periods. Page images are rendered at 200 dpi with no size cap beyond 500 pages.
- [ ] Tesseract not installed on the dev machine: OCR falls back to vision OCR or an "OCR unavailable" review hold.

Parsers and synthetic data ([parsers](open-items/parsers.md))
- [ ] Unseen bank layouts with unusual headers fall to `no_table` (review). Formats are modelled on public layouts, not real samples.
- [ ] Scanned documents rely on OCR boxes from stage 20; Devanagari fixtures need a font; only Hindi is generated.
- [ ] Core change requests pending: `transactions.snippet` column, `capital_gains` source_kind in CONVENTIONS.md, stage-state keys documented.

Reconciliation ([recon](open-items/recon.md), [INTEGRATION_NOTES](INTEGRATION_NOTES.md))
- [ ] `ais_vs_books` / `26as_vs_books` treat every ledger row as income; need an income-ledger filter.
- [ ] Bank-to-ledger tie is name-based; set `account_code` when ledgers are named differently.
- [ ] Reconciliation runs inside the request (about 1.7 s for 3k x 3k); needs a background job for large books.
- [ ] No ML ranking (AI-07 optional), no out-of-period detection, F-020 totals check awaits AIS total fields.
- [ ] `recon_details` side table is used instead of `explanation/details` columns on matches and exceptions.

Workpapers ([workpapers](open-items/workpapers.md))
- [ ] Generation is synchronous; large binders need a job.
- [ ] XLSX verified by our own formula checker only; do a real Excel and LibreOffice open test.
- [ ] Core model comment lists old statuses (actual: prepared, in_review, approved, rejected).

Integrations ([integrations](open-items/integrations.md))
- [ ] All connectors tested against fakes only; they stay beta until real-account tests (R-06): Zoho, Drive, Outlook, inbound email.
- [ ] Gmail API not implemented. Tally: no inventory vouchers, bill-wise, cost centres, multi-currency; fixtures are synthetic.
- [ ] ITR export: ITR-1 only, FY up to 2025-26; ITA 2025 years refuse; no tax computation or bank/verification blocks.
- [ ] Token-lookup SECURITY DEFINER functions are installed via `after_create` DDL only (fresh DB or reset); add to `migrate.TOKEN_LOOKUPS`.
- [ ] Rate limiting fails open when Redis is down (header `X-RateLimit-Status: degraded`); alert on it.

Platform ([platform](open-items/platform.md))
- [ ] GST invoicing for customer payments not built.
- [ ] Custom-domain automatic TLS not built; the retention scheduler (`python -m taxai.retention.scheduler`) must be scheduled daily.
- [ ] Messaging and Razorpay run in console / fake mode until live credentials exist.

Mobile and web ([mobile README](../apps/mobile/README.md), [web README](../apps/web/README.md))
- [ ] Store builds, push credentials and final bundle ids not done; on-device quality thresholds calibrated on synthetic pages only.

Dev environment
- [ ] MinIO image unavailable, so dev uses local encrypted disk; the S3 adapter is untested against real AWS. No LibreOffice or Tesseract on the dev machine.

## E. Production hardening before real client data

- [ ] Independent penetration test and tenant-isolation (RLS) review; fix findings.
- [ ] Alembic baseline: replace `migrate --reset` / create_all with versioned migrations, including the FTS index, token-lookup functions and DDL listeners.
- [ ] KMS-backed `TAXAI_MASTER_KEY`; no dev key in prod; `TAXAI_ENV` set for prod. Rotation is built (key id per blob, `TAXAI_PREVIOUS_MASTER_KEYS`, `python -m taxai.rekey`; procedure in `taxai/rekey.py`); schedule it (e.g. yearly) and run it once in staging.
- [ ] TLS everywhere (API, web, DB, Redis, S3), plus custom-domain TLS if branding domains are offered.
- [ ] Backups and a restore drill for Postgres and S3 (with versioning); retention scheduler and demo purge scheduled.
- [ ] Reverse-proxy `X-Forwarded-For` trust configured so rate limits (public tool, API, demo) see the real client IP.
- [ ] `TAXAI_CLAMAV_REQUIRED=true` with a running ClamAV and signature updates; `TAXAI_WEBHOOK_ALLOW_HTTP=false`.
- [ ] Run a worker process (`TAXAI_JOBS_INLINE=false`) with Redis HA, job-failure alerting and queue monitoring.
- [ ] Logging, metrics and alerts (rate limiter degraded, job failures, AI errors, webhook failures); PII-safe logs.
- [ ] Ship `corpus/`, `packages/rulepacks` and `packages/templates` in the production image (or set the `_DIR` variables).
- [ ] Production DB roles: app role under RLS; owner role only for migrations and the scheduler.
- [ ] Disaster-recovery and incident-response runbook; DPDP breach-notification process.
- [ ] Load test: large reconciliations, large uploads (`TAXAI_MAX_UPLOAD_MB`), 500-page PDFs, AI cost caps.
- [ ] Rebuild web and mobile with production API URLs (inlined at build time); verify CORS via `TAXAI_WEB_ORIGIN`.
- [ ] Confirm demo firms are isolated and purged (G-01) in the production configuration.
