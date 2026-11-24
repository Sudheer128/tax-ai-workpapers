# Integration notes (integrator's checklist while merging module branches)

End-to-end proof: `services/api/tests/test_integration_e2e.py` (real synthetic packs, real pipeline, recon,
workpapers and demo; offline AI).

## Resolved (integration pass after the nine-module merge)
- [x] Canonical field keys = parser keys (`taxai.parsers.registry.expected_fields`). docai `FIELD_SPECS` renamed to
  them (account_masked, tds_total, total_taxable_income, ltcg_total/stcg_total, financial_year); parser criticality wins
  for keys it publishes, docai-only critical keys (GSTR-2B itc_available, investment proofs) stay critical.
- [x] Structured files (CSV/XLSX/JSON/TXT): row/cell snippet counts as source location (stage 75 and eval harness).
- [x] INTEG rows (`parser_version` `integ-*`) are never deleted/duplicated by stage 60; a document with such rows is
  skipped; a mapped import replaces the generic parser rows of its document. `ingest(process=False)` deliberately
  NOT added: it would skip the stage-10 malware scan and stage-12 demo guard.
- [x] Page metering has one owner (billing, `document_processed` hook); stage 60 and WP no longer meter.
- [x] Exception status `obsolete` counts as closed: WP gate, AI evidence suggestions and overdue tasks use `open` only;
  WP DSL filters accept `obsolete`. Tested.
- [x] Ledger sign convention: parsers emit books view (bank-ledger Debit = money in), packs say `direction: opposite`
  (unchanged). bank_vs_books on the `bank_vs_books` pack finds exactly the planted discrepancies (tested).
- [x] bank_vs_books account filter: `left_scope: bank_named_in_books_ledger` (statement bank name in a books ledger
  name; keeps everything when nothing can be tied). Counterparty fallback pairing for amount mismatches.
- [x] Form 16 rows carry `extra.period` (FY quarter) so form16_vs_26as aggregates by quarter.
- [x] WP template income_tax_summary 1.1.0 uses `tds_total`; `FIELD_KEYS` = canonical catalogue; manifest
  `totals_check` for the mismatched-total KPI; `DEMO_TEMPLATE_CODE = income_tax_summary`.
- [x] AI taxcalc `FIELD_MAP` and INTEG F-047 ITR export keys aligned (`tds_total`, `income_chargeable_salaries`;
  26AS `total_tds` no longer treated as salary TDS); superseded documents excluded from taxcalc figures.
- [x] Demo (T-010) runs for real: 9-file pack -> bank_vs_books + form16_vs_26as -> workpaper -> download.
  ais_vs_books / 26as_vs_books are not run by the demo (its only books are a bank-account ledger).
- [x] F-057 eval harness: pipeline criticality, structured citations, labelled computed/derived values not scored as
  hallucinations; synthetic `eval` pack (all formats) passes all thresholds.
- [x] F-013: a person's version link clears a leftover near-duplicate link to the same/superseded document.
- [x] A document with review-class parser warnings no longer flips to `ready` just because its fields were confirmed
  (INTEG exports treat `ready` as verified).

## Left open
- [x] Reviewer action POST /documents/{id}/accept-warnings {reason}: review role, fields answered first, warnings kept as `accepted:parse:...`, audited (tests/test_accept_warnings.py).
  Product decision needed (who may accept, audit wording).
- [ ] ais_vs_books / 26as_vs_books treat every `ledger` row as books income; they need an income-ledger filter
  (account_code or ledger type) before they are meaningful when the books include a bank-account ledger.
- [ ] Bank-to-ledger account tie is name-based; set `account_code` on both sides when real ledgers name accounts
  differently. Rule-pack changes (scope, counterparty fallback) are draft and need SME review (R-01).
- [x] Draft rule pack IN-ITA1961-FY2024-25 derived from FY2025-26 (same Act); SME review pending (tests/test_rulepack_fy2425.py).
- [ ] Reconciliation runs in-request (~1.7 s for 3k×3k); consider a background job for very large books.
- [ ] Core change request: explanation/details columns on matches/exceptions (now in `recon_details`).
- [ ] Public tool rate limit uses the socket IP; configure proxy headers at deploy.
- [ ] Eval scores on synthetic packs prove the harness, not real-world accuracy (needs anonymised real samples).
