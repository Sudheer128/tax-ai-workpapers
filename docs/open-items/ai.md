# AI module: open items

Module: `taxai/ai` (gateway, routing, providers), `taxai/copilot`, `taxai/research`, `taxai/taxcalc`, `corpus/`.

## Credentials / configuration
- `TAXAI_ANTHROPIC_API_KEY`: without it the `anthropic` route is skipped and the deterministic `offline` route answers.
- `TAXAI_AI_PROVIDER`: `offline` forces every call offline (tests). Any other value means "use the per-firm routing table".
- `TAXAI_LOCAL_AI_URL` / `TAXAI_LOCAL_AI_MODEL`: optional self-hosted Ollama-compatible endpoint (AI-12 privacy route).
  This is set per deployment, never per firm (SSRF protection). GPU hosting is a cost decision (BUILD_PLAN D-09).
- `TAXAI_CORPUS_DIR`: defaults to `<repo>/corpus`. The production image must ship this folder.

## Decisions needed from the user
1. **Anthropic data retention / ZDR.** `GET /v1/ai/settings` describes provider retention in general terms
   ("per commercial terms; ZDR by agreement"). Confirm the contract (ZDR yes or no, region) and update
   `taxai/ai/api.py::DATA_HANDLING` with the exact wording.
2. **Consent gate.** Third-party cloud routes run only after a firm admin accepts the AI terms
   (`PUT /v1/ai/settings {accept_terms: true, consent_version: "2026-11-v1"}`). Until then, firms get the offline/local
   routes. Confirm this default, and supply the consent text that version `2026-11-v1` refers to.
3. **Images / PDFs sent unredacted.** Text is redacted before it leaves the platform. Image and base64-PDF blocks
   (for example OCR fallbacks from the docai module) cannot be text-redacted. They are counted as `unredactable_blocks`
   in usage metadata but still sent. Decide whether to block them for firms that need strict privacy.
4. **Names are not redacted.** Only PAN, Aadhaar, GSTIN, account numbers, e-mail addresses and phone numbers are
   replaced. Client and person names still reach the provider.

## SME review (R-01 release gate)
- `services/api/taxai/taxcalc/rates/IN-individual.json` is marked `draft – SME approval required`. The hand-computed
  vectors in `tests/test_taxcalc.py` (V1 to V14, rounding and surcharge marginal relief) need a CA's sign-off.
- Calculator scope gaps: no capital gains or special-rate income (so no 15% surcharge cap and no 87A exclusion for
  special-rate income). No HRA, 80CCD(2), 80G, 80E or 80TTB. Loss from house property is not supported. Only FY 2024-25
  and FY 2025-26 are covered. Tax year 2026-27 (Income-tax Act 2025) needs a new rate block.
- `corpus/in/*.json`: 16 seed entries, all `review_status: "unreviewed – SME must verify"`. Each `source_url` points to
  the official site's home page (incometaxindia.gov.in or cbic-gst.gov.in), not to a specific section page. An SME must
  replace these with deep links to the exact Act, section, notification or circular, check the effective dates, and set
  `review_status` plus a reviewer. There is no corpus entry yet for renumbered sections under the Income-tax Act 2025.
- The verified-field keys used by scenarios (`FIELD_MAP` in `taxcalc/scenarios.py`: `gross_salary`, `deduction_80c`, ...)
  must match the parsers module's field keys. The integrator should align them.

## Core change requests
- The full-text index `ix_pages_fts_english` on `pages` is created by a DDL listener in `copilot/models.py` that runs
  after the `pages` table is created. Existing databases need `python -m taxai.migrate --reset`, or a manual
  `CREATE INDEX ix_pages_fts_english ON pages USING gin (to_tsvector('english', text))`. The integrator may prefer to
  move this index into `taxai/models.py` (Page.__table_args__).
- `POST /v1/coding-suggestions/apply` writes `transactions.account_code`. RECON also edits that column through
  `PATCH /transactions/{id}`. Both paths audit the change.

## Known gaps
- Offline handlers are deterministic and extractive (no paraphrasing). They prove the guardrails, not answer quality.
- No eval harness scores the routes yet. `eval_score` values are supplied by the admin with each route change. Wiring in
  F-057 eval results is pending.
- Cost metering prices every token at Claude Opus 5.5 rates, including tokens served by a server-side fallback model.
