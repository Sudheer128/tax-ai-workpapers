# RECON open items

Module: `services/api/taxai/recon/` and `packages/rulepacks/`. Tests: `services/api/tests/test_recon*.py`.

## Needs SME / user decision (R-01)
- **Rule packs are `draft`.** `IN-ITA1961-FY2025-26` and `IN-ITA2025-TY2026-27` hold engineering defaults. Every
  run reports `sme_approval_required: true`. A CA / tax SME has to review these:
  - Bank vs books: exact amount, date window ±3 days, reference match within 10 days.
  - AIS vs books: ₹1 tolerance, ±7 days.
  - TDS (26AS vs books, Form 16 vs 26AS): aggregated by TAN + section + FY quarter, ₹1 tolerance on both the
    amount and the TDS.
  - GSTR-2B: GSTIN + invoice number, ₹1 tolerance on the taxable value and the total tax, and the month must match.
  - Severity thresholds: ₹10,000 medium, ₹1 lakh high, ₹10 lakh critical.
- **ITA 2025 section mapping is unverified.** The draft maps 1961 TDS sections to 392 (salary) and 393 (other
  payments), so old and new numbering compare equal. If the SME wants sub-clause granularity (e.g. 393(1) table
  rows), add aliases to the pack. Form 26AS is renamed Form 168 under the new Act, but the canonical `source_kind`
  stays `26as`.
- **Approving a pack** means setting `rule_packs.status='approved'` and `approved_by` in the DB. On purpose, there
  is no API for this yet. Decide who may approve and whether an admin UI is needed. Approved versions are
  immutable: changing their content requires a new version, and `sync()` refuses an edited approved version.
- **Years without a pack** (e.g. FY 2024-25) get HTTP 422 "no rule pack". Earlier years need their own reviewed
  pack or an `applies_to` extension.

## Assumptions other modules should know
- Direction conventions: bank rows use the bank's view (`cr` = deposit). Ledger rows for bank_vs_books use the
  books' view (`dr` = money into the bank account), so the pack says `direction: opposite`. If parsers emit the
  ledger in the bank's view instead, change the pack to `same`.
- bank_vs_books uses **all** `ledger` rows of the engagement. If parsers emit a multi-account ledger, they should
  either emit only the bank-book rows as `ledger` or set `account_code`, and a `right_filter` on account should be
  added.
- GST: `reference` = invoice number, `tax_id` = supplier GSTIN, `amount_paise` = taxable value, `tax_paise` = total
  tax, `extra.tax_period` = return period (e.g. `052025`). Without it, the period comes from the month of
  `txn_date`.
- TDS: `tax_id` = deductor TAN, `section` = TDS section, `tax_paise` = TDS. Without `extra.period`, the period is
  the FY quarter of `txn_date`.
- Rows of documents with status `duplicate` or `rejected`, and rows with `superseded=true`, are skipped.
- Exceptions that no longer occur are set to status `obsolete` (a new value besides open/resolved/waived). Gates
  such as the WP export block should count `status == 'open'`. Obsolete rows are kept for history and restored to
  their prior status if they reappear.
- Exception and match explanations and details are stored in the recon-owned table `recon_details`, because the
  core tables have no column for them.
- Permissions: `read` to view; `write` to run, recode transactions, assign and resolve; `review` to waive and
  reopen.

## Core change requests (optional, not blocking)
- Add `explanation TEXT` and `details JSONB` to `matches` and `exceptions`. This would remove the need for
  `recon_details`.
- Document the `obsolete` exception status in `models.py`.
- A shared `seed_transactions` test helper in `tests/helpers.py`. Recon has its own in `taxai/recon/samples.py`.

## Known gaps
- Text similarity (rapidfuzz) only ranks suggestions. There is no ML ranking (AI-07's "optional ML") yet.
- Reconciliation runs synchronously in the API request. It took about 1.7 s for 3,000 × 3,000 rows in a local
  benchmark. A background job is advisable for very large books.
- No out-of-period detection for rows outside the FY.
- F-020's "totals against source download" check needs the AIS total fields from the parsers. The recon side
  compares totals by information code (section) between AIS and books.
- Public tool (F-061): the rate limit is a fixed 20 requests per minute per IP. It fails open when Redis is down.
  The client IP is taken from the socket, so behind a proxy the trusted `X-Forwarded-For` handling must be
  configured at deploy time.
