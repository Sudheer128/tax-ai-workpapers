# DOCAI-A: parsers, synthetic data, pipeline stages 60 / 65

Owner module: `services/api/taxai/parsers/`, `services/api/taxai/synthetic/`.
Parser version stored on every row: `taxai.parsers.base.PARSER_VERSION` (currently `dpa-1.0.0`).

## Interfaces
- `taxai.synthetic.generate(pack, seed=1, fy="2025-26") -> list[SyntheticFile(filename, data, doc_type, truth)]`
  packs: `demo, bank_vs_books, ais_26as, gst, eval, multilingual, tampered`.
  CLI: `python -m taxai.synthetic --pack demo --out data/synthetic/demo [--seed N] [--fy 2025-26]` (`--pack all` too);
  writes the files plus `truth.json`.
- `taxai.parsers.registry.detect(filename, mime, data, pages) -> [(doc_type, score)]` (best first; `best()` applies
  `MIN_SCORE = 0.3`).
- `taxai.parsers.registry.parse(doc_type, filename, mime, data, pages, context=None) -> ParseResult(fields, transactions, warnings, doc_type, parser, parser_version)`.
  Never raises on bad input (`parse_error: ...` warning instead).
- `taxai.parsers.registry.expected_fields(doc_type) -> {field_key: critical}` (for stage 62 LLM fallback).
- `taxai.parsers.evaluate.compare(truth, result)` / `score(truth, result)` (for the F-057 eval harness).
- `taxai.parsers.normalize.*` pure helpers (tax-id validation incl. GSTIN check digit, `ref_key`, counterparty clean-up,
  bank narration parsing).

## Pipeline state contract
Stage 60 reads `state["data"]` (stage 10) and `state["pages"]` (stage 20; list of `pdf_extract` page dicts or ORM
`Page` rows). If stage 20 did not run it calls the sandbox itself, stores `Page` rows (only if none exist) and sets
`state["pages"]` and `state["pdf_meta"]`. It writes:
- `state["parse"] = {doc_type, parser, parser_version, field_count, transaction_count, warnings, missing_fields}`
- `state["missing_fields"]` (critical expected fields not found: for stage 62)
- `state["parse_result"]` (the `ParseResult` object)
- `state["needs_review"] = True` when a critical field is below 0.9 confidence or a review-class warning exists.
- parser warnings are mirrored into `documents.quality_flags` as `parse:<code>: <detail>` (replaced on each run).
- `UsageEvent(kind="page_processed", quantity=1, ref={document_id, page_no, engagement_id})` per page (one for
  non-PDF files), replaced on re-runs so retries are not double-metered.

Warning codes that route to review: `totals_mismatch, summary_mismatch, running_balance_break, closing_balance_mismatch,
carried_forward_mismatch, row_unparsed, missing_fields, period_mismatch, period_inconsistent, period_unverified,
invoice_value_mismatch, parse_error, no_table, date_outside_period`. Informational (tamper hints, never "fraud"):
`date_out_of_sequence, summary_only`.

Wrong-year **Form 26AS / Form 168** is rejected (`documents.status = rejected`, `error = "wrong_year: ..."`) before
any row is written. AIS / TIS / Form 16 for another year go to review (`period_mismatch`) instead.
Re-runs delete and re-insert this document's fields and transactions; fields a human `confirmed / corrected /
rejected` survive a re-parse. When `doc.version_of` is set the older document's transactions become `superseded`;
a document that already has a newer version keeps its rows superseded when re-processed.

## Canonical field keys (`extracted_fields.field_key`)
Critical keys are marked *.
| doc_type | fields |
|---|---|
| bank_statement | bank_name, account_masked*, ifsc, account_holder, period_from, period_to, opening_balance*, closing_balance*, total_debits, total_credits |
| ledger | entity_name, ledger_name, period_from, period_to, opening_balance*, closing_balance*, total_debit, total_credit |
| form16 | employer_name, employer_tan*, employer_pan, employee_name, employee_pan*, assessment_year* (ITA 1961) or tax_year* (ITA 2025), period_from, period_to, gross_salary*, standard_deduction, income_chargeable_salaries, total_taxable_income, tax_payable (net tax payable), tds_part_b, tds_total*; Part B: salary_17_1, perquisites_17_2, profits_17_3, exemption_10_5, exemption_10_13a, exemption_10_other, exemption_10_total, salary_current_employer, entertainment_allowance, professional_tax, deductions_16_total, house_property_income, income_other_sources, other_income_reported, gross_total_income, deduction_80c, deduction_80ccc, deduction_80ccd1, deduction_80ccd1b, deduction_80ccd2, deduction_80d, deduction_80e, deduction_80g, deduction_80tta, deduction_80ttb, deduction_via_other, deduction_via_total, tax_on_total_income, rebate_87a, surcharge, health_education_cess, tax_payable_before_relief, relief_89, tax_regime (`old`/`new`, derived from the 115BAC Yes/No) |
| form26as | pan*, assessee_name, financial_year*, assessment_year or tax_year, form_variant (`form26as`/`form168`), total_tds, total_amount_paid |
| ais | pan*, assessee_name, financial_year*, assessment_year, `summary.<information code>` (e.g. `summary.TDS-192`) |
| tis | pan*, assessee_name, financial_year*, assessment_year |
| gstr2b | gstin*, return_period* (`YYYY-MM`), total_taxable_value, total_igst, total_cgst, total_sgst |
| purchase_register / sales_register | entity_name, gstin, total_taxable_value*, total_invoice_value |
| invoice | supplier_name, supplier_gstin*, buyer_name, buyer_gstin, invoice_number*, invoice_date*, place_of_supply, taxable_value*, igst, cgst, sgst, total_amount* |
| salary_slip | employer_name, employee_name, employee_pan, pay_period* (`YYYY-MM`), basic, hra, special_allowance, gross_earnings*, provident_fund, professional_tax, tds, total_deductions, net_pay* |
| rent_receipt | receipt_no, receipt_date, tenant_name, landlord_name, landlord_pan, rent_amount*, period_from*, period_to*, property_address |
| capital_gains | broker_name, client_pan, financial_year, total_sale_value, total_cost, stcg_total*, ltcg_total* |

`data_type`: `money` (value_paise; negative = Dr / brackets / minus), `date` (value_date), `text`, `id` (upper-case,
no spaces). Years are text `YYYY-YY`. `extractor`: `parser` (read from the document, has page/bbox or a cell
reference in the snippet), `computed` (sum of rows when the document prints no total; snippet starts `computed:`),
`derived` (from another value, e.g. FY from AY).

Every type: labelled values the typed parser has no key for (`Label: value`, or a two-column `Label   value` line
on a text-layer page; a two-cell `label, value` row in the first 25 rows of a CSV / XLSX) become
`other.<slug of label>` (`extractor = generic`, confidence 0.7, never critical, status `auto`; money only for an
unambiguous amount, date only for a whole-value date, else text; max 60 per document). They are never routed to
review and are left out of the ITR export, the completeness score, the evidence-coverage KPI and the eval
metrics. A workpaper template may select an `other.*` key once the firm's data contains it.

## Transactions (`transactions` rows)
| source_kind | direction | notes |
|---|---|---|
| bank | as the bank prints it: withdrawal = `dr`, deposit = `cr` | balance_paise, reference = Chq/Ref column (or UTR/RRN from narration in stage 65, `extra.reference_from_narration`), `extra.value_date`, `extra.amount_bbox`, `extra.balance_bbox`, `extra.balance_break` |
| ledger | as the books print it: Debit = `dr`, Credit = `cr` (a bank-account ledger's Debit is the bank's deposit) | reference = voucher no, `extra.voucher_type` |
| form16 | `cr` | one row per quarter; amount = salary paid, tax_paise = TDS, reference = receipt no, section `192`, tax_id = employer TAN, `extra.quarter` |
| 26as | `cr` | tax_paise = tax deducted, section (`192`, `194A`... or `392`, `393(1)` for Form 168), tax_id = deductor TAN, `extra.booking_status/booking_date/tds_deposited_paise` |
| ais | `cr` | section = information code (`TDS-192`, `SFT-016(SB)`...), tax_id = TAN when given, `extra.quarter/status` |
| tis | `cr` | description = category; amount = derived value; `extra.processed_paise/accepted_paise/modified_by_feedback` |
| gstr2b | `dr` (credit notes `cr`) | reference = invoice no, tax_id = supplier GSTIN, tax_paise = IGST+CGST+SGST+cess, `extra.taxable_paise, igst/cgst/sgst/cess_paise, tax_period (return period YYYY-MM), invoice_period, supplier_period, place_of_supply, reverse_charge, itc_available` |
| purchase / sales | `dr` / `cr` | as gstr2b plus `extra.voucher_no/voucher_date`; tax_period = invoice month |
| invoice | `dr` | one row per invoice |
| capital_gains | `cr` | **new kind (see core change requests)**; amount = sale value, reference = ISIN, `extra.cost_paise/gain_paise/term/buy_date/quantity` |

Every row: `page_no` + `bbox` (PDF points, top-left origin, from PyMuPDF word boxes) for PDFs, or
`extra.source_ref = {sheet, row, cells{col: "Sheet!B12" | "row 12 col 2"}}` / `{path}` (JSON) / `{line}` (26AS text)
for structured files; `extra.snippet` holds the evidence text; `parser_version` always set.
Stage 65 adds `extra.ref_key` (matching key: "INV/25-26/0042" and "INV-25-26-42" both give `INV252642`),
`extra.raw_counterparty`, `extra.tax_id_kind` (pan/tan/gstin) and `extra.tax_id_invalid`.

## Core change requests
1. `transactions.snippet` column (CONVENTIONS requires a snippet on every row; kept in `extra.snippet` meanwhile).
2. Add `capital_gains` to the canonical `source_kind` list in CONVENTIONS.md.
3. Document the stage-state keys above (`pages`, `parse`, `missing_fields`, `parse_result`) in CONVENTIONS.md.

## Needs user / SME input
- Real (anonymised) samples of each bank's statement layout, TRACES 26AS text export, AIS JSON/CSV utility output,
  GSTR-2B JSON/XLSX, so the header aliases and JSON keys can be confirmed. The synthetic formats are modelled on
  the public layouts but are not byte-for-byte copies.
- Income-tax Act 2025 forms: Form 168 layout, section renumbering used for TDS (`192 -> 392`, `194A/194J -> 393(1)`
  here) and whether Form 16 is renamed: SME to confirm.
- Rules for which period mismatches should block vs review (currently only Form 26AS / 168 blocks).

## Known gaps / limitations
- Scanned / image documents: parsers work on OCR word boxes if stage 20 supplies them; no OCR here.
- Devanagari PDFs need a Devanagari font on the machine (Windows: Nirmala UI; Linux: Noto Sans Devanagari, or set
  `TAXAI_DEVANAGARI_FONT`). Without one the multilingual pack renders English labels and says so in
  `truth["limitation"]`. PyMuPDF does not shape conjuncts, so the Hindi glyphs look slightly off visually; the text
  layer is correct. Only Hindi is generated.
- Header detection is alias-based; unseen bank layouts with unusual column names fall back to `no_table` (review).
- CSV / JSON / TXT are parsed in-process with size limits (stdlib only); PDFs and workbooks are opened only in the
  sandbox child process.
