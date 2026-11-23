"""Template marketplace (F-063): submit -> review -> publish, versioned.

Templates are DSL only (validated, no code), so they are sandboxed by design. Public submissions
are reviewed by a curator firm (TAXAI_MARKETPLACE_CURATOR_FIRMS, comma-separated firm ids) whose
reviewer has the approve permission and is not the author's firm. Private templates stay inside
the author's firm and are labelled "not reviewed".
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.workpapers import dsl, templates
from taxai.workpapers.models import FirmTemplate, MarketplaceTemplate


class MarketplaceError(Exception):
    def __init__(self, status: int, message: str, report: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.report = status, message, report


def curator_firms() -> set[str]:
    return {x.strip() for x in os.environ.get("TAXAI_MARKETPLACE_CURATOR_FIRMS", "").split(",") if x.strip()}


def out(m: MarketplaceTemplate, include_dsl: bool = False) -> dict:
    d = {"id": str(m.id), "code": m.code, "version": m.version, "name": m.name, "description": m.description,
         "status": m.status, "reviewed": m.status in ("published", "rejected"), "visibility": "public",
         "review_notes": m.review_notes, "reviewed_at": m.reviewed_at.isoformat() if m.reviewed_at else None,
         "reviewed_by": str(m.reviewed_by) if m.reviewed_by else None, "author_firm_id": str(m.author_firm_id),
         "dsl_hash": m.dsl_hash, "validation": m.validation, "created_at": m.created_at.isoformat()}
    if include_dsl:
        d["dsl"] = m.dsl
    return d


def firm_out(f: FirmTemplate) -> dict:
    return {"id": str(f.id), "code": f.code, "version": f.version, "name": f.name, "status": "private",
            "reviewed": False, "visibility": "private", "origin": f.origin, "dsl_hash": f.dsl_hash,
            "validation": f.validation, "created_at": f.created_at.isoformat()}


def _bigger(v: str, existing: list[str]) -> bool:
    return all(templates.version_key(v) > templates.version_key(e) for e in existing)


def submit(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, tpl: dict, visibility: str, origin: str,
           known_keys: set[str]) -> dict:
    if visibility not in ("public", "private"):
        raise MarketplaceError(422, "visibility must be public or private")
    report = dsl.validate(tpl, known_field_keys=known_keys)
    if not report["ok"]:
        raise MarketplaceError(422, "template failed validation", report)
    code, version = tpl["code"], tpl["version"]
    if code in templates.builtins() or code == "consolidation":
        raise MarketplaceError(409, f"'{code}' is a reserved built-in template code")
    h = templates.dsl_hash(tpl)
    if visibility == "private":
        existing = [f.version for f in db.scalars(select(FirmTemplate).where(FirmTemplate.firm_id == firm_id,
                                                                             FirmTemplate.code == code))]
        if not _bigger(version, existing):
            raise MarketplaceError(409, f"version {version} must be greater than existing versions {sorted(existing)}")
        f = FirmTemplate(firm_id=firm_id, code=code, version=version, name=tpl["name"], dsl=tpl, dsl_hash=h,
                         validation=report, origin=origin, created_by=actor_id)
        db.add(f)
        db.flush()
        audit.record(db, firm_id, actor_id, "template.saved_private", "firm_template", f.id,
                     after={"code": code, "version": version, "dsl_hash": h, "origin": origin})
        return firm_out(f)
    rows = db.scalars(select(MarketplaceTemplate).where(MarketplaceTemplate.code == code)).all()
    if any(r.author_firm_id != firm_id for r in rows):
        raise MarketplaceError(409, f"template code '{code}' belongs to another publisher")
    if not _bigger(version, [r.version for r in rows]):
        raise MarketplaceError(409, f"version {version} must be greater than existing versions "
                                    f"{sorted(r.version for r in rows)}")
    m = MarketplaceTemplate(code=code, version=version, name=tpl["name"], description=tpl.get("description"), dsl=tpl,
                            dsl_hash=h, validation=report, status="submitted", author_firm_id=firm_id,
                            author_user_id=actor_id)
    db.add(m)
    db.flush()
    audit.record(db, firm_id, actor_id, "template.submitted", "marketplace_template", m.id,
                 after={"code": code, "version": version, "dsl_hash": h, "origin": origin})
    return out(m)


def listing(db: Session, firm_id: uuid.UUID) -> list[dict]:
    rows = db.scalars(select(MarketplaceTemplate).order_by(MarketplaceTemplate.code, MarketplaceTemplate.created_at)).all()
    curator = str(firm_id) in curator_firms()
    visible = [r for r in rows if r.status == "published" or r.author_firm_id == firm_id or
               (curator and r.status == "submitted")]
    res = [out(r) for r in visible]
    res += [firm_out(f) for f in db.scalars(select(FirmTemplate).where(FirmTemplate.firm_id == firm_id)
                                            .order_by(FirmTemplate.code, FirmTemplate.created_at))]
    return res


def review(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, can_approve: bool, template_id: uuid.UUID,
           decision: str, notes: str | None) -> dict:
    m = db.get(MarketplaceTemplate, template_id)
    if m is None:
        raise MarketplaceError(404, "template not found")
    if str(firm_id) not in curator_firms() or not can_approve:
        raise MarketplaceError(403, "only marketplace curators can review templates")
    if m.author_firm_id == firm_id:
        raise MarketplaceError(403, "a publisher cannot review its own template")
    if m.status != "submitted":
        raise MarketplaceError(409, f"template is already {m.status}")
    if decision not in ("approve", "reject"):
        raise MarketplaceError(422, "decision must be approve or reject")
    if decision == "reject" and not (notes or "").strip():
        raise MarketplaceError(422, "review notes are required to reject")
    report = dsl.validate(m.dsl)  # re-check at review time (validator may be stricter than at submission)
    if decision == "approve" and (not report["ok"] or templates.dsl_hash(m.dsl) != m.dsl_hash):
        raise MarketplaceError(422, "template no longer validates; it cannot be published", report)
    before = m.status
    m.status = "published" if decision == "approve" else "rejected"
    m.review_notes = (notes or "").strip() or None
    m.reviewed_by, m.reviewer_firm_id, m.reviewed_at = actor_id, firm_id, datetime.now(timezone.utc)
    m.validation = report
    audit.record(db, firm_id, actor_id, f"template.{m.status}", "marketplace_template", m.id,
                 before={"status": before}, after={"status": m.status, "notes": m.review_notes, "code": m.code,
                                                   "version": m.version})
    return out(m)
