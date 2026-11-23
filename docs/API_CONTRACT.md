# API contract v1 (all paths under `/v1`; JSON; ids are UUID strings; money as integer paise)

Owners: CORE (done), DOCAI-A (parsers & synthetic), DOCAI-B (document AI pipeline), RECON, WP (workpapers),
AI (gateway & copilot), PLATFORM, INTEG. Errors: `{"detail": "..."}` with 4xx. Auth: cookie `taxai_session`
(web) or `Authorization: Bearer <token>` (mobile, API). Lists return arrays unless noted.

## CORE (implemented)
| Method | Path | Notes |
|---|---|---|
| POST | /auth/signup `{firm_name,name,email,password}` | → `{token, firm_id, mfa_enroll_required:true}` |
| POST | /auth/login `{email,password}` | → `{token, firm_id, mfa_required, mfa_enroll_required}` |
| POST | /auth/mfa/setup | → `{secret, otpauth_uri}` |
| POST | /auth/mfa/enable `{code}` · /auth/mfa/verify `{code}` | |
| POST | /auth/logout · GET /auth/me | me → `{user, firm{id,name,is_demo,settings,theme}, role, client_id, firms[]}` |
| POST | /auth/switch-firm/{firm_id} · /auth/invitations `{email,role,client_id?}` · /auth/accept-invite `{token,name,password}` | |
| GET/POST | /clients `{name,pan?,client_type}` · /clients/{id}/entities | |
| GET/POST | /engagements `{client_id,name,financial_year,engagement_type,prior_engagement_id?}` · GET /engagements/{id} | engagement: `{id,client_id,name,financial_year,engagement_type,jurisdiction,tax_law,status,prior_engagement_id,created_at}` |
| GET | /firm/members · PATCH /firm/settings · GET /firm/flags · PUT /firm/flags/{key}?enabled= · GET /audit | |
| POST | /engagements/{id}/documents (multipart `files[]`, `source`, `entity_id?`) | → `{results:[{filename, ok, document?, error?}]}` |
| GET | /engagements/{id}/documents · /documents/{id} · /documents/{id}/file · /documents/{id}/pages · /documents/{id}/pages/{n} · /documents/{id}/pages/{n}/image | document: `{id,engagement_id,original_filename,generated_name,mime,size_bytes,source,status,error,doc_type,doc_type_confidence,page_count,duplicate_of,version_of,language,quality_flags[],created_at}`; status ∈ uploaded, processing, ready, needs_review, rejected, failed, duplicate |
| POST | /documents/{id}/retry · PATCH /documents/{id} `{generated_name?,doc_type?,entity_id?}` · POST /documents/{id}/resolve-duplicate `{action: keep_both|discard|supersede}` | |

## DOCAI-B (document AI)
| GET | /engagements/{id}/review-queue | fields with status needs_review, critical first: `[{field..., document{id,original_filename}}]` |
| GET | /documents/{id}/fields | `[{id,field_key,data_type,value_text,value_paise,value_date,confidence,critical,page_no,bbox,snippet,extractor,parser_version,status}]` |
| PATCH | /fields/{id} `{action: confirm|correct|reject, value_text?, value_paise?, value_date?, reason?}` | audit with prior value |
| GET | /evidence/{ref_type}/{ref_id} (ref_type field|transaction) | `{document_id, document_name, page_no, bbox, snippet, page_width, page_height, image_url}` (F-011) |
| GET | /engagements/{id}/document-summary | counts by type/status, quality flags, duplicates, versions |
| GET | /evals/latest · POST /evals/run (admin) | eval harness results (F-057) |
| GET | /documents/{id}/anomalies | tamper/anomaly hints, informational only (F-017, AI-10) |

## RECON
| GET | /engagements/{id}/transactions?source_kind= | canonical rows incl. evidence fields |
| PATCH | /transactions/{id} `{account_code?, description?, reason}` | money not editable here; audit |
| POST | /engagements/{id}/reconciliations `{kind}` kind ∈ bank_vs_books, ais_vs_books, 26as_vs_books, form16_vs_26as, gstr2b_vs_books | → run `{id,kind,rule_pack,engine_version,input_hash,summary{matched,exceptions,totals...},created_at}` |
| GET | /engagements/{id}/reconciliations · /reconciliations/{id} · /reconciliations/{id}/matches | |
| GET | /engagements/{id}/exceptions?status=&kind= · /exceptions/{id} | exception: `{id,stable_key,kind,severity,amount_paise,left_txn,right_txn,candidates[],status,disposition,reason,assignee_id,due_date,ai_explanation,resolved_by,resolved_at}` |
| POST | /exceptions/{id}/resolve `{disposition, reason, match_txn_id?}` · /exceptions/{id}/waive `{reason}` · /exceptions/{id}/reopen | reason required (F-024) |
| PATCH | /exceptions/{id} `{assignee_id?, due_date?}` | |
| GET | /rule-packs · /rule-packs/{code} | |
| POST | /public/tools/bank-reconciliation (multipart `bank`, `ledger` CSV, or `?sample=true`) | no auth, nothing stored; sample result + CTA (F-061) |

## WP (workpapers)
| GET | /templates · /templates/{code} | built-in + marketplace templates (DSL) |
| POST | /engagements/{id}/workpapers `{template_code}` | generates xlsx (+binder); blocked (409 with reasons) if unresolved critical fields/exceptions |
| GET | /engagements/{id}/workpapers · /workpapers/{id} · /workpapers/{id}/xlsx · /workpapers/{id}/binder · /workpapers/{id}/exceptions.csv | |
| POST | /workpapers/{id}/submit · /workpapers/{id}/approve · /workpapers/{id}/reject `{reason}` | maker-checker; self-approval blocked when four_eyes (F-039) |
| POST | /workpapers/{id}/reproduce | regenerates from frozen manifest; returns hash comparison (F-058) |
| GET | /engagements/{id}/completeness | `{score, components{matched,reviewed,unreviewed,missing,critical_gaps[]}}` (F-025) |
| POST | /engagements/{id}/roll-forward `{from_engagement_id}` | stale-marked drafts (F-026) |
| GET | /engagements/{id}/schedules/{code} | GST/TDS schedules (F-029) |
| POST | /engagements/{id}/consolidation | multi-entity consolidated pack (F-030) |
| POST | /templates/compose `{description}` | NL → DSL draft + validation report (F-038) |
| POST | /marketplace/templates · GET /marketplace/templates · POST /marketplace/templates/{id}/review `{decision}` | (F-063) |

## AI (gateway & copilot)
| POST | /engagements/{id}/ask `{question}` | `{answer, citations[{document_id,page_no,snippet,field_id?}], abstained:bool, draft:true}` (F-031) |
| POST | /exceptions/{id}/explain | stores + returns `ai_explanation{text, hypotheses[], next_evidence[], citations[], draft:true}` (F-032) |
| GET | /engagements/{id}/evidence-suggestions | each maps to an unresolved gap (F-033) |
| POST | /engagements/{id}/review-memo | draft memo with validated source links (F-034) |
| GET | /engagements/{id}/checklist-advice · POST /engagements/{id}/outreach-draft | AI-06; creates outbox draft (F-043) |
| POST | /engagements/{id}/coding-suggestions · POST /coding-suggestions/apply `{items[{txn_id,account_code,accept}]}` | F-035 |
| POST | /research/ask `{question, tax_year?}` · GET /research/sources | cited law research with effective dates (F-036) |
| POST | /engagements/{id}/scenarios `{assumptions}` | deterministic taxcalc + explanation (F-037) |
| GET | /ai/routes · PUT /ai/routes (admin) · GET /ai/usage | routing table & metering (F-052, AI-12) |

## PLATFORM
| GET/POST | /engagements/{id}/checklist · PATCH /checklist/{id} `{status, waived_reason?}` | templates by engagement type & FY (F-007) |
| GET/POST/PATCH | /engagements/{id}/tasks · /tasks/{id} · GET /tasks?mine=true&overdue=true | F-041 |
| GET/POST | /comments?ref_type=&ref_id= `{ref_type,ref_id,ref_version?,document_id?,page_no?,body,mentions[]}` | F-042 |
| GET | /portal/requests · POST /portal/requests `{engagement_id,title,checklist_item_ids[]}` · POST /portal/requests/{id}/upload | client portal (F-006) |
| GET/POST | /outbox · POST /outbox/{id}/approve · /outbox/{id}/send | nothing sends without approval (F-043) |
| POST | /share-links `{engagement_id, expires_hours}` · DELETE /share-links/{id} · GET /public/share/{token} | redacted, expiring, revocable (F-060) |
| GET | /billing/usage · /billing/plan · POST /billing/checkout | credits; limits shown before upload (F-055) |
| POST | /demo/start → `{token, firm_id, engagement_id}` · POST /demo/{engagement_id}/run-sample | anonymous synthetic trial (F-001, F-004, F-059) |
| GET | /public/sample-workbook | free sample workpaper download (F-059) |
| GET | /public/tools/checklist?type=&fy= | SEO checklist tool (F-062) |
| POST | /analytics/events `{event, props, anon_id?}` · GET /analytics/funnel · GET /kpis | F-064, KPIs |
| GET/PUT | /firm/branding `{logo_url, primary_color, custom_domain}` | F-056 |
| GET/POST | /referrals · GET /referrals/{code} | F-065 |
| POST | /devices `{expo_push_token, platform}` | mobile push |

## INTEG
| GET/POST | /import-mappings · POST /engagements/{id}/imports `{mapping_id, document_id}` · GET /engagements/{id}/exports/transactions.{csv,xlsx} | F-044 |
| POST | /engagements/{id}/tally/import · GET /engagements/{id}/tally/export.xml | F-045 |
| GET | /integrations/zoho/connect · /integrations/zoho/callback · POST /engagements/{id}/zoho/sync | F-046 |
| GET | /engagements/{id}/inbox-address · POST /inbound/email (provider webhook, signed) · POST /integrations/drive/import · /integrations/outlook/import | F-008 |
| GET/POST/DELETE | /api-clients · /webhooks · GET /webhooks/{id}/deliveries | public API & webhooks (F-048) |
| GET | /engagements/{id}/exports/itr.json · /exports/tax-software?format= | F-047 with reject report |

## Python interfaces between modules
- `taxai.synthetic.generate(pack: str, seed: int = 1, fy: str = "2025-26") -> list[SyntheticFile]`
  where `SyntheticFile(filename, data: bytes, doc_type, truth: dict)`; packs: `demo`, `bank_vs_books`, `ais_26as`,
  `gst`, `eval`, `multilingual`, `tampered`. (DOCAI-A)
- `taxai.parsers.registry.detect(filename, mime, data, pages) -> list[tuple[doc_type, score]]` and
  `taxai.parsers.registry.parse(doc_type, filename, mime, data, pages) -> ParseResult(fields: list[FieldOut], transactions: list[TxnOut], warnings)`. (DOCAI-A)
- `taxai.ai.gateway.complete(firm_id, task, *, system, messages, schema=None, documents=None, citations=False, db=None) -> AIResult`
  with `AIResult(text, data, citations, model, route, usage, refused)`. Offline provider: `taxai.ai.gateway.register_offline(task, fn)`. (AI; interface exists now)
- `taxai.checklist.templates.for_engagement(engagement_type, financial_year, tax_law) -> list[{code,label,required}]`. (PLATFORM)
- `taxai.recon.service.run_reconciliation(db, firm_id, engagement_id, kind, actor_id) -> ReconRun`; results stored in
  recon_runs/matches/exceptions (core models). Also `taxai.recon.engine.match(left_rows, right_rows, rules) -> MatchResult`
  (pure, no DB) used by the public bank-rec checker. (RECON; RECON also owns F-061 public tool endpoint)
- `taxai.workpapers.service.generate(db, firm_id, engagement_id, template_code, actor_id) -> Workpaper`
  raises `taxai.workpapers.service.ExportBlocked(reasons: list[str])`. (WP)
- `taxai.taxcalc.compute(tax_year, regime, income: dict[str,int paise], deductions: dict) -> TaxResult`. (AI)
