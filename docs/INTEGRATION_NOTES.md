# Integration notes (integrator's checklist while merging module branches)

## RECON (merged f3b7cb2, 54 tests green)
- [ ] Ledger sign convention: recon assumes ledger rows are the books view (`dr` = money into the bank). Check the DOCAI-A parsers and set the rule pack `bank_ledger_direction` (`opposite`/`same`) to match.
- [ ] Exception status `obsolete` (no longer occurs on rerun): export gates (WP) and AI suggestions must count only `open`.
- [ ] bank_vs_books uses all ledger rows; add an account filter for multi-account ledgers.
- [ ] No rule pack for FY2024-25 (422). Add one if taxcalc/years need it.
- [ ] Reconciliation runs in-request (~1.7 s for 3k×3k); consider a background job for very large books.
- [ ] Core change request: explanation/details columns on matches/exceptions (now in `recon_details`). Keep as is unless WP/AI need them.
- [ ] Public tool rate limit uses the socket IP; configure proxy headers at deploy.
