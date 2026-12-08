"""RECON API: transactions, reconciliations, exceptions workflow, rule packs, public bank-rec checker (F-061).

Permissions: reading needs `read` (staff roles); running a recon, editing transactions, assigning and resolving
exceptions need `write`; waiving and reopening need `review`. Client-role users have none of these.
"""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from taxai import audit
from taxai.deps import Ctx, ctx
from taxai.models import Document, Match, Membership, ReconException, ReconRun, Transaction
from taxai.recon import public_tool, rulepacks, service
from taxai.recon.models import ReconDetail
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["reconciliation"])


# ---------------------------------------------------------------- serialisers

def _s(v):
    return str(v) if v is not None else None


def txn_out(t: Transaction, doc_names: dict | None = None) -> dict:
    extra = t.extra or {}
    return {
        "id": str(t.id), "engagement_id": str(t.engagement_id), "entity_id": _s(t.entity_id),
        "document_id": str(t.document_id), "document_name": (doc_names or {}).get(t.document_id),
        "source_kind": t.source_kind, "row_index": t.row_index,
        "txn_date": t.txn_date.isoformat() if t.txn_date else None, "description": t.description,
        "amount_paise": t.amount_paise, "direction": t.direction, "balance_paise": t.balance_paise,
        "counterparty": t.counterparty, "reference": t.reference, "tax_id": t.tax_id, "section": t.section,
        "tax_paise": t.tax_paise, "account_code": t.account_code, "extra": extra,
        "page_no": t.page_no, "bbox": t.bbox, "snippet": extra.get("snippet"), "parser_version": t.parser_version,
        "superseded": t.superseded,
        "evidence": {"document_id": str(t.document_id), "page_no": t.page_no, "bbox": t.bbox,
                     "snippet": extra.get("snippet"), "row_index": t.row_index},
    }


def _doc_names(db, doc_ids) -> dict:
    ids = {d for d in doc_ids if d}
    if not ids:
        return {}
    return {d.id: d.generated_name or d.original_filename for d in db.scalars(select(Document).where(Document.id.in_(ids)))}


def _txns(db, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    rows = list(db.scalars(select(Transaction).where(Transaction.id.in_(ids))))
    names = _doc_names(db, [t.document_id for t in rows])
    return {t.id: txn_out(t, names) for t in rows}


def run_out(r: ReconRun) -> dict:
    return {"id": str(r.id), "engagement_id": str(r.engagement_id), "kind": r.kind, "rule_pack": r.rule_pack,
            "engine_version": r.engine_version, "input_hash": r.input_hash, "status": r.status,
            "summary": r.summary, "params": r.params, "created_by": _s(r.created_by),
            "created_at": r.created_at.isoformat()}


def _details(db, ref_type: str, ids) -> dict:
    ids = list(ids)
    if not ids:
        return {}
    return {d.ref_id: d for d in db.scalars(select(ReconDetail).where(ReconDetail.ref_type == ref_type,
                                                                      ReconDetail.ref_id.in_(ids)))}


def exceptions_out(db, excs: list[ReconException]) -> list[dict]:
    txns = _txns(db, [x for e in excs for x in (e.left_txn_id, e.right_txn_id)])
    dets = _details(db, "exception", [e.id for e in excs])
    runs = {r.id: r.kind for r in db.scalars(select(ReconRun).where(ReconRun.id.in_({e.run_id for e in excs})))} \
        if excs else {}
    today = date.today()
    out = []
    for e in excs:
        d = dets.get(e.id)
        out.append({
            "id": str(e.id), "stable_key": e.stable_key, "kind": e.kind, "recon_kind": runs.get(e.run_id),
            "run_id": str(e.run_id), "engagement_id": str(e.engagement_id), "severity": e.severity,
            "amount_paise": e.amount_paise, "left_txn_id": _s(e.left_txn_id), "right_txn_id": _s(e.right_txn_id),
            "left_txn": txns.get(e.left_txn_id), "right_txn": txns.get(e.right_txn_id),
            "candidates": e.candidates or [], "status": e.status, "disposition": e.disposition, "reason": e.reason,
            "assignee_id": _s(e.assignee_id), "due_date": e.due_date.isoformat() if e.due_date else None,
            "overdue": bool(e.due_date and e.status == "open" and e.due_date < today),
            "ai_explanation": e.ai_explanation, "resolved_by": _s(e.resolved_by),
            "resolved_at": e.resolved_at.isoformat() if e.resolved_at else None,
            "explanation": d.explanation if d else None, "leg": d.leg if d else None,
            "details": d.data if d else {}, "created_at": e.created_at.isoformat(),
        })
    return out


def _get_exception(c: Ctx, exception_id: uuid.UUID) -> ReconException:
    e = c.db.get(ReconException, exception_id)
    if not e:
        raise HTTPException(404, "exception not found")
    get_engagement(c, e.engagement_id)
    return e


def _get_run(c: Ctx, run_id: uuid.UUID) -> ReconRun:
    r = c.db.get(ReconRun, run_id)
    if not r:
        raise HTTPException(404, "reconciliation not found")
    get_engagement(c, r.engagement_id)
    return r


# ---------------------------------------------------------------- transactions

class TxnPatch(BaseModel):
    """Only classification fields are editable here. Money, dates and source fields are never edited via the
    API (corrections go through the field review flow so provenance is kept). Unknown fields -> 422."""
    model_config = ConfigDict(extra="forbid")
    account_code: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=2000)
    reason: str = Field(min_length=3, max_length=2000)


@router.get("/engagements/{engagement_id}/transactions")
def list_transactions(engagement_id: uuid.UUID, source_kind: str | None = None, include_superseded: bool = False,
                      limit: int = 5000, offset: int = 0, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    q = (select(Transaction).where(Transaction.engagement_id == engagement_id)
         .order_by(Transaction.source_kind, Transaction.txn_date, Transaction.document_id, Transaction.row_index)
         .limit(min(max(limit, 1), 20000)).offset(max(offset, 0)))
    if source_kind:
        q = q.where(Transaction.source_kind == source_kind)
    if not include_superseded:
        q = q.where(Transaction.superseded.is_(False))
    rows = list(c.db.scalars(q))
    names = _doc_names(c.db, [t.document_id for t in rows])
    return [txn_out(t, names) for t in rows]


@router.patch("/transactions/{txn_id}")
def patch_transaction(txn_id: uuid.UUID, body: TxnPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    t = c.db.get(Transaction, txn_id)
    if not t:
        raise HTTPException(404, "transaction not found")
    get_engagement(c, t.engagement_id)
    changes = body.model_dump(exclude_unset=True, exclude={"reason"})
    if not changes:
        raise HTTPException(422, "nothing to change (account_code or description)")
    before = {k: getattr(t, k) for k in changes}
    for k, v in changes.items():
        setattr(t, k, v if k != "description" else (v or ""))
    audit.record(c.db, c.firm_id, c.user_id, "transaction.updated", "transaction", t.id, before=before,
                 after=changes, reason=body.reason.strip())
    return txn_out(t, _doc_names(c.db, [t.document_id]))


# ---------------------------------------------------------------- reconciliations

class ReconIn(BaseModel):
    kind: str


@router.post("/engagements/{engagement_id}/reconciliations", status_code=201)
def create_reconciliation(engagement_id: uuid.UUID, body: ReconIn, c: Ctx = Depends(ctx)):
    c.require("write")
    get_engagement(c, engagement_id)
    run = service.run_reconciliation(c.db, c.firm_id, engagement_id, body.kind, c.user_id)
    return run_out(run)


@router.get("/engagements/{engagement_id}/reconciliations/available")
def available_reconciliations(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    """Which kinds can run on the documents held now: [{kind, label, ready, missing, sources_found}].
    POST /reconciliations for a kind that is not ready answers 409 with the same `missing` list."""
    c.require("read")
    return service.readiness(c.db, get_engagement(c, engagement_id))


@router.get("/engagements/{engagement_id}/reconciliations")
def list_reconciliations(engagement_id: uuid.UUID, kind: str | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    q = select(ReconRun).where(ReconRun.engagement_id == engagement_id).order_by(ReconRun.created_at.desc())
    if kind:
        q = q.where(ReconRun.kind == kind)
    return [run_out(r) for r in c.db.scalars(q)]


@router.get("/reconciliations/{run_id}")
def read_reconciliation(run_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    return run_out(_get_run(c, run_id))


@router.get("/reconciliations/{run_id}/matches")
def list_matches(run_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    r = _get_run(c, run_id)
    ms = list(c.db.scalars(select(Match).where(Match.run_id == r.id)))
    txns = _txns(c.db, [x for m in ms for x in (m.left_txn_id, m.right_txn_id)])
    dets = _details(c.db, "match", [m.id for m in ms])
    out = []
    for m in ms:
        d = dets.get(m.id)
        out.append({"id": str(m.id), "run_id": str(m.run_id), "match_type": m.match_type,
                    "diff_paise": m.diff_paise, "date_diff_days": m.date_diff_days,
                    "left_txn_id": str(m.left_txn_id), "right_txn_id": str(m.right_txn_id),
                    "left_txn": txns.get(m.left_txn_id), "right_txn": txns.get(m.right_txn_id),
                    "explanation": d.explanation if d else None, "leg": d.leg if d else None,
                    "details": d.data if d else {}})
    out.sort(key=lambda x: (x["leg"] or "", (x["left_txn"] or {}).get("txn_date") or "", x["diff_paise"], x["id"]))
    return out


# ---------------------------------------------------------------- exceptions

@router.get("/engagements/{engagement_id}/exceptions")
def list_exceptions(engagement_id: uuid.UUID, status: str | None = None, kind: str | None = None,
                    recon_kind: str | None = None, severity: str | None = None, assignee_id: uuid.UUID | None = None,
                    overdue: bool = False, include_obsolete: bool = False, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    q = (select(ReconException).join(ReconRun, ReconRun.id == ReconException.run_id)
         .where(ReconException.engagement_id == engagement_id))
    if status:
        q = q.where(ReconException.status == status)
    elif not include_obsolete:
        q = q.where(ReconException.status != "obsolete")
    if kind:  # accepts an exception kind (missing_in_books ...) or a recon kind (bank_vs_books ...)
        q = q.where(ReconRun.kind == kind) if kind in rulepacks.KINDS else q.where(ReconException.kind == kind)
    if recon_kind:
        q = q.where(ReconRun.kind == recon_kind)
    if severity:
        q = q.where(ReconException.severity == severity)
    if assignee_id:
        q = q.where(ReconException.assignee_id == assignee_id)
    if overdue:
        q = q.where(ReconException.status == "open", ReconException.due_date < date.today())
    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    excs = sorted(c.db.scalars(q), key=lambda e: (sev.get(e.severity, 9), -e.amount_paise, e.stable_key))
    return exceptions_out(c.db, excs)


@router.get("/exceptions/{exception_id}")
def read_exception(exception_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    return exceptions_out(c.db, [_get_exception(c, exception_id)])[0]


class ExceptionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignee_id: uuid.UUID | None = None
    due_date: date | None = None


@router.patch("/exceptions/{exception_id}")
def patch_exception(exception_id: uuid.UUID, body: ExceptionPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    e = _get_exception(c, exception_id)
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "nothing to change (assignee_id, due_date)")
    if "assignee_id" in fields and body.assignee_id is not None:
        m = c.db.scalar(select(Membership).where(Membership.user_id == body.assignee_id,
                                                 Membership.firm_id == c.firm_id))
        if m is None or m.role == "client":
            raise HTTPException(422, "assignee must be a staff member of this firm")
    before = service._snap(e)
    if "assignee_id" in fields:
        e.assignee_id = body.assignee_id
    if "due_date" in fields:
        e.due_date = body.due_date
    audit.record(c.db, c.firm_id, c.user_id, "exception.assigned", "exception", e.id, before=before,
                 after=service._snap(e))
    return exceptions_out(c.db, [e])[0]


class ResolveIn(BaseModel):
    disposition: str
    reason: str = ""
    match_txn_id: uuid.UUID | None = None


class ReasonIn(BaseModel):
    reason: str = ""


@router.post("/exceptions/{exception_id}/resolve")
def resolve_exception(exception_id: uuid.UUID, body: ResolveIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = _get_exception(c, exception_id)
    service.resolve(c.db, c.firm_id, c.user_id, e, body.disposition, body.reason, body.match_txn_id)
    return exceptions_out(c.db, [e])[0]


@router.post("/exceptions/{exception_id}/waive")
def waive_exception(exception_id: uuid.UUID, body: ReasonIn, c: Ctx = Depends(ctx)):
    c.require("review")
    e = _get_exception(c, exception_id)
    service.waive(c.db, c.firm_id, c.user_id, e, body.reason)
    return exceptions_out(c.db, [e])[0]


@router.post("/exceptions/{exception_id}/reopen")
def reopen_exception(exception_id: uuid.UUID, body: ReasonIn | None = None, c: Ctx = Depends(ctx)):
    c.require("review")
    e = _get_exception(c, exception_id)
    service.reopen(c.db, c.firm_id, c.user_id, e, body.reason if body else None)
    return exceptions_out(c.db, [e])[0]


@router.get("/exception-dispositions")
def dispositions(c: Ctx = Depends(ctx)):
    c.require("read")
    return [{"code": k, "label": v} for k, v in service.DISPOSITIONS.items()]


# ---------------------------------------------------------------- rule packs

@router.get("/rule-packs")
def list_rule_packs(c: Ctx = Depends(ctx)):
    c.require("read")
    return [rulepacks.pack_out(p) for p in rulepacks.all_packs(c.db)]


@router.get("/rule-packs/{code}")
def read_rule_pack(code: str, version: str | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    p = rulepacks.get(c.db, code, version)
    if not p:
        raise HTTPException(404, "rule pack not found")
    return rulepacks.pack_out(p, full=True)


# ---------------------------------------------------------------- F-061 public tool (no auth, nothing stored)

@router.post("/public/tools/bank-reconciliation")
async def public_bank_reconciliation(request: Request, sample: bool = False,
                                     bank: UploadFile | None = File(None), ledger: UploadFile | None = File(None)):
    public_tool.rate_limit(request)
    if sample:
        return public_tool.run_sample()
    if bank is None or ledger is None:
        raise HTTPException(422, "upload both 'bank' and 'ledger' CSV files, or call with ?sample=true")
    limit = public_tool.MAX_FILE_BYTES
    b, l = await bank.read(limit + 1), await ledger.read(limit + 1)
    return public_tool.run_uploaded(b, l)
