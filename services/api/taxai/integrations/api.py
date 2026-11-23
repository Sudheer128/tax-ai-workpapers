"""INTEG endpoints (mounted under /v1). See docs/API_CONTRACT.md, section INTEG."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.config import get_settings
from taxai.deps import Ctx, ctx, get_db
from taxai.documents.api import doc_out, ingest
from taxai.documents.scanning import ScanError
from taxai.integrations import imports, inbound, public, taxexport, tally, webhooks, zoho
from taxai.integrations.cloud import DriveAdapter, GraphMailAdapter, SourceError
from taxai.integrations.common import now
from taxai.integrations.config import integ_settings
from taxai.integrations.models import (
    ApiClient, ExportRun, ImportRun, InboundItem, IntegrationConsent, LedgerMap, TallyLedger, WebhookDelivery,
    WebhookSubscription, ZohoConnection, ZohoSyncLog,
)
from taxai.models import Document
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["integrations"])
router.include_router(public.router)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _staff(c: Ctx) -> None:
    c.require("read")


def _file(data: bytes, mime: str, name: str, headers: dict | None = None) -> Response:
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"', **(headers or {})})


# ================================================================ F-044 import / export

@router.get("/import-mappings")
def list_import_mappings(c: Ctx = Depends(ctx)):
    _staff(c)
    return imports.list_mappings(c)


@router.post("/import-mappings", status_code=201)
def create_import_mapping(body: imports.MappingIn, c: Ctx = Depends(ctx)):
    c.require("write")
    return imports.mapping_out(imports.create_mapping(c, body))


class ImportIn(BaseModel):
    mapping_id: str
    document_id: uuid.UUID


@router.post("/engagements/{engagement_id}/imports", status_code=201)
def start_import(engagement_id: uuid.UUID, body: ImportIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    return imports.run_out(imports.run_import(c, e, body.mapping_id, body.document_id))


@router.get("/engagements/{engagement_id}/imports")
def list_imports(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return [imports.run_out(r) for r in c.db.scalars(
        select(ImportRun).where(ImportRun.engagement_id == engagement_id).order_by(ImportRun.created_at))]


# ================================================================ F-047 tax-software exports (before the {fmt} routes)

@router.get("/engagements/{engagement_id}/exports/itr.json")
def export_itr(engagement_id: uuid.UUID, form: str = "ITR1", c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    return taxexport.export_itr_json(c, e, form, integ_settings().itd_software_id)


@router.get("/engagements/{engagement_id}/exports/tax-software")
def export_tax_software(engagement_id: uuid.UUID, format: str = Query("csv", pattern="^(csv|xlsx)$"),
                        c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    data, mime, run = taxexport.export_generic(c, e, format)
    return _file(data, mime, f"tax-software-{e.financial_year}.{format}",
                 {"X-TaxAI-Export-Run": str(run.id), "X-TaxAI-Reject-Count": str(run.rejected_count),
                  "X-TaxAI-Mapping": f"{run.mapping_code}@{run.mapping_version}"})


@router.get("/engagements/{engagement_id}/exports")
def list_exports(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return [taxexport.run_out(r) for r in c.db.scalars(
        select(ExportRun).where(ExportRun.engagement_id == engagement_id).order_by(ExportRun.created_at))]


@router.get("/exports/{run_id}")
def read_export(run_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    r = c.db.get(ExportRun, run_id)
    if not r:
        raise HTTPException(404, "export not found")
    get_engagement(c, r.engagement_id)
    return taxexport.run_out(r)


@router.get("/engagements/{engagement_id}/exports/transactions.{fmt}")
def export_transactions(engagement_id: uuid.UUID, fmt: str, c: Ctx = Depends(ctx)):
    _staff(c)
    if fmt not in ("csv", "xlsx"):
        raise HTTPException(404, "format must be csv or xlsx")
    e = get_engagement(c, engagement_id)
    data, mime = imports.export_transactions(c, e, fmt)
    return _file(data, mime, f"transactions-{e.financial_year}.{fmt}")


@router.get("/engagements/{engagement_id}/exports/exceptions.{fmt}")
def export_exceptions(engagement_id: uuid.UUID, fmt: str, c: Ctx = Depends(ctx)):
    _staff(c)
    if fmt not in ("csv", "xlsx"):
        raise HTTPException(404, "format must be csv or xlsx")
    e = get_engagement(c, engagement_id)
    data, mime = imports.export_exceptions(c, e, fmt)
    return _file(data, mime, f"exceptions-{e.financial_year}.{fmt}")


# ================================================================ F-045 Tally

@router.get("/integrations/tally/formats")
def tally_formats(c: Ctx = Depends(ctx)):
    _staff(c)
    return tally.SUPPORTED_FORMATS


@router.post("/engagements/{engagement_id}/tally/import", status_code=201)
async def tally_import(engagement_id: uuid.UUID, file: UploadFile | None = File(None),
                       document_id: uuid.UUID | None = Form(None), c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    if document_id:
        doc = c.db.get(Document, document_id)
        if not doc or doc.engagement_id != e.id:
            raise HTTPException(404, "document not found in this engagement")
        if doc.status in ("rejected", "duplicate"):
            raise HTTPException(409, f"document is {doc.status}")
    elif file is not None:
        raw = await file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
        name = file.filename or "tally.xml"
        if not name.lower().endswith(".xml"):
            raise HTTPException(422, "Tally import expects an .xml export (use /imports with the Tally CSV mapping for CSV)")
        try:
            data, enc = tally.to_utf8(raw)
            with c.db.begin_nested():
                doc = ingest(c, e.id, name, data, "upload")
        except (ScanError, tally.TallyError) as ex:
            raise HTTPException(422, str(ex))
        if enc != "utf-8":
            doc.quality_flags = sorted(set((doc.quality_flags or []) + [f"transcoded from {enc} to utf-8 for storage"]))
    else:
        raise HTTPException(422, "send a Tally XML file or a document_id")
    run = tally.import_tally(c, e, doc)
    return {**imports.run_out(run), "document": doc_out(doc),
            "mapping_exceptions": tally.mapping_exceptions(c.db, e.id)}


@router.get("/engagements/{engagement_id}/tally/mapping-exceptions")
def tally_mapping_exceptions(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return tally.mapping_exceptions(c.db, engagement_id)


@router.get("/engagements/{engagement_id}/tally/ledgers")
def tally_ledgers(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return [{"id": str(l.id), "name": l.name, "parent": l.parent, "opening_balance_paise": l.opening_balance_paise,
             "opening_direction": l.opening_direction, "guid": l.guid}
            for l in c.db.scalars(select(TallyLedger).where(TallyLedger.engagement_id == engagement_id).order_by(TallyLedger.name))]


class LedgerMapItem(BaseModel):
    account_code: str = Field(min_length=1, max_length=300)
    tally_ledger: str = Field(min_length=1, max_length=300)


class LedgerMapIn(BaseModel):
    items: list[LedgerMapItem]


@router.put("/engagements/{engagement_id}/tally/ledger-map")
def tally_ledger_map(engagement_id: uuid.UUID, body: LedgerMapIn, c: Ctx = Depends(ctx)):
    c.require("write")
    get_engagement(c, engagement_id)
    for it in body.items:
        m = c.db.scalar(select(LedgerMap).where(LedgerMap.engagement_id == engagement_id,
                                                LedgerMap.account_code == it.account_code))
        before = {"tally_ledger": m.tally_ledger} if m else None
        if m is None:
            m = LedgerMap(firm_id=c.firm_id, engagement_id=engagement_id, account_code=it.account_code, tally_ledger=it.tally_ledger)
            c.db.add(m)
        m.tally_ledger = it.tally_ledger
        audit.record(c.db, c.firm_id, c.user_id, "tally.ledger_mapped", "engagement", engagement_id, before=before,
                     after={"account_code": it.account_code, "tally_ledger": it.tally_ledger})
    c.db.flush()
    return tally.mapping_exceptions(c.db, engagement_id)


@router.get("/engagements/{engagement_id}/tally/export.xml")
def tally_export(engagement_id: uuid.UUID, bank_ledger: str | None = None, strict: bool = False, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    xml, report = tally.export_vouchers(c.db, e, bank_ledger)
    if strict and report["excluded_count"]:
        return JSONResponse({"detail": "mapping exceptions block a strict export", "report": report}, status_code=409)
    run = taxexport._record(c, e, "tally_xml", "TALLY-XML-VOUCHERS", "1.0", report["vouchers_exported"],
                            report["excluded"], xml, {k: v for k, v in report.items() if k not in ("excluded", "mapping_exceptions")})
    return _file(xml, "application/xml", f"tally-vouchers-{e.financial_year}.xml",
                 {"X-TaxAI-Export-Run": str(run.id), "X-TaxAI-Excluded-Count": str(report["excluded_count"]),
                  "X-TaxAI-Verified": "true" if report["verified"] else "false"})


@router.get("/engagements/{engagement_id}/tally/export-report")
def tally_export_report(engagement_id: uuid.UUID, bank_ledger: str | None = None, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    return tally.export_vouchers(c.db, e, bank_ledger)[1]


# ================================================================ F-046 Zoho Books

@router.get("/integrations/zoho")
def zoho_status(c: Ctx = Depends(ctx)):
    _staff(c)
    conn = c.db.scalar(select(ZohoConnection).order_by(ZohoConnection.created_at.desc()).limit(1))
    return zoho.connection_out(conn)


@router.get("/integrations/zoho/connect")
def zoho_connect(redirect: bool = False, c: Ctx = Depends(ctx)):
    c.require("admin")
    url = zoho.connect_url(c)
    audit.record(c.db, c.firm_id, c.user_id, "zoho.connect_started", "firm", c.firm_id)
    if redirect:
        return RedirectResponse(url, status_code=307)
    return {"authorize_url": url, "scopes": integ_settings().zoho_scopes.split(","), "data_centre": "IN"}


@router.get("/integrations/zoho/callback")
def zoho_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
                  db: Session = Depends(get_db)):
    web = get_settings().web_origin.rstrip("/")
    if error:
        return RedirectResponse(f"{web}/settings/integrations?zoho=denied", status_code=303)
    if not code or not state:
        raise HTTPException(400, "missing code or state")
    conn = zoho.complete_callback(db, code, state, request.query_params.get("accounts-server"))
    result = "connected" if conn.status == "active" else "error"
    return RedirectResponse(f"{web}/settings/integrations?zoho={result}", status_code=303)


@router.delete("/integrations/zoho")
def zoho_disconnect(c: Ctx = Depends(ctx)):
    c.require("admin")
    zoho.disconnect(c)
    return {"ok": True}


class ZohoSyncIn(BaseModel):
    organization_id: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    include: list[str] = Field(default_factory=lambda: ["bank", "journals"])


@router.post("/engagements/{engagement_id}/zoho/sync")
def zoho_sync(engagement_id: uuid.UUID, body: ZohoSyncIn | None = None, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    body = body or ZohoSyncIn()
    if set(body.include) - {"bank", "journals"} or not body.include:
        raise HTTPException(422, "include must be a subset of ['bank', 'journals']")
    log = zoho.sync(c, e, body.organization_id, body.date_from, body.date_to, body.include)
    out = zoho.sync_out(log)
    return JSONResponse(out, status_code=502 if log.status == "failed" else 200)


@router.get("/engagements/{engagement_id}/zoho/syncs")
def zoho_syncs(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return [zoho.sync_out(x) for x in c.db.scalars(
        select(ZohoSyncLog).where(ZohoSyncLog.engagement_id == engagement_id).order_by(ZohoSyncLog.started_at))]


# ================================================================ F-008 email / cloud ingestion

@router.get("/engagements/{engagement_id}/inbox-address")
def inbox_address(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    return inbound.inbox_out(inbound.get_or_create_inbox(c, e))


@router.post("/engagements/{engagement_id}/inbox-address/rotate")
def rotate_inbox(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    return inbound.inbox_out(inbound.get_or_create_inbox(c, e, rotate=True))


@router.post("/inbound/email")
async def inbound_email(request: Request, provider: str = "generic", db: Session = Depends(get_db)):
    """Provider webhook (no session auth; HMAC-signed). generic: raw MIME body; mailgun: form with body-mime."""
    if provider == "generic":
        raw = await request.body()
        inbound.verify_generic(raw, request.headers.get("x-taxai-timestamp"), request.headers.get("x-taxai-signature"))
        rcpts = [x for x in [request.headers.get("x-taxai-recipient")] if x]
    elif provider == "mailgun":
        form = await request.form()
        inbound.verify_mailgun(form.get("timestamp"), form.get("token"), form.get("signature"))
        mime = form.get("body-mime")
        if mime is None:
            raise HTTPException(422, "body-mime missing (configure the Mailgun route to forward MIME)")
        raw = mime.encode() if isinstance(mime, str) else await mime.read()
        rcpts = [str(form.get("recipient") or "")]
    else:
        raise HTTPException(404, "unknown provider")
    if len(raw) > 60 * 1024 * 1024:
        raise HTTPException(413, "email too large")
    return inbound.receive_email(db, provider, raw, rcpts)


@router.get("/engagements/{engagement_id}/inbound-items")
def inbound_items(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return [inbound.item_out(i) for i in c.db.scalars(
        select(InboundItem).where(InboundItem.engagement_id == engagement_id).order_by(InboundItem.created_at))]


@router.get("/inbound/held")
def inbound_held(c: Ctx = Depends(ctx)):
    _staff(c)
    return [inbound.item_out(i) for i in c.db.scalars(
        select(InboundItem).where(InboundItem.status == "held_wrong_client").order_by(InboundItem.created_at))]


class AssignIn(BaseModel):
    engagement_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=1000)


class DiscardIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


def _item(c: Ctx, item_id: uuid.UUID) -> InboundItem:
    it = c.db.get(InboundItem, item_id)
    if not it:
        raise HTTPException(404, "inbound item not found")
    return it


@router.post("/inbound/items/{item_id}/assign")
def assign_inbound(item_id: uuid.UUID, body: AssignIn, c: Ctx = Depends(ctx)):
    c.require("write")
    it = _item(c, item_id)
    return inbound.item_out(inbound.assign_item(c, it, get_engagement(c, body.engagement_id), body.reason))


@router.post("/inbound/items/{item_id}/discard")
def discard_inbound(item_id: uuid.UUID, body: DiscardIn, c: Ctx = Depends(ctx)):
    c.require("write")
    return inbound.item_out(inbound.discard_item(c, _item(c, item_id), body.reason))


class ConsentIn(BaseModel):
    source: str
    scope: str = Field(min_length=3, max_length=2000)
    engagement_id: uuid.UUID | None = None


@router.get("/integrations/consents")
def list_consents(c: Ctx = Depends(ctx)):
    _staff(c)
    return [inbound.consent_out(x) for x in c.db.scalars(select(IntegrationConsent).order_by(IntegrationConsent.granted_at))]


@router.post("/integrations/consents", status_code=201)
def create_consent(body: ConsentIn, c: Ctx = Depends(ctx)):
    c.require("write")
    if body.engagement_id:
        get_engagement(c, body.engagement_id)
    return inbound.consent_out(inbound.grant_consent(c, body.source, body.engagement_id, body.scope))


@router.delete("/integrations/consents/{consent_id}")
def delete_consent(consent_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    return inbound.consent_out(inbound.revoke_consent(c, consent_id))


def _need_consent(c: Ctx, source: str) -> None:
    if not inbound.active_consent(c.db, source, c.user_id):
        raise HTTPException(412, f"explicit consent for source '{source}' is required first (POST /v1/integrations/consents)")


class DriveImportIn(BaseModel):
    engagement_id: uuid.UUID
    file_ids: list[str] = Field(min_length=1, max_length=50)
    access_token: str = Field(min_length=10)


@router.post("/integrations/drive/import")
def drive_import(body: DriveImportIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, body.engagement_id)
    _need_consent(c, "drive")
    adapter, results = DriveAdapter(body.access_token), []
    for fid in body.file_ids:
        try:
            f = adapter.fetch(fid)
        except SourceError as ex:
            results.append({"external_ref": f"drive:{fid}", "ok": False, "error": str(ex)})
            continue
        results.append({"external_ref": f.external_ref, "ok": True, "item": inbound.item_out(inbound.receive_file(c, e, "drive", f))})
    audit.record(c.db, c.firm_id, c.user_id, "inbound.drive_import", "engagement", e.id, after={"files": len(body.file_ids)})
    return {"results": results}


class OutlookImportIn(BaseModel):
    engagement_id: uuid.UUID
    message_id: str = Field(min_length=1)
    access_token: str = Field(min_length=10)
    attachment_ids: list[str] | None = None


@router.post("/integrations/outlook/import")
def outlook_import(body: OutlookImportIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, body.engagement_id)
    _need_consent(c, "outlook")
    try:
        files = GraphMailAdapter(body.access_token).fetch(body.message_id, body.attachment_ids)
    except SourceError as ex:
        raise HTTPException(502, str(ex))
    items = [inbound.item_out(inbound.receive_file(c, e, "outlook", f)) for f in files]
    audit.record(c.db, c.firm_id, c.user_id, "inbound.outlook_import", "engagement", e.id, after={"files": len(files)})
    return {"results": [{"external_ref": i["external_ref"], "ok": True, "item": i} for i in items]}


# ================================================================ F-048 API clients & webhooks

@router.get("/api-clients")
def list_api_clients(c: Ctx = Depends(ctx)):
    c.require("admin")
    return [public.client_out(a) for a in c.db.scalars(select(ApiClient).order_by(ApiClient.created_at))]


@router.post("/api-clients", status_code=201)
def create_api_client(body: public.ApiClientIn, c: Ctx = Depends(ctx)):
    a, key = public.create_client(c, body)
    return {**public.client_out(a), "api_key": key, "note": "store this key now; it is not shown again"}


@router.delete("/api-clients/{client_id}")
def revoke_api_client(client_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("admin")
    a = c.db.get(ApiClient, client_id)
    if not a:
        raise HTTPException(404, "API client not found")
    a.active, a.revoked_at = False, a.revoked_at or now()
    audit.record(c.db, c.firm_id, c.user_id, "api_client.revoked", "api_client", a.id)
    return public.client_out(a)


class WebhookIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    events: list[str]
    description: str | None = Field(default=None, max_length=300)


@router.get("/webhooks")
def list_webhooks(c: Ctx = Depends(ctx)):
    c.require("admin")
    return [webhooks.sub_out(s) for s in c.db.scalars(select(WebhookSubscription).order_by(WebhookSubscription.created_at))]


@router.post("/webhooks", status_code=201)
def create_webhook(body: WebhookIn, c: Ctx = Depends(ctx)):
    s, secret = webhooks.create_subscription(c, body.url, body.events, body.description)
    return {**webhooks.sub_out(s), "secret": secret, "note": "store this signing secret now; it is not shown again"}


def _sub(c: Ctx, webhook_id: uuid.UUID) -> WebhookSubscription:
    c.require("admin")
    s = c.db.get(WebhookSubscription, webhook_id)
    if not s:
        raise HTTPException(404, "webhook not found")
    return s


@router.delete("/webhooks/{webhook_id}")
def delete_webhook(webhook_id: uuid.UUID, c: Ctx = Depends(ctx)):
    s = _sub(c, webhook_id)
    s.active = False
    audit.record(c.db, c.firm_id, c.user_id, "webhook.disabled", "webhook_subscription", s.id)
    return webhooks.sub_out(s)


@router.get("/webhooks/{webhook_id}/deliveries")
def webhook_deliveries(webhook_id: uuid.UUID, limit: int = 100, c: Ctx = Depends(ctx)):
    s = _sub(c, webhook_id)
    return [webhooks.delivery_out(d) for d in c.db.scalars(
        select(WebhookDelivery).where(WebhookDelivery.subscription_id == s.id)
        .order_by(WebhookDelivery.created_at.desc()).limit(min(limit, 500)))]


@router.post("/webhooks/{webhook_id}/test", status_code=202)
def webhook_test(webhook_id: uuid.UUID, c: Ctx = Depends(ctx)):
    s = _sub(c, webhook_id)
    if not s.active:
        raise HTTPException(409, "webhook is disabled")
    ds = webhooks.emit(c.db, c.firm_id, "ping", {"message": "test delivery"}, only=s.id)
    return webhooks.delivery_out(ds[0])


@router.post("/webhooks/deliveries/{delivery_id}/redeliver", status_code=202)
def webhook_redeliver(delivery_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("admin")
    d = c.db.get(WebhookDelivery, delivery_id)
    if not d:
        raise HTTPException(404, "delivery not found")
    return webhooks.delivery_out(webhooks.redeliver(c, d))
