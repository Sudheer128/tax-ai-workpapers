# PLATFORM module: open items

Covers checklist, collab, portal, messaging, sharing, billing, analytics/KPIs, demo, branding, referrals, retention.
Everything runs today in sandbox / console / fake modes; the items below are needed to switch on real providers.

## Environment variables (all prefixed `TAXAI_`)

### Messaging (F-043)
| Var | Meaning |
|---|---|
| `MESSAGING_MODE` | `console` (default: nothing leaves the machine; messages logged + kept in `SANDBOX_OUTBOX`) or `live` |
| `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS` (true) | Email provider (SES / SendGrid / Postmark SMTP relay). Needs SPF/DKIM/DMARC on the sending domain |
| `EXPO_ACCESS_TOKEN` (optional), `EXPO_PUSH_URL` | Expo push. Needs the Expo project + FCM (Android) and APNs (iOS) credentials uploaded to EAS |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TEMPLATE`, `WHATSAPP_TEMPLATE_LANG`, `WHATSAPP_API_URL` | Meta WhatsApp Cloud API. **Needs Meta Business verification, a WhatsApp Business number, and a Meta-approved template** (business-initiated messages must use templates; the approved outbox body is sent as the template's body parameter) |
| `SMS_API_URL`, `SMS_API_KEY`, `SMS_SENDER_ID`, `SMS_DLT_ENTITY_ID`, `SMS_DLT_TEMPLATE_ID` | DLT-compliant SMS gateway (MSG91 / Gupshup / Kaleyra). **Needs TRAI DLT registration**: principal entity id, 6-char header (sender id) and a registered content template; the message text must match the template |

### Billing (F-055)
| Var | Meaning |
|---|---|
| `RAZORPAY_MODE` | `fake` (default; orders created locally, signatures still verified) or `live` |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | Razorpay API keys (live mode refuses the built-in test placeholders) |
| `RAZORPAY_WEBHOOK_SECRET` | Secret configured on the Razorpay webhook pointing at `POST /v1/billing/webhooks/razorpay` (events: `payment.captured`, `order.paid`, `payment.failed`) |

### Other
| Var | Meaning |
|---|---|
| `PLATFORM_OPERATOR_EMAILS` | Comma-separated emails allowed to see cross-firm product KPIs and the product funnel |
| `DEMO_TEMPLATE_CODE` | Workpaper template used by the demo run (default `income_tax_individual`; WP module can instead export `DEMO_TEMPLATE_CODE` in `taxai.workpapers.service`) |
| `DEMO_MAX_STARTS_PER_IP_HOUR` | Demo abuse throttle (default 20, per process) |

## Decisions needed from the user
- **Plan prices and credit rates** (`taxai/billing/plans.py`): trial 150 credits, Starter Rs 2,999 / 1,500 credits, Professional Rs 9,999 / 6,000, Enterprise Rs 39,999 / 30,000; 1 credit per document + 1 per page + 5 per workpaper version. Placeholders until business sign-off. Purchased credit packs are valid for the billing month they are bought in.
- **GST invoicing** for payments (GSTIN on invoices, invoice numbering) is not built; Razorpay Invoices or an accounting integration is needed before charging.
- **Default retention period**: 8 years (`DEFAULT_RETENTION_DAYS = 2920`) when a firm sets none. Needs legal / CA confirmation (Income-tax and GST record-keeping periods) and a DPDP Act review.
- **Referral reward**: 200 credits per qualified signup (new non-demo firm, within 30 days of its creation). Business to confirm.
- **Checklist templates** (`taxai/checklist/templates.py`, version 2026.1) need CA / tax SME sign-off (R-01), especially the Income-tax Act 2025 form names (Form 130 for salary TDS, Form 168 for the annual tax statement) for tax year 2026-27 onwards.

## Operations
- Schedule `python -m taxai.retention.scheduler` daily. It enqueues `retention_sweep` per firm and `demo_purge` for demo firms older than 24 h, and deletes the empty tombstone row of purged demo firms. It lists firm ids with the owner DB connection (RLS hides other tenants from the app role); all deletion runs per firm under RLS.
- Custom domains: the firm publishes `_taxai-verify.<domain>` TXT = the token shown in `GET /v1/firm/branding`, then CNAMEs the domain to the portal host. **Automatic TLS for custom hosts (e.g. Caddy on-demand TLS / CloudFront + ACM) is infrastructure work not done here.** The web login/signup/MFA pages call `GET /v1/public/branding?domain=<host>` (set `NEXT_PUBLIC_APP_HOSTS` to our own hostnames so they skip the lookup).

## Integration notes for other modules
- `taxai.messaging.service.draft(db, firm_id, actor_id, channel=, recipient=, body=, subject=, engagement_id=, drafted_by_ai=True)` is the only way to create outbound messages (AI outreach drafts, F-043). It never sends.
- WP: call `taxai.hooks.fire("workpaper_status_changed", db, wp)` on generation and status changes; PLATFORM meters `workpaper_export` once per workpaper version from that hook and records an analytics event. For the mismatched-total KPI, store `manifest["totals_check"] = {"ok": bool}` (preferred) or `manifest["totals"] = {source_kind: {"dr_paise", "cr_paise"}}`. Retention deletes workpapers whose manifest mentions a purged document id.
- DOCAI: PLATFORM meters `document_processed` + `page_processed` (uses `documents.page_count`) on the `document_processed` hook. Do not meter pages elsewhere.
- RECON: overdue assigned exceptions (`exceptions.due_date`) are surfaced by `GET /v1/tasks/overdue`. Firing `exception_resolved` feeds the analytics funnel's review step.
- New pipeline stage **12 `demo_guard`** (PLATFORM): rejects any non-`demo`-source document in a demo firm and deletes its bytes (G-01 defence in depth).

## Core change requests (not applied; listed for the integrator)
- Optional: add `retention_days` default and `analytics_opt_out` to `tenancy.api.SettingsIn` docs (PLATFORM uses its own consent endpoint today).
- Optional: a `custom_domain_lookup` / `referral_code_lookup` entry in `migrate.TOKEN_LOOKUPS` would allow shorter referral codes; current codes are self-locating (firm id embedded) so no core change is required.
