"""Shared seeding helpers for the AI / copilot / research / taxcalc suites (no tests in this file).

Rows are inserted directly under the firm's RLS context so these suites do not depend on the
parser / recon modules being present.
"""
import hashlib
import uuid
from datetime import date

import pytest

from taxai.db import tenant_session
from taxai.models import (ChecklistItem, Document, ExtractedField, Page, ReconException, ReconRun, Transaction,
                          Workpaper)


def U(x) -> uuid.UUID:
    return x if isinstance(x, uuid.UUID) else uuid.UUID(str(x))


def seed_document(actor, engagement_id, name: str, pages: list[str], status: str = "ready",
                  doc_type: str | None = None) -> str:
    fid = U(actor.firm_id)
    with tenant_session(fid) as db:
        d = Document(firm_id=fid, engagement_id=U(engagement_id), original_filename=name, storage_key=f"test/{uuid.uuid4()}",
                     sha256=hashlib.sha256(f"{name}{uuid.uuid4()}".encode()).hexdigest(), mime="application/pdf",
                     size_bytes=100, status=status, doc_type=doc_type, page_count=len(pages))
        db.add(d)
        db.flush()
        for n, t in enumerate(pages, 1):
            db.add(Page(firm_id=fid, document_id=d.id, page_no=n, width=595, height=842, text=t))
        return str(d.id)


def seed_field(actor, document_id, key: str, *, value_paise: int | None = None, value_text: str | None = None,
               status: str = "confirmed", page_no: int = 1, snippet: str | None = None, data_type: str = "money") -> str:
    fid = U(actor.firm_id)
    with tenant_session(fid) as db:
        f = ExtractedField(firm_id=fid, document_id=U(document_id), field_key=key, data_type=data_type,
                           value_paise=value_paise, value_text=value_text, confidence=0.99, page_no=page_no,
                           bbox=[10, 10, 100, 20], snippet=snippet, extractor="test", parser_version="t1", status=status)
        db.add(f)
        db.flush()
        return str(f.id)


def seed_txn(actor, engagement_id, document_id, *, amount_paise: int, description: str, source_kind: str = "bank",
             direction: str = "dr", txn_date: date = date(2025, 5, 10), account_code: str | None = None,
             row_index: int = 0, reference: str | None = None) -> str:
    fid = U(actor.firm_id)
    with tenant_session(fid) as db:
        t = Transaction(firm_id=fid, engagement_id=U(engagement_id), document_id=U(document_id), source_kind=source_kind,
                        row_index=row_index, txn_date=txn_date, description=description, amount_paise=amount_paise,
                        direction=direction, account_code=account_code, page_no=1, bbox=[1, 2, 3, 4],
                        parser_version="t1", reference=reference)
        db.add(t)
        db.flush()
        return str(t.id)


def seed_exception(actor, engagement_id, *, kind: str, amount_paise: int, left: str | None = None,
                   right: str | None = None, status: str = "open", reason: str | None = None,
                   disposition: str | None = None) -> str:
    fid = U(actor.firm_id)
    with tenant_session(fid) as db:
        run = ReconRun(firm_id=fid, engagement_id=U(engagement_id), kind="bank_vs_books", rule_pack="IN-test@1",
                       engine_version="t1", input_hash="0" * 64)
        db.add(run)
        db.flush()
        x = ReconException(firm_id=fid, run_id=run.id, engagement_id=U(engagement_id), stable_key=uuid.uuid4().hex,
                           kind=kind, amount_paise=amount_paise, left_txn_id=U(left) if left else None,
                           right_txn_id=U(right) if right else None, status=status, reason=reason,
                           disposition=disposition)
        db.add(x)
        db.flush()
        return str(x.id)


def seed_checklist(actor, engagement_id, code: str, label: str, status: str = "missing",
                   waived_reason: str | None = None, required: bool = True) -> str:
    fid = U(actor.firm_id)
    from helpers import clear_auto_checklist, mark_explicit_checklist
    with tenant_session(fid) as db:
        clear_auto_checklist(db, U(engagement_id))
        i = ChecklistItem(firm_id=fid, engagement_id=U(engagement_id), code=code, label=label, status=status,
                          waived_reason=waived_reason, required=required)
        db.add(i)
        db.flush()
        mark_explicit_checklist(i.id)
        return str(i.id)


def seed_workpaper(actor, engagement_id, status: str = "approved") -> str:
    fid = U(actor.firm_id)
    with tenant_session(fid) as db:
        w = Workpaper(firm_id=fid, engagement_id=U(engagement_id), template_code="bank_rec", template_version="1",
                      status=status)
        db.add(w)
        db.flush()
        return str(w.id)


def get_row(actor, model, row_id):
    with tenant_session(U(actor.firm_id)) as db:
        obj = db.get(model, U(row_id))
        if obj is not None:
            db.expunge(obj)
        return obj


def accept_ai_terms(actor):
    r = actor.put("/v1/ai/settings", json={"accept_terms": True, "consent_version": "2026-11-v1"})
    assert r.status_code == 200, r.text
    return r.json()


class Capture:
    """Fake network provider that records exactly what would have been transmitted."""

    def __init__(self, name: str, reply=None):
        self.name, self.calls, self.reply = name, [], reply

    def __call__(self, **kw):
        from taxai.ai.gateway import AIResult
        self.calls.append(kw)
        if self.reply is not None:
            return self.reply(**kw)
        return AIResult(text="ok", model=f"fake-{self.name}", usage={"input_tokens": 10, "output_tokens": 5,
                                                                      "cost_micros": 140})


@pytest.fixture
def online(monkeypatch):
    """Leave forced-offline mode and replace network providers with recorders (no network)."""
    from taxai.ai import gateway
    from taxai.config import get_settings
    gateway._load_builtin_providers()
    monkeypatch.setattr(get_settings(), "ai_provider", "anthropic")
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "sk-test")
    caps = {n: Capture(n) for n in ("anthropic", "local")}
    for n, cap in caps.items():
        monkeypatch.setitem(gateway._providers, n, cap)
    return caps
