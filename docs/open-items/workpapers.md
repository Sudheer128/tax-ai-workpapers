# Open items: Workpapers (WP)

## Needs SME / CA sign-off (R-01)
- `packages/templates/*.json` built-ins (income-tax summary, bank tie-out, TDS schedule, GST 2B schedule):
  row choices, labels, and the 0-paise tie-out tolerances.
- TDS section labels for the Income-tax Act 2025 (`lookups.tds_sections.ITA2025`). They map old sections to
  s.392 / s.393 and are marked "mapping pending SME review". Form 26AS → Form 168 naming also needs confirming.
- Completeness score weights (evidence 30, matching 25, review 25, exceptions 20) and the cap of 50 when any
  critical gap exists (`taxai/workpapers/completeness.py`). A missing required checklist item counts as critical.
- Consolidation rules: ledger sign convention (Dr +, Cr −), intercompany auto-match (same amount, opposite
  direction, counterparty name/PAN/GSTIN/TAN, ±7 days). Differences are explained, never auto-adjusted.

## Decisions for the user
- Marketplace curators: set `TAXAI_MARKETPLACE_CURATOR_FIRMS` (comma-separated firm ids) to name the firm(s) whose
  reviewers may publish templates. Until it is set, nothing can be published.
- The marketplace catalogue (`wp_marketplace_templates`) is a global table like `rule_packs` (DSL only, no client
  data); firm-private templates (`wp_firm_templates`) are tenant-scoped with RLS.
- Workpaper statuses used: `prepared → in_review → approved | rejected` (rejected can be resubmitted). The core
  model comment still says `draft | in_review | approved`.

## Integration notes
- Field keys expected from parsers (DOCAI-A): `gross_salary`, `tds_on_salary` (Form 16) and the catalogue in
  `taxai/workpapers/dsl.py:FIELD_KEYS`. Keys found in the database are accepted too.
- GST templates read `extra.igst_paise`, `extra.cgst_paise`, `extra.sgst_paise` and `tax_paise` on `gstr2b` /
  `purchase` transactions.
- Endpoints added beyond the contract (needed for F-026 verification and notes):
  `GET /engagements/{id}/roll-forward`, `POST /roll-forward/{item_id}/verify`,
  `GET|POST /engagements/{id}/workpaper-notes`, `POST /workpaper-notes/{id}/verify`.
  `POST /engagements/{id}/workpapers` also accepts an optional `version`; `POST /templates/compose` an optional
  `engagement_id` (preview); `POST /marketplace/templates` takes `{dsl, visibility: public|private, origin}`.
- Generation is synchronous in the request. Large binders (many source pages) should move to a job.

## Environment limits
- No LibreOffice: XLSX verification uses our own formula checker (`taxai/workpapers/verify.py`), which parses
  every formula, rejects `#REF!` and invalid ranges, and evaluates SUM/SUBTOTAL/ABS/MIN/MAX/ROUND and arithmetic to
  prove the totals equal the engine's paise totals. A real Excel/LibreOffice open test is still worth doing.
