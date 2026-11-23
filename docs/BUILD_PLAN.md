# Build Plan v2: AI Tax Document → Workpaper Product (ALL features, web + mobile)

Source of truth: `AI_Tax_Document_Workpaper_Product_Tracker.xlsx` (v0.1).
**Scope: everything in the Excel.**
- All **65 features**: MVP 49 (30 P0 + 19 P1) and V2 16 (3 P1 + 13 P2).
- All 12 AI specs (AI-01..AI-12) and all QA tests T-001..T-012, plus new T-013..T-028 for V2.
- KPIs, risk gates R-01..R-08, operating decisions D-01..D-07.
- **Web app + mobile app (iOS & Android).**

Status: PROPOSED v2, 2026-11-23 (replaces v1, which was MVP-only). Awaiting approval of §10.

---

## 1. Strategy in one paragraph
Build in **two release trains on one architecture**. Train 1 (Phases 0–7) is the MVP, which goes to a 5-firm pilot as soon as it passes its gates. Train 2 (Phases 8–12) adds the 16 V2 features in 5 waves while the pilot runs, each shipped behind per-firm feature flags. Because V2 is now in scope, the **foundations are designed for V2 from day one** (§3), so V2 is additive work, not a rewrite. Long-lead external approvals for V2 start in Phase 0 (§8).

## 2. Non-negotiable engineering rules (from the Excel)
1. **Money is deterministic.** Integer paise + `Decimal`. No LLM computes or changes a total (AI-04, AI-07, R-03).
2. **Every number has provenance** (file → page → box → snippet → parser version), or it is `null` (AI-02, AI-03).
3. **Low confidence → review queue.** Export is blocked while a critical amount is unresolved (F-012, R-03).
4. **Tenant isolation in the DB** (Postgres RLS), proven by negative tests (F-049, T-001).
5. **AI only via our gateway**: redaction, provider allowlist, per-firm AI switch, metadata-only logs, cost meter (F-052).
6. **Draft vs Approved everywhere.** Maker-checker (F-039). Nothing is ever auto-sent or auto-filed (F-043, AI-11).
7. **Everything versioned** (jurisdiction, tax year, parser, rule pack, template, model route), so every output is reproducible (F-058).
8. **Append-only audit events** (F-040).
9. **Synthetic data first.** No real client data before the security gate (R-02, D-05).
10. **Acceptance criteria (Excel column K) = automated tests.** Done means the test is green.
11. **AI never asserts fraud, law or advice as fact.** Hints are informational, legal answers are cited or abstained, and scenarios show their assumptions (F-017, F-036, F-037).

## 3. Design for V2 from day one (the key change vs v1)
| Foundation built early | Built in | Makes these V2 features additive |
|---|---|---|
| Engagement → **Entity** hierarchy (parent / branch / group) in the schema | P0–P1 | F-030 consolidation |
| **Jurisdiction + tax year + rule pack** attached to every computation; covers both the Income-tax Act 1961 years and the **Income-tax Act 2025** (from 1 Apr 2026: "tax year", renumbered sections/forms, e.g. 26AS → Form 168; SME to confirm) | P0, P4 | F-029, F-036, F-037, F-047 |
| **Workpaper template DSL** (declarative JSON: sheets, schedules, formulas over canonical fields; no code execution) | P4 | F-038 (LLM writes DSL, validator checks), F-063 (shareable and sandboxed by design), F-030 |
| **Deterministic tax-computation package** `taxcalc` (slabs/rates by tax year, SME test vectors) | P4 skeleton | F-029, F-037 |
| **Source-connector interface** for ingestion (upload, portal, mobile camera, mobile share-sheet, email inbox, Drive, Outlook) | P2 | F-008 |
| **AI gateway with a routing table** + eval harness scoring each route | P3 | AI-12 vendor-neutral routing |
| **Versioned `/v1` API**, scoped tokens, idempotency keys | P1–P2 | F-048 public API / webhooks |
| **Tenant theming tokens** (logo, colours) in web + mobile | P1 | F-056 white-label |
| **Outbox / notification service** with mandatory "approved by human" state (email, push; later WhatsApp/SMS) | P5 | F-043 |
| **Per-firm feature flags** | P0 | safe rollout of every V2 wave |
| Event stream (audit + analytics) | P2, P6 | F-065 attribution |

## 4. Architecture
```
Mobile (React Native/Expo) ─┐                        ┌─► PostgreSQL 16 (RLS, FTS)
Web (Next.js) ──────────────┼─► API /v1 (FastAPI) ───┼─► Object storage (S3/MinIO, encrypted)
Public API / webhooks (V2) ─┘          │             └─► Redis job queue ─► Workers:
                                       │                 scan → classify → OCR/extract → reconcile → export
                                       └─► AI Gateway (redact, route, meter) ─► Claude API / (AI-12) other routes
```
| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2; Celery + Redis workers with idempotency |
| Data | PostgreSQL 16 (RLS, full-text search for RAG retrieval); S3-compatible storage (AWS Mumbai in prod) with envelope encryption |
| Upload safety | ClamAV, MIME/size checks, parsing in an isolated resource-limited subprocess |
| Documents | PyMuPDF (text + boxes), Tesseract/PaddleOCR incl. Indian-language packs (F-016), pdfplumber tables, Claude vision for hard pages mapped back to OCR boxes |
| LLM | Anthropic Claude via official SDK, default `claude-opus-5-5`; structured outputs for extraction; native PDF citations for Ask-docs and law research |
| Exports | openpyxl formula workbooks verified by headless LibreOffice; pypdf/reportlab binders; ITR JSON (official schema) for F-047 |
| Web | Next.js + TypeScript + Tailwind; PDF.js evidence viewer with box highlights |
| Mobile | React Native + Expo (iOS + Android), EAS cloud builds, push, camera scan, share-sheet intake, secure storage, biometric unlock |
| Auth | argon2id, TOTP MFA, sessions + scoped API tokens, RBAC (firm_admin / preparer / reviewer / client; API client roles in V2) |
| Quality | pytest, Playwright (web), Detox/Maestro (mobile), eval harness, GitHub Actions CI |
| Local dev | Docker Desktop: Postgres, Redis, MinIO, ClamAV |

### Repository layout
```
Tax_AI_Project/
  apps/web/            Next.js: app, client portal, demo, SEO tools, marketplace UI
  apps/mobile/         React Native + Expo
  packages/shared-ts/  types, API client, validation (web + mobile)
  services/api/        FastAPI modules: tenancy, auth, engagements, entities, documents, ingestion,
                       extraction, reconciliation, workpapers, templates, review, copilot, research,
                       taxcalc, ai_gateway, integrations, exports, notifications, public_api,
                       billing, audit, analytics, referrals
  services/worker/
  packages/rulepacks/  versioned jurisdiction/tax-year rule packs (SME-approved)
  packages/parsers/    AIS, TIS, 26AS/Form 168, Form 16, GSTR-2B, bank formats, Tally, Zoho
  packages/templates/  workpaper template DSL + built-in templates
  corpus/              curated law/circular corpus with effective dates (F-036)
  data/synthetic/      synthetic document generator + sample packs (incl. Indian languages)
  evals/               gold sets + harness
  tests/acceptance/    one test per F-xxx and T-xxx
  infra/  docs/
```

## 5. Phases: all 65 features

### Train 1: MVP (pilot release)
| # | Phase | Features finished | QA / AI | Mobile track | Rough size* |
|---|---|---|---|---|---|
| 0 | Setup + V2-ready foundations (§3), feature flags, synthetic generator, fix Excel bugs, threat model, start long-lead items (§8) | (none) | | Expo scaffold, shared-ts | 2–3 days |
| 1 | Walking skeleton: Upload → Analyze → Download on synthetic data | F-002 | | Login, engagement list | ~1 wk |
| 2 | Secure platform | F-003, F-005, F-040, F-049, F-050, F-051, F-053, F-054 | T-001, T-009 | MFA, biometric, secure upload | ~1 wk |
| 3 | Document AI | F-052, F-009, F-010, F-011, F-012, F-013, F-014, F-015, F-018, F-057 | T-002, T-003, T-011 · AI-01, 02, 03, 09 | Camera scan + quality check | ~2 wks |
| 4 | India reconciliation & workpapers (+ template DSL, taxcalc skeleton) | F-019, F-020, F-021, F-022, F-023, F-024, F-025, F-026, F-027, F-044, F-058 | T-004, T-007, T-008, T-012 · AI-07 | (none) | ~2 wks |
| 5 | Review & Copilot (+ outbox service) | F-039, F-041, F-042, F-031, F-032, F-033, F-034, F-007, F-006 | T-005, T-006 · AI-04, 05, 06, 08 | Exceptions, evidence viewer, approvals, tasks, Ask-docs, push | ~1.5 wks |
| 6 | 3-step experience & growth | F-001, F-004, F-059, F-060, F-061, F-062, F-064 | T-010 · KPIs | Demo onboarding | ~1 wk |
| 7 | Integrations, billing, **MVP release gate** → pilot | F-045, F-046, F-055 | all T-001..T-012 | TestFlight / Play internal → stores | ~1.5–2 wks |

### Train 2: V2 waves (built while the pilot runs; ordered by demand and risk)
| # | Wave | Features | AI | New QA | Mobile track | Rough size* |
|---|---|---|---|---|---|---|
| 8 | **India compliance depth** (the V2 P1s, highest demand) | F-028 GST 2B matching, F-029 GST/TDS schedules, F-035 AI transaction coding | (none) | T-013, T-014, T-015 | Swipe approve/reject coding suggestions | ~2–3 wks |
| 9 | **Intake & client collaboration** | F-008 email/cloud ingestion, F-043 client comms assistant, F-056 firm-branded portal, F-065 referral/partner | (none) | T-016, T-017, T-018, T-019 | Share-sheet intake (WhatsApp/email attachments → app), approve drafted messages, in-app firm branding, invite links | ~2 wks |
| 10 | **Document intelligence depth** | F-016 multilingual OCR, F-017 tamper/anomaly hints | AI-10, AI-12 | T-020, T-021, T-022 | Multilingual capture | ~1.5–2 wks |
| 11 | **Platform & ecosystem** | F-048 webhooks/public API, F-030 consolidated workpapers, F-038 NL workpaper builder, F-063 template marketplace, F-047 tax software exports | (none) | T-023..T-027 | View-only for consolidated packs | ~3–4 wks |
| 12 | **Tax intelligence** (XL, highest legal risk, last) | F-036 law research with effective dates, F-037 tax planning scenarios | AI-11 | T-028 | Read cited research; view scenarios | ~3–4 wks + corpus curation |

Feature count: Train 1 = 49; Train 2 = 3+4+2+5+2 = **16**; total **65**.
\*Rough build-effort estimates with me writing the code and the user reviewing. Total ≈ **22–27 weeks**: MVP ≈ 10–12 weeks to pilot, V2 ≈ 12–15 weeks, plus mobile ≈ 4–5 weeks, mostly in parallel. Independent tracks (backend, web, mobile, SEO tools) can be built in parallel by sub-agents to compress this. The real critical path is the external inputs in §8.

Every V2 feature depends only on MVP features, so wave order is flexible. F-028 GST 2B can be pulled forward right after Phase 4 if pilot firms ask for it.

Deliberate deviations from the Excel roadmap (unchanged from v1):
- The P0s missing from every sprint (F-050, F-052, F-054, F-057) are scheduled.
- F-057 replaces F-056 in the "evals" phase.
- F-065 moves to V2 wave 9.
- F-054 moves before OCR.

## 6. V2 feature design notes
| Feature | Approach | Watch-outs / acceptance (col. K) |
|---|---|---|
| F-028 GST 2B matching | Parsers for GSTR-2B JSON/Excel + purchase register + invoices. Match on GSTIN + invoice no. (normalised) + date + taxable value/tax with tolerances. Categories: matched / partial / missing in 2B / missing in books / period mismatch | Match type, unmatched entries and tax period explicit. SME approves tolerances |
| F-029 GST/TDS schedules | Template-DSL schedules driven by rule packs (TDS sections & rates per tax year, incl. 1961 → 2025 Act section mapping) | Tax year + regulation version displayed. Rules SME-reviewed (R-01) |
| F-035 AI transaction coding | LLM suggests ledger/tax category using the firm's *own* past approved codings as examples (never cross-tenant). Confidence + reason. Approve / reject / bulk-correct feeds the firm's label set | Never auto-posts. Reviewer can approve, reject, bulk correct |
| F-008 Email/cloud ingestion | Start with a **per-engagement forwarding inbox** (no OAuth) + Google Drive picker + Outlook (Microsoft Graph). Gmail API comes after Google verification (restricted scopes need a security assessment) | Duplicates and wrong-client files flagged, never silently assigned. Explicit consent per source |
| F-043 Client comms assistant | Drafts specific follow-ups from open checklist gaps. Outbox requires human approval. Email + push first; WhatsApp Business (Meta verification, approved templates) and SMS (TRAI DLT registration) after registrations | No message auto-sent |
| F-056 Firm-branded portal | Tenant theme (logo/colours/emails) + custom domain via CNAME with automatic TLS. Mobile: in-app branding per firm (not separate store apps) | No data crossover between tenants |
| F-065 Referral/partner | Invite links/codes, attribution events, partner dashboard | Rewards never based on client data |
| F-016 Multilingual OCR | Language-pack OCR (Hindi, Marathi, Gujarati, Tamil, Telugu, Kannada, Malayalam, Bengali, Punjabi…) + Claude vision fallback. Per-language eval sets | Published benchmark by language and doc type. Needs labelled samples per language |
| F-017 + AI-10 Tamper/anomaly | Deterministic checks first: bank running-balance recompute, arithmetic totals, date sequence, PDF metadata/incremental edits, font inconsistencies. Then statistical outliers across periods | Informational flags only; never "fraud" |
| AI-12 Vendor-neutral routing | Gateway routing table per task (classify/extract/explain) chosen from eval results on quality, cost, latency and privacy. Optional local/self-hosted route for privacy-sensitive firms | No transmission to unapproved providers. Route changes need eval evidence + approval |
| F-048 Public API/webhooks | Expose `/v1` with OAuth client-credentials/API keys, scopes, idempotency keys, rate limits, HMAC-signed webhooks with retries, OpenAPI docs | Idempotency, retries, rate limits tested |
| F-030 Consolidation | Entity hierarchy, intercompany mapping, elimination entries as explicit rows with evidence | Differences explainable and traceable |
| F-038 NL workpaper builder | LLM converts the user's description → template DSL. Validator checks fields exist, formulas compile, sources resolve. Preview before export | Formula + source validation before export |
| F-063 Template marketplace | Templates are DSL only (no code), so sandboxed by design. Submit → review → publish with versioning. Curated/free first | Sandboxed, versioned, reviewed |
| F-047 Tax software exports | India: official ITR JSON schemas + mapped CSV/Excel. Vendor-specific formats only with published specs/partnerships. Each export produces a reject report | Versioned mapping with reject report. Doesn't replace filing engines |
| F-036 + AI-11 Law research | Curated corpus from official sources (Acts, Rules, CBDT/CBIC circulars, notifications) with effective-from/to dates and review status; retrieval + citations; abstain when uncited | No uncited legal claim. Expiry and review status recorded. Qualified reviewer workflow |
| F-037 Tax planning scenarios | Deterministic `taxcalc` (e.g. old vs new regime, by tax year) on verified figures; LLM only explains. Assumptions, formula and limitations shown. "Not filing advice" | Assumptions, formula and limitations visible |

## 7. How each feature gets built
Excel row → acceptance test (col. K + linked T-xxx) → backend/worker/web/mobile + audit events → tests + evals green → update the Excel tracker (Status, % Done, Sprint, dates) → update memory (session-log, current-status).

## 8. External inputs & long-lead items (start early: these set the real timeline)
| Needed by | Item | Lead time |
|---|---|---|
| P0 | Approve stack; install Docker Desktop; Git + private GitHub repo | days |
| P0 → P7 | Apple Developer ($99/yr) + Google Play ($25) accounts | days–2 wks (verification) |
| P3 | Anthropic API key; data-retention (ask about ZDR) and data-residency decision | days |
| P3–P4 | Real-format anonymised samples: AIS/TIS, 26AS/Form 168, Form 16, bank statements, ledgers, Tally | ongoing |
| P4, P8, P12 | **CA / tax SME** for rule packs, GST/TDS rules, taxcalc test vectors, law-corpus review (R-01) | engage now |
| P7 | Razorpay (or other) merchant account; Zoho developer app; target Tally version; AWS Mumbai account | 1–3 wks |
| P8 | GSTR-2B JSON/Excel samples + purchase registers (synthetic or anonymised) | ongoing |
| P9 | Google OAuth verification (+ security assessment for Gmail restricted scopes); Microsoft Entra app; inbound-email domain | **weeks** |
| P9 | WhatsApp Business API (Meta business verification, templates); SMS DLT registration (TRAI) | **weeks** |
| P10 | Labelled samples per Indian language | ongoing |
| P10 (opt.) | GPU hosting if a local model route is wanted (AI-12) | cost decision |
| P11 | Tax-software vendor specs/partnerships beyond ITR JSON | weeks–months |
| P12 | Corpus sources/licensing (official sources are fine; commercial databases need licences); legal review of disclaimers | weeks |
| Before real client data | Threat model sign-off, external pen test, privacy policy / DPDP Act review | 2–4 wks |

Business track (user-owned, parallel): SPR-00 interviews, 5 design-partner firms, lawful sample data.

## 9. Honest limits
- KPI accuracy targets need real labelled data. Code enforces and measures them but can't guarantee them.
- Tax and legal correctness needs SME sign-off. F-036/F-037 must never present as advice.
- Integrations and connectors stay "beta" until tested against real accounts (R-06).
- V2 waves 9, 11 and 12 depend heavily on third-party approvals. Those items are built and tested on sandboxes and switched on when approvals land.

## 10. Decisions needed
1. Stack: FastAPI + Next.js + PostgreSQL + React Native/Expo. **(recommended)**
2. Mobile scope: capture + review subset on mobile, authoring on web **(recommended)**, or full parity.
3. Release approach: MVP to pilot first, then V2 waves behind flags **(recommended)**, or hold everything until all 65 are done.
4. Docker Desktop install (or native Postgres/Redis).
5. Git: local now + private GitHub remote.
6. Anthropic API key by Phase 3; data retention/residency stance.
7. Messaging channels for F-043: email + push first, WhatsApp/SMS once registered **(recommended)**.
8. Email ingestion: forwarding inbox + Drive + Outlook first, Gmail API after Google verification **(recommended)**.
9. AI-12: cloud-only routes, or also a self-hosted model (GPU cost).
