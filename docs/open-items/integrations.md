# INTEG open items: imports/exports, external integrations, public API, webhooks

Module: `services/api/taxai/integrations/`. Tests: `services/api/tests/test_integrations_*.py` (no network: every
connector goes through `taxai.integrations.config.http_client()`, and tests inject an `httpx.MockTransport`).
Status: everything below is built and tested against fakes or sandboxes. It stays **beta** until it has been
tested against real accounts (R-06).

## 1. Environment variables (`.env`, prefix `TAXAI_`)

| Variable | Used by | Notes |
|---|---|---|
| `TAXAI_PUBLIC_API_URL` | Zoho redirect default | Public base URL of the API, e.g. `https://api.example.in` |
| `TAXAI_ZOHO_CLIENT_ID`, `TAXAI_ZOHO_CLIENT_SECRET` | F-046 | From the Zoho API console, **India** DC (`https://api-console.zoho.in`) |
| `TAXAI_ZOHO_REDIRECT_URI` | F-046 | Default `{PUBLIC_API_URL}/v1/integrations/zoho/callback`. Must exactly match the console entry |
| `TAXAI_ZOHO_ACCOUNTS_URL` / `TAXAI_ZOHO_API_URL` | F-046 | Defaults `https://accounts.zoho.in` / `https://www.zohoapis.in`. Tokens from other DCs are refused |
| `TAXAI_ZOHO_SCOPES` | F-046 | Default `ZohoBooks.settings.READ,ZohoBooks.banking.READ,ZohoBooks.accountants.READ`. Any non-READ scope is refused |
| `TAXAI_INBOUND_EMAIL_DOMAIN` | F-008 | e.g. `in.yourdomain.in`. MX records must point to the inbound provider |
| `TAXAI_INBOUND_WEBHOOK_SECRET` | F-008 | HMAC secret for the generic raw-MIME relay format (below) |
| `TAXAI_MAILGUN_SIGNING_KEY` | F-008 | Mailgun "HTTP webhook signing key" (when Mailgun Routes are used) |
| `TAXAI_INBOUND_MAX_SKEW_SECONDS` | F-008 | Default 300. Replay window for webhook timestamps |
| `TAXAI_GOOGLE_DRIVE_API_URL`, `TAXAI_GRAPH_API_URL` | F-008 | Defaults are the public Google/Microsoft endpoints |
| `TAXAI_ITD_SOFTWARE_ID` | F-047 | Software id issued by the Income Tax Department to a registered utility (`CreationInfo.SWCreatedBy`) |
| `TAXAI_API_DEFAULT_RATE_PER_MINUTE` | F-048 | Default 120 requests/min per API client (token bucket, burst = limit) |
| `TAXAI_WEBHOOK_ALLOW_HTTP` | F-048 | Default false (https only). Never enable in production |

## 2. External accounts and approvals needed (user action)

### Zoho Books (F-046)
1. Create a **Server-based Application** at `https://api-console.zoho.in`. Set the redirect URI. Copy the client id and secret.
2. Scopes requested (read-only, least privilege): `ZohoBooks.settings.READ` (list organizations),
   `ZohoBooks.banking.READ` (bank accounts and bank transactions), `ZohoBooks.accountants.READ` (journals).
   Nothing is ever written to Zoho.
3. A Zoho Books admin of the client's organisation approves the consent screen. Firms whose Zoho account is on
   another data centre (`.com`, `.eu`) are refused on purpose (India data residency). Supporting them later is a config change.
4. Zoho API limits (about 100 requests/min per org, plus daily caps by plan) apply. A sync stops with a clear error on HTTP 429.
5. To validate with a real org: confirm the `banktransactions` field `debit_or_credit` (books perspective) and the
   `date_start`/`date_end` filters. Dates are also filtered on our side, so the sync stays correct either way.

### Google Drive (F-008)
1. Google Cloud project, then **OAuth consent screen** (External), then enable the **Drive API** and the **Picker API**.
2. Use only the `https://www.googleapis.com/auth/drive.file` scope (non-sensitive: access is limited to files the user
   picks in the Google Picker). The browser gets the access token through Google Identity Services and sends it
   once to `POST /v1/integrations/drive/import`. The server never stores it.
3. Production still needs **brand verification** (domain ownership, privacy policy, homepage) before the
   "unverified app" warning goes away.
4. **Gmail API is NOT implemented.** Its scopes (`gmail.readonly`) are *restricted*: they need Google OAuth
   verification **plus an annual third-party security assessment (CASA, Tier 2/3)**, which costs money and takes
   weeks. The plan (decision 8) is forwarding inbox + Drive + Outlook first, and Gmail only after that verification.

### Microsoft Outlook / Graph (F-008)
1. Microsoft Entra ID **app registration** (multi-tenant). Add the SPA redirect URI. Add the delegated permission
   `Mail.Read` (and `offline_access` only if server-side refresh is added later).
2. Some client tenants need **admin consent**. Do **publisher verification** (Microsoft Partner Network id) so
   users don't see an "unverified" warning.
3. The browser gets the token with MSAL and sends it once to `POST /v1/integrations/outlook/import`. It is not stored.

### Inbound email provider (F-008)
1. Choose a provider (Mailgun, Amazon SES, SendGrid Inbound Parse, Postmark or Cloudflare Email Workers) and an
   inbound subdomain. Set MX records to the provider.
2. **Mailgun:** create a Route that matches `e-.*@<domain>` with the action
   `forward("https://<api>/v1/inbound/email?provider=mailgun")` (MIME mode, so `body-mime` is posted). Set `TAXAI_MAILGUN_SIGNING_KEY`.
3. **Any other provider:** relay the raw RFC 822 message to `POST /v1/inbound/email` with these headers:
   `X-TaxAI-Timestamp: <unix seconds>`,
   `X-TaxAI-Signature: sha256=<hex HMAC-SHA256(TAXAI_INBOUND_WEBHOOK_SECRET, "<timestamp>." + raw body)>`,
   and optionally `X-TaxAI-Recipient: <envelope recipient>`. An SES → S3 → Lambda relay or a Cloudflare Email Worker can do this.
4. SPF/DKIM checks are left to the provider. We accept any sender, because the address is a 120-bit secret
   and can be rotated (`POST /engagements/{id}/inbox-address/rotate`) or disabled by revoking its consent.

### Tally (F-045)
- **Supported, validated with synthetic fixtures only:**
  - Import: TallyPrime 2.x–5.x and Tally.ERP 9 XML (*Export → XML (Data Interchange)*). Covers vouchers with
    `ALLLEDGERENTRIES.LIST` or `LEDGERENTRIES.LIST`, ledger masters (`LEDGER`), UTF-8 or UTF-16, and Tally's
    control-character references (`&#4;`).
  - Import: Day Book in *ASCII (Comma delimited)* format, via the mapping `builtin:tally-daybook-csv-v1`.
  - Export: an `Import Data` envelope of `VOUCHER`s (Accounting Voucher View). Import it in TallyPrime with
    *Gateway → Import → Transactions*, or POST it to the Tally XML server on port 9000.
- **Needed from the user:** the target Tally version (decision for P7) and anonymised real exports from it
  (Day Book and masters). Use these to promote the fixtures to validated samples and to import our export into a live TallyPrime.
- Not supported yet: inventory/stock vouchers (they are reported as warnings), bill-wise details, cost centres, multi-currency rate details.
- UTF-16 files are transcoded to UTF-8 before storage, because the upload scanner accepts UTF-8 text only.
  The document gets a quality flag that records this.

### Tax-software exports (F-047)
- The **ITR JSON mapping is a DRAFT** (`IN-ITR1-JSON@2026.0-draft`, status
  "draft – validate against the current Income Tax Department schema"). It covers ITR-1 only, for FY ≤ 2025-26 (ITA 1961).
- The field names follow the department's ITR-1 JSON schema (`PersonalInfo`, `ITR1_IncomeDeductions.GrossSalary`,
  `DeductionUs16ia`, `UsrDeductUndChapVIA.Section80C`, `TDSonSalaries.TDSonSalary[]`, `TDSonOthThanSals`, `TaxPaid.TaxesPaid`, …).
  **Needed:** the current schema (incometax.gov.in → Downloads → ITR JSON schema for the AY) and a CA/SME check of
  each path. Then validate our output against that schema in CI.
- **Not computed:** the tax computation, refund, and the bank/verification blocks. The filing utility or engine
  owns those (F-047 "doesn't replace filing engines").
- **ITA 2025 tax years (2026-27 onwards):** no mapping yet, so the export refuses and explains why in the reject report.
- `CreationInfo.SWCreatedBy` needs an ITD-registered software id (`TAXAI_ITD_SOFTWARE_ID`). Until then the JSON is
  for review or for import into a registered utility, and the reject report carries a warning.
- Vendor-specific formats (Winman, Genius, Taxmann, …) need published specs or partnerships. Until then the generic
  mapped CSV/XLSX (`IN-GENERIC-TAX@1.0`) is the interchange format.

## 3. Interfaces for other modules (please align)
- **DOCAI-A field keys used by F-047:** `employee_pan|pan`, `employee_name`, `gross_salary`, `salary_17_1`, `perquisites_17_2`,
  `profits_17_3`, `standard_deduction`, `entertainment_allowance`, `professional_tax`, `income_chargeable_salary`,
  `house_property_income`, `income_other_sources`, `deduction_80c|80ccd1b|80d|80g|80tta|80ttb`, `advance_tax`,
  `self_assessment_tax`, `employer_tan`, `employer_name`, `tds_salary|total_tds`. 26AS/AIS TDS comes from
  `transactions` (source_kind `26as`/`ais`, `tax_id`=TAN, `tax_paise`, `section`). Fields with other keys are listed as "unmapped".
- **What "verified" means for exports:** a field counts as verified when its status is `confirmed` or `corrected`.
  A transaction counts as verified when its document's status is `ready`.
- **Parsers (stage 60) must not delete INTEG rows when they reprocess a document.** Our rows have `parser_version` values
  `integ-import/1.0`, `integ-tally/1.0` or `integ-zoho/1.0`. The parsers' delete-then-insert should be limited to their own parser_version.
- **New `documents.source` values:** `zoho` (sync snapshot JSON) and `api` (public API upload). Email, Drive and
  Outlook use the existing `email`, `drive` and `outlook`.
- **Webhook events:** `document.processed`, `recon.completed`, `workpaper.status_changed`, `ping`. Payloads contain ids
  and status only, never document content.

## 4. Core change requests
1. Add `integ_api_client_lookup → integ_api_clients` and `integ_inbox_lookup → integ_inbox_addresses` to
   `migrate.TOKEN_LOOKUPS`. For now, `integrations/models.py` installs the same SECURITY DEFINER functions through
   `after_create` DDL on those tables, so they exist only when the table is created (fresh DB or `--reset`).
2. Make webhook retry depth configurable per job kind. Webhooks use core `taxai.jobs` retries
   (`MAX_ATTEMPTS = 3`, backoff 15 s / 45 s). A longer schedule (for example 6 attempts over about 1 hour) would suit receivers better.
3. Optional: give `ingest(..., process: bool = True)` a flag so that import source files (CSV/XLSX/XML that INTEG maps
   itself) are not also parsed by the generic pipeline. This avoids duplicate transactions if a parser recognises them.

## 5. Security notes
- API keys and inbox tokens are stored as SHA-256 hashes only. OAuth tokens and webhook secrets are encrypted with `encrypt_str`.
  Drive and Graph user tokens are never stored.
- Webhook targets must use https and a public host. Literal private IPs are refused when the webhook is created,
  and DNS is re-checked on every send (SSRF guard).
- Tally XML with a DOCTYPE or ENTITY is refused (no entity expansion). CSV, XLSX and XML are parsed in the sandbox child process.
- Exports guard against spreadsheet formula injection: text cells starting with `= + - @` get a leading `'`, and
  our own round-trip mapping strips it again.
- Rate limiting fails open, with the header `X-RateLimit-Status: degraded`, when Redis is unavailable. This is logged; alert on it in production.
