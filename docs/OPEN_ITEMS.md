# Open items for the final review with the user

Collected during the build. Nothing here blocks development (offline/sandbox modes are used meanwhile).
Module owners add detail in `docs/open-items/<module>.md`.

## Credentials / `.env` values to provide
- `TAXAI_ANTHROPIC_API_KEY`: Claude API key (AI features run offline/deterministic without it).
- `TAXAI_MASTER_KEY`: production 32-byte key (KMS) replacing the dev key.
- SMTP / email provider, Expo push credentials, Razorpay keys, Zoho OAuth app, Google OAuth (Drive/Gmail),
  Microsoft Entra app (Outlook), WhatsApp Business, SMS DLT. Details per module.

## Decisions / approvals
- CA / tax SME sign-off on rule packs, tax calculator test vectors, and checklist templates (R-01).
- Data retention (Anthropic ZDR) and India data residency.
- Production hosting (AWS Mumbai), domain, app store accounts.

## Known environment limits (dev machine)
- MinIO image no longer on Docker Hub, so dev uses encrypted local-disk storage; production uses the S3 adapter.
- No LibreOffice / Tesseract installed, so spreadsheet recalculation and OCR fall back as documented by modules.
